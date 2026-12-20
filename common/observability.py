"""
Langfuse observability helpers, shared by the Orchestrator, every Sub
Agent, and every OCF context-building agent.

Every incoming user question gets one Langfuse *trace*; every graph
node (Orchestrator decompose/dispatch/combine, Sub Agent classify/call-
OCF, OCF reasoning/execute-taps/summarize) logs its own *span* under
that trace, so the full cross-agent path is inspectable in Langfuse.

Adapted from poc-ontology-api/APIs/agent/observability.py — designed to
fail open: if Langfuse is disabled, misconfigured, or the ``langfuse``
package raises for any reason, every agent keeps working.
"""

from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Any, Optional

from common.config import get_settings

logger = logging.getLogger(__name__)

_langfuse_client = None
_langfuse_import_failed = False


def _get_client():
    global _langfuse_client, _langfuse_import_failed

    settings = get_settings()
    if not settings.langfuse_enabled:
        return None
    if _langfuse_import_failed:
        return None
    if _langfuse_client is not None:
        return _langfuse_client

    if not settings.langfuse_public_key or not settings.langfuse_secret_key:
        logger.warning(
            "LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY not set — "
            "Langfuse tracing disabled."
        )
        _langfuse_import_failed = True
        return None

    try:
        import httpx
        from langfuse import Langfuse

        from common.llm_auth import _build_ssl_verify_arg

        verify = _build_ssl_verify_arg(settings.ssl_cert_file)
        httpx_client = httpx.Client(verify=verify, timeout=60.0)

        _langfuse_client = Langfuse(
            public_key=settings.langfuse_public_key,
            secret_key=settings.langfuse_secret_key,
            host=settings.langfuse_host,
            httpx_client=httpx_client,
        )
        logger.info("Langfuse client initialized (host=%s)", settings.langfuse_host)
    except Exception as e:
        logger.warning("Langfuse init failed, tracing disabled: %s", e)
        _langfuse_import_failed = True
        _langfuse_client = None

    return _langfuse_client


def get_langfuse_callback_handler(
    trace_id: Optional[str] = None,
    session_id: Optional[str] = None,
):
    """LangChain-compatible Langfuse CallbackHandler for LLM-level
    tracing, passed via ``config={"callbacks": [...]}`` on ``.ainvoke``."""
    settings = get_settings()
    if not settings.langfuse_enabled or not settings.langfuse_public_key:
        return None
    if _get_client() is None:
        return None
    try:
        from langfuse.langchain import CallbackHandler

        if trace_id:
            return CallbackHandler(trace_context={"trace_id": trace_id})
        return CallbackHandler()
    except Exception as e:
        logger.warning("Could not build Langfuse callback handler: %s", e)
        return None


class TraceContext:
    """Thin wrapper around a Langfuse trace that degrades to a no-op
    when Langfuse is unavailable."""

    def __init__(self, trace_id: Optional[str], root_span: Any = None):
        self._trace_id = trace_id
        self._root_span = root_span

    @property
    def id(self) -> Optional[str]:
        return self._trace_id

    def span(self, name: str, input_data: Any = None, metadata: Optional[dict] = None):
        if not self._trace_id:
            return _NoOpSpan()
        client = _get_client()
        if client is None:
            return _NoOpSpan()
        try:
            return client.start_observation(
                trace_context={"trace_id": self._trace_id},
                name=name,
                input=input_data,
                metadata=metadata or {},
            )
        except Exception as e:
            logger.debug("Langfuse span creation failed for %s: %s", name, e)
            return _NoOpSpan()

    def end(self, output: Any = None):
        if self._root_span is None:
            return
        try:
            self._root_span.update(output=output)
            self._root_span.end()
        except Exception as e:
            logger.debug("Langfuse root span end failed: %s", e)


class _NoOpSpan:
    def end(self, *args, **kwargs):
        pass

    def update(self, *args, **kwargs):
        pass


_active_traces: dict[str, TraceContext] = {}


def start_trace(
    name: str,
    input_data: Any,
    metadata: Optional[dict] = None,
) -> TraceContext:
    """Start a new Langfuse trace for one end-to-end agent turn."""
    client = _get_client()
    if client is None:
        return TraceContext(None)

    try:
        trace_id = client.create_trace_id()
        root_span = client.start_observation(
            trace_context={"trace_id": trace_id},
            name=name,
            input=input_data,
            metadata=metadata or {},
        )
        ctx = TraceContext(trace_id, root_span)
    except Exception as e:
        logger.warning("Langfuse start_trace failed: %s", e)
        ctx = TraceContext(None)

    if ctx.id:
        _active_traces[ctx.id] = ctx
    return ctx


def get_trace(trace_id: Optional[str]) -> TraceContext:
    if trace_id and trace_id in _active_traces:
        return _active_traces[trace_id]
    return TraceContext(None)


def end_trace(trace_id: Optional[str], output: Any = None) -> None:
    if not trace_id:
        return
    ctx = _active_traces.pop(trace_id, None)
    if ctx is not None:
        ctx.end(output=output)


@contextmanager
def trace_attributes(
    session_id: Optional[str] = None,
    tags: Optional[list[str]] = None,
    trace_name: Optional[str] = None,
):
    """Context manager propagating trace-level attributes to every span
    created within it (manual + LangChain callback-handler spans)."""
    client = _get_client()
    if client is None:
        yield
        return
    try:
        from langfuse import propagate_attributes

        cm = propagate_attributes(
            session_id=session_id, tags=tags or [], trace_name=trace_name,
        )
    except Exception as e:
        logger.debug("Langfuse propagate_attributes failed: %s", e)
        yield
        return

    with cm:
        yield


def log_span(
    trace: TraceContext,
    name: str,
    input_data: Any = None,
    output_data: Any = None,
    metadata: Optional[dict] = None,
    level: str = "DEFAULT",
):
    """Log one node's execution as a single Langfuse span (start+end)."""
    span = trace.span(name=name, input_data=input_data, metadata=metadata)
    try:
        span.update(output=output_data, level=level, metadata=metadata or {})
        span.end()
    except Exception as e:
        logger.debug("Langfuse span end failed for %s: %s", name, e)


def flush():
    client = _get_client()
    if client is not None:
        try:
            client.flush()
        except Exception as e:
            logger.debug("Langfuse flush failed: %s", e)
