"""
Shared LangGraph state for every domain's OCF context-building agent.
"""

from typing import Any, Optional, TypedDict

from langchain_core.messages import BaseMessage


class TapCallRecord(TypedDict):
    tap_id: str
    tap_type: str
    args: dict[str, Any]
    result: Optional[Any]
    error: Optional[str]


class TapDenialRecord(TypedDict):
    tap_id: str
    tap_type: str
    args: dict[str, Any]
    reason: str


class OCFState(TypedDict):
    # ── Input ──
    domain_key: str
    query: str
    role: Optional[str]
    session_id: Optional[str]
    trace_id: Optional[str]

    # ── ReAct loop ──
    messages: list[BaseMessage]
    react_iterations: int
    max_react_iterations: int

    # ── ContextTap execution ──
    taps_used: list[TapCallRecord]
    taps_denied: list[TapDenialRecord]

    # ── Output ──
    context: Optional[dict[str, Any]]
