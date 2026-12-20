"""
Generic, domain-agnostic LangGraph OCF context-building agent.

Every domain's OCF is its own LangGraph graph — but they all share one graph *shape*: reason over the
available ContextTaps -> execute whichever the model calls (enforcing
per-tap role access control) -> loop until done -> summarize into a
structured context object. Domain-specific behaviour (which ContextTaps
exist, their ontology/semantics/access-control) comes entirely from the
domain's ``OCFDefinition`` — nothing here is domain-specific.

Each ``ocf/<domain>/graph.py`` just calls ``build_ocf_graph`` /
``run_ocf`` with its own domain key, so the codebase still reads as
"every domain has its own OCF graph" while avoiding four copies of the
same ReAct loop.
"""

from __future__ import annotations

import json
import logging
from functools import lru_cache
from typing import Any, Optional

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import END, StateGraph

from common import observability
from common.config import get_settings
from common.llm_auth import ainvoke_with_retry, build_chat_model
from common.progress import emit_event
from ocf import registry
from ocf.base import OCFDefinition
from ocf.prompts import OCF_NO_TAPS_SUMMARY, OCF_SUMMARY_PROMPT, OCF_SYSTEM_PROMPT
from ocf.state import OCFState

logger = logging.getLogger(__name__)


def _get_llm(temperature: float | None = None, purpose: str = "generic"):
    settings = get_settings()
    return build_chat_model(settings, temperature=temperature, purpose=purpose)


def _tap_lines(taps: list) -> list[str]:
    lines = []
    for tap in taps:
        roles = ", ".join(tap.allowed_roles) if tap.allowed_roles else "ALL"
        lines.append(f"- {tap.tap_id} [{tap.tap_type.upper()}] (allowed roles: {roles}): {tap.description}")
        if tap.semantic:
            for field_name, meaning in tap.semantic.items():
                lines.append(f"    field '{field_name}': {meaning}")
    return lines


def _tap_catalog_block(ocf_def: OCFDefinition) -> str:
    if not ocf_def.context_taps:
        return "(no ContextTaps registered for this domain yet)"
    return "\n".join(_tap_lines(ocf_def.context_taps))


def _build_system_message(ocf_def: OCFDefinition, role: Optional[str]) -> SystemMessage:
    content = OCF_SYSTEM_PROMPT.format(
        display_name=ocf_def.display_name,
        description=ocf_def.description,
        ontology_context=ocf_def.ontology_context_block(),
        tap_catalog=_tap_catalog_block(ocf_def),
        tap_relationships=ocf_def.relationships_block(),
        role=role or "(none supplied)",
    )
    return SystemMessage(content=content)


def _extract_text(content) -> str:
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                parts.append(block.get("text", ""))
        return "".join(parts)
    return content or ""


def _get_callbacks(state: OCFState) -> list:
    handler = observability.get_langfuse_callback_handler(trace_id=state.get("trace_id"))
    return [handler] if handler else []


async def _reasoning_node(state: OCFState, ocf_def: OCFDefinition) -> OCFState:
    logger.info("[%s OCF] reasoning (iteration %d)", ocf_def.display_name, state.get("react_iterations", 0))
    trace = observability.get_trace(state.get("trace_id"))
    await emit_event("ocf_reasoning", {"domain": ocf_def.domain_key, "iteration": state.get("react_iterations", 0) + 1})

    llm = _get_llm(purpose="ocf_reasoning")
    llm_with_tools = llm.bind_tools(ocf_def.tools()) if ocf_def.tools() else llm

    messages = state["messages"]
    if not messages:
        messages = [
            _build_system_message(ocf_def, state.get("role")),
            HumanMessage(content=state["query"]),
        ]

    response = await ainvoke_with_retry(llm_with_tools, messages, config={"callbacks": _get_callbacks(state)})
    state["messages"] = messages + [response]
    state["react_iterations"] = state.get("react_iterations", 0) + 1

    tool_calls = getattr(response, "tool_calls", None) or []
    observability.log_span(
        trace, f"{ocf_def.domain_key}_ocf.reasoning",
        input_data={"query": state["query"], "iteration": state["react_iterations"]},
        output_data={"tool_calls": [tc.get("name") for tc in tool_calls]},
    )
    return state


