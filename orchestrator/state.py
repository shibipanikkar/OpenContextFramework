"""Shared LangGraph state for the Orchestrating Agent."""

from typing import Any, Optional, TypedDict


class OrchestratorState(TypedDict):
    # ── Input ──
    query: str
    role: Optional[str]
    session_id: Optional[str]
    trace_id: Optional[str]

    # ── Decomposition: domain_key -> sub-query for that domain ──
    decomposition: Optional[dict[str, str]]
    decomposition_reasoning: Optional[str]
    # Set if the decompose LLM call itself failed (e.g. rate-limited)
    # after retries — lets combine() give an honest error instead of
    # implying the query matched no domain.
    decompose_error: Optional[str]

    # ── Sub Agent dispatch results, keyed by domain_key ──
    sub_agent_responses: dict[str, dict[str, Any]]
    # Any domain whose Sub Agent raised (e.g. rate-limited) instead of
    # returning a response, keyed by domain_key -> error message.
    dispatch_errors: dict[str, str]

    # ── Output ──
    final_answer: Optional[str]
    # Structured table/chart hints the combine node proposes (shape only
    # — tap_id references into sub_agent_responses); the actual data rows
    # are attached server-side, never re-typed by the LLM. See
    # orchestrator/prompts.py::COMBINE_PROMPT and nodes.py::combine.
    visualizations: list[dict[str, Any]]
