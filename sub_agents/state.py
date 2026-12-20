"""
Shared LangGraph state for every domain's Sub Agent.
"""

from typing import Any, Optional, TypedDict


class SubAgentState(TypedDict):
    # ── Input (from the Orchestrator) ──
    domain_key: str
    query: str
    role: Optional[str]
    session_id: Optional[str]
    trace_id: Optional[str]

    # ── OCF context ──
    ocf_context: Optional[dict[str, Any]]

    # ── Output (back to the Orchestrator) ──
    response: Optional[dict[str, Any]]