async def _execute_taps_node(state: OCFState, ocf_def: OCFDefinition) -> OCFState:
    trace = observability.get_trace(state.get("trace_id"))
    last_message = state["messages"][-1]
    tool_calls = getattr(last_message, "tool_calls", None) or []

    taps_used = state.get("taps_used") or []
    taps_denied = state.get("taps_denied") or []
    new_messages = list(state["messages"])

    for call in tool_calls:
        tap_id = call.get("name")
        args = call.get("args") or {}
        call_id = call.get("id") or f"{tap_id}-call"

        tap = ocf_def.tap_by_id(tap_id)
        if tap is None or tap.tool is None:
            error_msg = f"Unknown ContextTap '{tap_id}' for domain '{ocf_def.domain_key}'."
            new_messages.append(ToolMessage(content=json.dumps({"error": error_msg}), tool_call_id=call_id))
            continue

        if not tap.is_allowed(state.get("role")):
            reason = (
                f"Access denied: role '{state.get('role')}' is not permitted to "
                f"execute ContextTap '{tap_id}' (allowed roles: {tap.allowed_roles})."
            )
            logger.warning(reason)
            taps_denied.append({"tap_id": tap_id, "tap_type": tap.tap_type, "args": args, "reason": reason})
            new_messages.append(ToolMessage(content=json.dumps({"denied": True, "reason": reason}), tool_call_id=call_id))
            observability.log_span(
                trace, f"{ocf_def.domain_key}_ocf.execute_taps",
                input_data={"tap_id": tap_id, "args": args},
                output_data={"denied": True, "reason": reason}, level="WARNING",
            )
            await emit_event("tap_denied", {"domain": ocf_def.domain_key, "tap_id": tap_id})
            continue

        await emit_event("tap_calling", {"domain": ocf_def.domain_key, "tap_id": tap_id})
        try:
            raw_result = await tap.tool.ainvoke(args)
            if isinstance(raw_result, str):
                try:
                    parsed = json.loads(raw_result)
                except json.JSONDecodeError:
                    # Not every tool's string result is JSON-encoded —
                    # dynamic api/graphql/a2a taps always json.dumps(...)
                    # their result, but some MCP tools (e.g. Microsoft
                    # Learn's "docs_fetch") legitimately return plain
                    # text/Markdown. Treat non-JSON string content as
                    # the result itself rather than an error.
                    parsed = raw_result
            else:
                parsed = raw_result
            new_messages.append(ToolMessage(content=raw_result, tool_call_id=call_id))
            error_field = parsed.get("error") if isinstance(parsed, dict) else None
            taps_used.append({"tap_id": tap_id, "tap_type": tap.tap_type, "args": args, "result": parsed, "error": error_field})
            observability.log_span(
                trace, f"{ocf_def.domain_key}_ocf.execute_taps",
                input_data={"tap_id": tap_id, "args": args},
                output_data={"error": error_field},
            )
            await emit_event("tap_done", {"domain": ocf_def.domain_key, "tap_id": tap_id, "error": error_field})
        except Exception as e:
            logger.exception("ContextTap execution error for '%s'", tap_id)
            new_messages.append(ToolMessage(content=json.dumps({"error": str(e)}), tool_call_id=call_id))
            taps_used.append({"tap_id": tap_id, "tap_type": tap.tap_type, "args": args, "result": None, "error": str(e)})
            observability.log_span(
                trace, f"{ocf_def.domain_key}_ocf.execute_taps",
                input_data={"tap_id": tap_id, "args": args},
                output_data={"error": str(e)}, level="ERROR",
            )
            await emit_event("tap_done", {"domain": ocf_def.domain_key, "tap_id": tap_id, "error": str(e)})

    state["messages"] = new_messages
    state["taps_used"] = taps_used
    state["taps_denied"] = taps_denied
    return state


def _after_reasoning(state: OCFState) -> str:
    messages = state.get("messages") or []
    last = messages[-1] if messages else None
    tool_calls = getattr(last, "tool_calls", None) if last is not None else None
    if tool_calls:
        return "execute_taps"
    return "summarize"


def _after_execute_taps(state: OCFState) -> str:
    if state.get("react_iterations", 0) >= state.get("max_react_iterations", 6):
        return "summarize"
    return "reasoning"


