"""FastAPI router exposing the Orchestrating Agent.

Mounted into the single consolidated backend app (see ``main.py``).
"""

import asyncio
import json
import logging
import time
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from common.auth import require_api_key
from common.config import get_settings
from common.progress import bind_emitter, reset_emitter
from ocf import registry
from orchestrator.graph import run_orchestrator

router = APIRouter(prefix="/orchestrator", tags=["orchestrator"], dependencies=[Depends(require_api_key)])

settings = get_settings()
logger = logging.getLogger(__name__)


class AskRequest(BaseModel):
    question: str = Field(..., min_length=3, max_length=2000)
    role: Optional[str] = Field(default=None, description="Caller role, used for OCF ContextTap access control.")
    session_id: Optional[str] = None


class VisualizationOut(BaseModel):
    title: str
    type: str
    domain: str
    tap_id: str
    x_field: Optional[str] = None
    y_field: Optional[str] = None
    data: list[dict[str, Any]]


class AskResponse(BaseModel):
    answer: str
    domains_used: list[str]
    decomposition: Optional[dict[str, str]] = None
    sub_agent_responses: Optional[dict[str, Any]] = None
    visualizations: list[VisualizationOut] = Field(default_factory=list)
    trace_id: Optional[str] = None


@router.post("/ask", response_model=AskResponse)
async def ask(request: AskRequest):
    try:
        result = await run_orchestrator(request.question, role=request.role, session_id=request.session_id)
        return AskResponse(**result)
    except Exception as e:
        logging.exception("Orchestrator error")
        raise HTTPException(status_code=500, detail=f"Orchestrator error: {e}")


# ── Streaming (SSE) ──
#
# Some queries — especially slow ContextTaps — can take 1-2 minutes
# end-to-end. `/ask/stream` reports progress as it happens (which
# domain/Sub Agent/ContextTap is active) so the Chat UI can show real
# activity instead of a single opaque spinner, and synthesizes an
# engaging "still working" filler if any one step is quiet for more
# than HEARTBEAT_INTERVAL_SECONDS, so a genuinely slow tap doesn't look
# stuck.

HEARTBEAT_INTERVAL_SECONDS = 10

# One human-readable template per event_type emitted by common/progress.py
# call sites (orchestrator/nodes.py, sub_agents/agent_common.py,
# ocf/agent_common.py). Unknown event types fall back to the raw type name.
_ACTIVITY_TEMPLATES: dict[str, str] = {
    "decompose_started": "Figuring out which domain(s) this touches…",
    "decompose_done": "Routing to: {domains}…",
    "dispatch_started": "Dispatching to {domains}…",
    "sub_agent_started": "{domain}: starting…",
    "sub_agent_done": "{domain}: done.",
    "ocf_reasoning": "{domain}: deciding what data to check (pass {iteration})…",
    "tap_calling": "{domain}: querying {tap_id}…",
    "tap_done": "{domain}: got results from {tap_id}.",
    "tap_denied": "{domain}: not allowed to use {tap_id} for this role — trying another approach…",
    "ocf_summarizing": "{domain}: summarizing what was found…",
    "combine_started": "Combining everything into a final answer…",
}


def _format_activity(event_type: str, data: dict) -> str:
    template = _ACTIVITY_TEMPLATES.get(event_type, event_type)
    fmt_data = dict(data)
    domains = fmt_data.get("domains")
    if isinstance(domains, list):
        fmt_data["domains"] = ", ".join(domains) or "(nothing relevant)"
    fmt_data.setdefault("domain", "")
    try:
        return template.format(**fmt_data)
    except (KeyError, IndexError):
        return template


def _sse_pack(payload: dict) -> str:
    return f"data: {json.dumps(payload, default=str)}\n\n"


@router.post("/ask/stream")
async def ask_stream(request: AskRequest):
    """Same as ``/ask``, but streams progress events over SSE while the
    turn runs, finishing with a ``done`` event carrying the exact same
    payload ``/ask`` returns (or an ``error`` event on failure)."""
    queue: asyncio.Queue = asyncio.Queue()

    def emitter(event_type: str, data: dict) -> None:
        queue.put_nowait({"type": event_type, "message": _format_activity(event_type, data), "data": data})

    async def run() -> None:
        token = bind_emitter(emitter)
        try:
            result = await run_orchestrator(request.question, role=request.role, session_id=request.session_id)
            queue.put_nowait({"type": "done", "message": "Done.", "data": result})
        except Exception as e:
            logger.exception("Orchestrator streaming error")
            queue.put_nowait({"type": "error", "message": str(e), "data": {"message": str(e)}})
        finally:
            reset_emitter(token)
            queue.put_nowait(None)  # sentinel: end of stream

    async def event_generator():
        task = asyncio.create_task(run())
        last_activity = {"type": "start", "message": "Starting…", "data": {}}
        wait_started_at = time.monotonic()
        try:
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=HEARTBEAT_INTERVAL_SECONDS)
                except asyncio.TimeoutError:
                    elapsed = int(time.monotonic() - wait_started_at)
                    yield _sse_pack({
                        "type": "heartbeat",
                        "message": f"Still working — {last_activity['message']} ({elapsed}s so far)",
                        "data": last_activity["data"],
                    })
                    continue

                if item is None:
                    break
                last_activity = item
                wait_started_at = time.monotonic()
                yield _sse_pack(item)
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/domains")
async def list_domains():
    return {
        "domains": [
            {"key": d.domain_key, "display_name": d.display_name, "status": d.status, "context_tap_count": len(d.context_taps)}
            for d in registry.all_ocfs()
        ]
    }


@router.get("/health")
async def health():
    return {"status": "healthy", "llm_model": settings.llm_model}
