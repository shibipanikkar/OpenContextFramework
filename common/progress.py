"""
Lightweight progress-event emission, used to power the streaming
(Server-Sent Events) `/orchestrator/ask/stream` endpoint.

Node functions across the Orchestrator, Sub Agent, and OCF graphs call
`emit_event(...)` at meaningful checkpoints (decomposition done, which
Sub Agent started, which ContextTap is being called, etc.). A
``contextvars.ContextVar`` — not a field threaded through every
TypedDict state — carries the current request's emitter, because:

  1. It shouldn't leak into LangGraph state (which gets serialized/
     logged to Langfuse) — a callable doesn't belong there.
  2. contextvars propagate correctly through nested ``await``s and
     through ``asyncio.gather``-scheduled tasks (each task snapshots
     the context at creation time), which is exactly the call shape
     here: Orchestrator -> (parallel) Sub Agents -> OCF.
  3. When no emitter is bound (the plain, non-streaming
     ``/orchestrator/ask`` endpoint, tests, CLI use), ``emit_event`` is
     a no-op — every node's code is identical for both call paths.
"""

from __future__ import annotations

import contextvars
import logging
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

Emitter = Callable[[str, dict], None]

_emit_ctx: contextvars.ContextVar[Optional[Emitter]] = contextvars.ContextVar("_emit_ctx", default=None)


def bind_emitter(emitter: Emitter):
    """Bind an emitter for the current context (and everything spawned
    from it — nested awaits, asyncio.gather tasks). Returns a token to
    pass to ``reset_emitter`` when the request is done."""
    return _emit_ctx.set(emitter)


def reset_emitter(token) -> None:
    _emit_ctx.reset(token)


async def emit_event(event_type: str, data: Optional[dict[str, Any]] = None) -> None:
    """Fire a progress event for the current request, if anyone's
    listening. Never raises — progress reporting must never break the
    actual work."""
    emitter = _emit_ctx.get()
    if emitter is None:
        return
    try:
        emitter(event_type, data or {})
    except Exception as e:
        logger.debug("Progress event emission failed for %s: %s", event_type, e)
