"""
Generic, domain-agnostic LangGraph Sub Agent.

Every domain's Sub Agent shares the same graph shape:

    [call_ocf -> package_response] | [coming_soon_response]

Domain-specific behaviour comes entirely from the domain's
``OCFDefinition`` (via ``ocf.agent_common.run_ocf``, called directly by
domain_key — no per-domain Python package required) — nothing here is
domain-specific. ``build_sub_agent_graph``/``run_sub_agent`` are called
with a domain key + display name, so every domain still has its own
compiled LangGraph instance.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any, Optional

from langgraph.graph import END, StateGraph

from ocf import registry
from ocf.agent_common import run_ocf
from sub_agents.state import SubAgentState


def _after_entry(state: SubAgentState) -> str:
    ocf_def = registry.get(state["domain_key"])
    if ocf_def.status != "active" or not ocf_def.context_taps:
        return "coming_soon_response"
    return "call_ocf"


async def _call_ocf_node(state: SubAgentState, domain_key: str) -> SubAgentState:
    context = await run_ocf(
        domain_key, state["query"], role=state.get("role"),
        session_id=state.get("session_id"), trace_id=state.get("trace_id"),
    )
    state["ocf_context"] = context
    return state


async def _package_response_node(state: SubAgentState, display_name: str) -> SubAgentState:
    ocf_context = state.get("ocf_context") or {}
    state["response"] = {
        "domain": state["domain_key"],
        "display_name": display_name,
        "status": ocf_context.get("status", "active"),
        "context": ocf_context,
    }
    return state


async def _coming_soon_response_node(state: SubAgentState, display_name: str) -> SubAgentState:
    ocf_def = registry.get(state["domain_key"])
    state["response"] = {
        "domain": state["domain_key"],
        "display_name": display_name,
        "status": ocf_def.status,
        "context": {
            "domain": state["domain_key"],
            "status": ocf_def.status,
            "summary": f"The {display_name} domain/Sub Agent is not yet active — no ContextTaps registered.",
            "contexttaps_used": [],
            "contexttaps_denied": [],
        },
    }
    return state


def build_sub_agent_graph(domain_key: str, display_name: str) -> Any:
    from functools import partial

    workflow = StateGraph(SubAgentState)
    workflow.add_node("call_ocf", partial(_call_ocf_node, domain_key=domain_key))
    workflow.add_node("package_response", partial(_package_response_node, display_name=display_name))
    workflow.add_node("coming_soon_response", partial(_coming_soon_response_node, display_name=display_name))

    workflow.set_conditional_entry_point(
        _after_entry, {"call_ocf": "call_ocf", "coming_soon_response": "coming_soon_response"},
    )
    workflow.add_edge("call_ocf", "package_response")
    workflow.add_edge("package_response", END)
    workflow.add_edge("coming_soon_response", END)

    return workflow.compile()


@lru_cache(maxsize=None)
def _compiled_graph_for(domain_key: str, display_name: str):
    return build_sub_agent_graph(domain_key, display_name)


async def run_sub_agent(
    domain_key: str,
    display_name: str,
    query: str,
    role: Optional[str] = None,
    session_id: Optional[str] = None,
    trace_id: Optional[str] = None,
) -> dict:
    """Entry point the Orchestrator calls for one domain's Sub Agent."""
    graph = _compiled_graph_for(domain_key, display_name)
    initial_state: SubAgentState = {
        "domain_key": domain_key,
        "query": query,
        "role": role,
        "session_id": session_id,
        "trace_id": trace_id,
        "ocf_context": None,
        "response": None,
    }
    final_state = await graph.ainvoke(initial_state)
    return final_state["response"]