async def _summarize_node(state: OCFState, ocf_def: OCFDefinition) -> OCFState:
    trace = observability.get_trace(state.get("trace_id"))
    await emit_event("ocf_summarizing", {"domain": ocf_def.domain_key})
    taps_used = state.get("taps_used") or []
    taps_denied = state.get("taps_denied") or []

    semantic_glossary: dict[str, dict[str, str]] = {}
    for record in taps_used:
        tap = ocf_def.tap_by_id(record["tap_id"])
        if tap and tap.semantic:
            semantic_glossary[record["tap_id"]] = tap.semantic

    if taps_used:
        tap_results_json = json.dumps(
            [{"tap_id": r["tap_id"], "args": r["args"], "result": r["result"], "error": r["error"]} for r in taps_used],
            default=str, indent=2,
        )
        prompt = OCF_SUMMARY_PROMPT.format(display_name=ocf_def.display_name, query=state["query"], tap_results=tap_results_json)
        llm = _get_llm(purpose="ocf_summarize")
        try:
            response = await ainvoke_with_retry(
                llm,
                [SystemMessage(content="You are a grounded context summarizer."), HumanMessage(content=prompt)],
                config={"callbacks": _get_callbacks(state)},
            )
            summary = _extract_text(response.content)
        except Exception as e:
            logger.warning("OCF summarize LLM call failed, falling back to a raw-data note: %s", e)
            summary = (
                f"Could not generate a grounded summary due to an LLM error ({e}), "
                f"but the raw ContextTap results below are still available."
            )
    else:
        summary = OCF_NO_TAPS_SUMMARY.format(display_name=ocf_def.display_name)

    context = {
        "domain": ocf_def.domain_key,
        "status": ocf_def.status,
        "query": state["query"],
        "role": state.get("role"),
        "ontology_context": ocf_def.ontology_context_block(),
        "semantic_glossary": semantic_glossary,
        "contexttaps_used": taps_used,
        "contexttaps_denied": taps_denied,
        "summary": summary,
    }
    state["context"] = context

    observability.log_span(
        trace, f"{ocf_def.domain_key}_ocf.summarize",
        input_data={"query": state["query"]},
        output_data={"summary": summary, "taps_used": [t["tap_id"] for t in taps_used], "taps_denied": [t["tap_id"] for t in taps_denied]},
    )
    return state


def build_ocf_graph(ocf_def: OCFDefinition) -> Any:
    """Build (and compile) this domain's LangGraph OCF agent."""
    from functools import partial

    workflow = StateGraph(OCFState)
    workflow.add_node("reasoning", partial(_reasoning_node, ocf_def=ocf_def))
    workflow.add_node("execute_taps", partial(_execute_taps_node, ocf_def=ocf_def))
    workflow.add_node("summarize", partial(_summarize_node, ocf_def=ocf_def))

    workflow.set_entry_point("reasoning")
    workflow.add_conditional_edges("reasoning", _after_reasoning, {"execute_taps": "execute_taps", "summarize": "summarize"})
    workflow.add_conditional_edges("execute_taps", _after_execute_taps, {"reasoning": "reasoning", "summarize": "summarize"})
    workflow.add_edge("summarize", END)

    return workflow.compile()


@lru_cache(maxsize=None)
def _compiled_graph_for(domain_key: str):
    ocf_def = registry.get(domain_key)
    return build_ocf_graph(ocf_def)


async def run_ocf(
    domain_key: str,
    query: str,
    role: Optional[str] = None,
    session_id: Optional[str] = None,
    trace_id: Optional[str] = None,
) -> dict:
    """Entry point Sub Agents call: run the named domain's OCF LangGraph
    agent and return its structured context payload. Coming-soon /
    tap-less domains short-circuit without an LLM call."""
    ocf_def = registry.get(domain_key)

    if ocf_def.status != "active" or not ocf_def.context_taps:
        return {
            "domain": ocf_def.domain_key,
            "status": ocf_def.status,
            "query": query,
            "role": role,
            "ontology_context": ocf_def.ontology_context_block(),
            "semantic_glossary": {},
            "contexttaps_used": [],
            "contexttaps_denied": [],
            "summary": (
                f"The {ocf_def.display_name} domain is not yet active — no "
                f"ContextTaps are registered. This query could not be answered "
                f"from {ocf_def.display_name} data."
            ),
        }

    graph = _compiled_graph_for(domain_key)
    initial_state: OCFState = {
        "domain_key": domain_key,
        "query": query,
        "role": role,
        "session_id": session_id,
        "trace_id": trace_id,
        "messages": [],
        "react_iterations": 0,
        "max_react_iterations": get_settings().max_react_iterations,
        "taps_used": [],
        "taps_denied": [],
        "context": None,
    }
    final_state = await graph.ainvoke(initial_state)
    return final_state["context"]
