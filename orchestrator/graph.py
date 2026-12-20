"""
LangGraph graph definition for the Orchestrating Agent.

    START -> decompose -> dispatch -> combine -> END

``decompose`` identifies which registered domain(s) the query belongs
to and splits cross-domain queries
into one focused sub-query per domain; ``dispatch`` calls each
relevant domain's Sub Agent in parallel; ``combine`` synthesizes their
returned context into the final answer.
"""

import logging

from langgraph.graph import END, StateGraph

from orchestrator.nodes import combine, decompose, dispatch
from orchestrator.state import OrchestratorState

logger = logging.getLogger(__name__)


def create_orchestrator_graph():
    workflow = StateGraph(OrchestratorState)

    workflow.add_node("decompose", decompose)
    workflow.add_node("dispatch", dispatch)
    workflow.add_node("combine", combine)

    workflow.set_entry_point("decompose")
    workflow.add_edge("decompose", "dispatch")
    workflow.add_edge("dispatch", "combine")
    workflow.add_edge("combine", END)

    graph = workflow.compile()
    logger.info("Orchestrator graph compiled successfully")
    return graph


orchestrator_graph = create_orchestrator_graph()


async def run_orchestrator(query: str, role: str | None = None, session_id: str | None = None) -> dict:
    """Entry point for the FastAPI server / CLI: run one turn end-to-end
    and return the final state (final_answer + per-domain detail)."""
    from common import observability

    with observability.trace_attributes(session_id=session_id, trace_name="orchestrator_turn"):
        trace = observability.start_trace("orchestrator_turn", input_data={"query": query, "role": role})
        initial_state: OrchestratorState = {
            "query": query,
            "role": role,
            "session_id": session_id,
            "trace_id": trace.id,
            "decomposition": None,
            "decomposition_reasoning": None,
            "decompose_error": None,
            "sub_agent_responses": {},
            "dispatch_errors": {},
            "final_answer": None,
            "visualizations": [],
        }
        final_state = await orchestrator_graph.ainvoke(initial_state)
        observability.end_trace(trace.id, output=final_state.get("final_answer"))
        observability.flush()

    return {
        "answer": final_state.get("final_answer"),
        "domains_used": list((final_state.get("sub_agent_responses") or {}).keys()),
        "decomposition": final_state.get("decomposition"),
        "sub_agent_responses": final_state.get("sub_agent_responses"),
        "visualizations": final_state.get("visualizations") or [],
        "trace_id": trace.id,
    }
