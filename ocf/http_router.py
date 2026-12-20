"""
Direct OCF access — a FastAPI router exposing each domain's OCF context-
building agent straight over HTTP, bypassing the Orchestrator's
decompose/dispatch/combine.

Intended for other business units / systems that want raw, grounded
OCF context (ontology + semantic glossary + ContextTaps used/denied +
grounded summary) instead of a synthesized natural-language answer.

Mounted into the single consolidated backend app (see ``main.py``) that
gets deployed to DataRobot. If domains are later split into their own
deployments, each domain service can mount this same router pointed at
just its own domain — callers don't have to change.

Access-control note: per-tap ``allowed_roles`` enforcement happens
inside the OCF agent itself regardless of caller, so a direct caller
gets the same governance an Orchestrator-routed request would. Caller
*authentication* (is this request allowed to reach the backend at all)
is handled by the shared ``require_api_key`` dependency (see
``common/auth.py``), applied to every route in this router.
"""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from common.auth import require_api_key
from ocf import registry
from ocf.agent_common import run_ocf

router = APIRouter(prefix="/ocf", tags=["ocf-direct-access"], dependencies=[Depends(require_api_key)])


class OCFContextRequest(BaseModel):
    query: str = Field(..., min_length=3, max_length=2000)
    role: Optional[str] = Field(default=None, description="Caller role, enforced per-ContextTap by this OCF.")
    session_id: Optional[str] = None


class OCFContextResponse(BaseModel):
    domain: str
    status: str
    query: str
    role: Optional[str] = None
    ontology_context: str
    semantic_glossary: dict[str, Any] = Field(default_factory=dict)
    contexttaps_used: list[dict[str, Any]] = Field(default_factory=list)
    contexttaps_denied: list[dict[str, Any]] = Field(default_factory=list)
    summary: str


@router.get("/domains")
async def list_ocf_domains():
    return {
        "domains": [
            {"key": d.domain_key, "display_name": d.display_name, "status": d.status, "context_tap_count": len(d.context_taps)}
            for d in registry.all_ocfs()
        ]
    }


@router.post("/{domain_key}/context", response_model=OCFContextResponse)
async def get_ocf_context(domain_key: str, request: OCFContextRequest):
    """Call one domain's OCF directly and return its raw context payload
    (no Orchestrator decomposition)."""
    try:
        registry.get(domain_key)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Unknown OCF domain '{domain_key}'")

    try:
        context = await run_ocf(domain_key, request.query, role=request.role, session_id=request.session_id)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"OCF error: {e}")

    return OCFContextResponse(**context)
