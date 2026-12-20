"""LangGraph node functions for the Orchestrating Agent."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Optional

from langchain_core.messages import HumanMessage, SystemMessage

from common import observability
from common.config import get_settings
from common.llm_auth import ainvoke_with_retry, build_chat_model
from common.progress import emit_event
from ocf import registry
from orchestrator.prompts import COMBINE_PROMPT, DECOMPOSE_PROMPT, NOTHING_RELEVANT_ANSWER
from orchestrator.state import OrchestratorState
from sub_agents.agent_common import run_sub_agent

logger = logging.getLogger(__name__)


def _get_llm(temperature: float | None = None, purpose: str = "generic"):
    return build_chat_model(get_settings(), temperature=temperature, purpose=purpose)


def _get_callbacks(state: OrchestratorState) -> list:
    handler = observability.get_langfuse_callback_handler(trace_id=state.get("trace_id"))
    return [handler] if handler else []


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


def _parse_json_llm_response(content) -> dict:
    text = _extract_text(content).strip()
    if "```json" in text:
        text = text.split("```json", 1)[1].split("```")[0]
    elif "```" in text:
        text = text.split("```", 1)[1].split("```")[0]
    return json.loads(text.strip())


def _domain_catalog() -> str:
    lines = []
    for ocf_def in registry.all_ocfs():
        tag = "ACTIVE" if ocf_def.status == "active" else "COMING SOON"
        lines.append(f"- {ocf_def.domain_key} [{tag}]: {ocf_def.description}")
    return "\n".join(lines)


def _is_rate_limit_text(error_text: str) -> bool:
    return "RateLimitError" in error_text or "429" in error_text


def _friendly_llm_error(error_text: str) -> str:
    if _is_rate_limit_text(error_text):
        return (
            "I hit a temporary rate limit on the LLM gateway while answering this — "
            "please try again in a moment."
        )
    return "I ran into an unexpected error while answering this — please try again."


async def decompose(state: OrchestratorState) -> OrchestratorState:
    """Identify which registered domain(s) this query belongs
    to, decomposing cross-domain queries into one sub-query per
    domain."""
    logger.info("NODE: decompose")
    trace = observability.get_trace(state.get("trace_id"))
    await emit_event("decompose_started", {})

    prompt = DECOMPOSE_PROMPT.format(domain_catalog=_domain_catalog(), query=state["query"])
    llm = _get_llm(temperature=0.0, purpose="decompose")
    decomposition: dict[str, str] = {}

    try:
        response = await ainvoke_with_retry(
            llm,
            [SystemMessage(content="You are a services query router/decomposer."), HumanMessage(content=prompt)],
            config={"callbacks": _get_callbacks(state)},
        )
        try:
            decomposition = _parse_json_llm_response(response.content)
            if not isinstance(decomposition, dict):
                decomposition = {}
        except (json.JSONDecodeError, ValueError) as e:
            logger.warning("Could not parse decomposition JSON: %s", e)
            decomposition = {}
    except Exception as e:
        logger.exception("decompose LLM call failed")
        state["decompose_error"] = str(e)
        observability.log_span(
            trace, "orchestrator.decompose",
            input_data={"query": state["query"]}, output_data={"error": str(e)}, level="ERROR",
        )
        await emit_event("decompose_failed", {"error": str(e)})
        return state

    known_domains = {d.domain_key for d in registry.all_ocfs()}
    decomposition = {k: v for k, v in decomposition.items() if k in known_domains}

    state["decomposition"] = decomposition
    observability.log_span(
        trace, "orchestrator.decompose",
        input_data={"query": state["query"]},
        output_data={"decomposition": decomposition},
    )
    logger.info("Decomposed into domains: %s", list(decomposition.keys()))
    await emit_event("decompose_done", {"domains": list(decomposition.keys())})
    return state


async def dispatch(state: OrchestratorState) -> OrchestratorState:
    """Call every relevant domain's Sub Agent (in parallel) with its
    decomposed sub-query."""
    logger.info("NODE: dispatch")
    trace = observability.get_trace(state.get("trace_id"))
    decomposition = state.get("decomposition") or {}
    await emit_event("dispatch_started", {"domains": list(decomposition.keys())})

    async def _call(domain_key: str, sub_query: str):
        await emit_event("sub_agent_started", {"domain": domain_key})
        display_name = registry.get(domain_key).display_name
        response = await run_sub_agent(
            domain_key, display_name, sub_query,
            role=state.get("role"), session_id=state.get("session_id"), trace_id=state.get("trace_id"),
        )
        await emit_event("sub_agent_done", {"domain": domain_key, "status": response.get("status")})
        return response

    domain_keys = list(decomposition.keys())
    results = await asyncio.gather(*[_call(k, decomposition[k]) for k in domain_keys], return_exceptions=True)

    responses: dict[str, dict] = {}
    dispatch_errors: dict[str, str] = {}
    for domain_key, item in zip(domain_keys, results):
        if isinstance(item, Exception):
            logger.exception("Sub Agent dispatch error for domain '%s'", domain_key, exc_info=item)
            dispatch_errors[domain_key] = str(item)
            await emit_event("sub_agent_failed", {"domain": domain_key, "error": str(item)})
            continue
        responses[domain_key] = item

    state["sub_agent_responses"] = responses
    state["dispatch_errors"] = dispatch_errors
    observability.log_span(
        trace, "orchestrator.dispatch",
        input_data={"decomposition": decomposition},
        output_data={"domains_responded": list(responses.keys()), "domains_failed": list(dispatch_errors.keys())},
    )
    return state


def _find_tap_result(responses: dict, domain: str, tap_id: str) -> Optional[Any]:
    """Look up the actual result payload for a (domain, tap_id) pair from
    this turn's sub_agent_responses — used to attach real data rows to a
    visualization the LLM only referenced by id, never re-typed itself."""
    domain_response = responses.get(domain) or {}
    context = domain_response.get("context") or {}
    for tap in context.get("contexttaps_used") or []:
        if tap.get("tap_id") == tap_id:
            return tap.get("result")
    return None


def _rows_from_tap_result(result: Any) -> list[dict]:
    """Normalize a ContextTap's raw result into a list-of-dicts table,
    whatever its shape (a {"data": [...]} envelope, a bare list, or a
    single dict treated as one row)."""
    if isinstance(result, dict) and isinstance(result.get("data"), list):
        return result["data"]
    if isinstance(result, list):
        return result
    if isinstance(result, dict):
        return [result]
    return []


def _attach_visualization_data(raw_visualizations: list[dict], responses: dict) -> list[dict]:
    """Validate each LLM-proposed visualization against what was actually
    used this turn, and attach its real data rows server-side. Silently
    drops any visualization referencing a domain/tap_id that wasn't
    actually called (fail-soft — a bad viz hint shouldn't break the
    answer)."""
    attached = []
    for viz in raw_visualizations:
        domain = viz.get("domain")
        tap_id = viz.get("tap_id")
        result = _find_tap_result(responses, domain, tap_id) if domain and tap_id else None
        if result is None:
            logger.warning("Dropping visualization referencing unknown domain/tap_id: %s/%s", domain, tap_id)
            continue
        rows = _rows_from_tap_result(result)
        if not rows:
            continue
        attached.append({
            "title": viz.get("title") or tap_id,
            "type": viz.get("type") or "table",
            "domain": domain,
            "tap_id": tap_id,
            "x_field": viz.get("x_field"),
            "y_field": viz.get("y_field"),
            "data": rows,
        })
    return attached


async def combine(state: OrchestratorState) -> OrchestratorState:
    """Synthesize every Sub Agent's returned context into one final
    answer for the user, plus any table/chart-worthy visualizations."""
    logger.info("NODE: combine")
    trace = observability.get_trace(state.get("trace_id"))
    responses = state.get("sub_agent_responses") or {}
    decompose_error = state.get("decompose_error")
    dispatch_errors = state.get("dispatch_errors") or {}
    await emit_event("combine_started", {})

    if not responses:
        if decompose_error:
            state["final_answer"] = _friendly_llm_error(decompose_error)
        elif dispatch_errors:
            # Something was actually attempted and failed (e.g. an LLM
            # rate limit mid-turn) — say so honestly instead of implying
            # the question didn't match any domain.
            combined_errors = " | ".join(dispatch_errors.values())
            state["final_answer"] = _friendly_llm_error(combined_errors)
        else:
            state["final_answer"] = NOTHING_RELEVANT_ANSWER
        state["visualizations"] = []
        observability.log_span(trace, "orchestrator.combine", output_data={"final_answer": state["final_answer"]})
        return state

    prompt = COMBINE_PROMPT.format(
        query=state["query"],
        sub_agent_responses=json.dumps(responses, default=str, indent=2),
    )
    llm = _get_llm(temperature=0.0, purpose="combine")

    try:
        response = await ainvoke_with_retry(
            llm,
            [SystemMessage(content="You are the Orchestrating Agent."), HumanMessage(content=prompt)],
            config={"callbacks": _get_callbacks(state)},
        )
    except Exception as e:
        logger.exception("combine LLM call failed")
        state["final_answer"] = _friendly_llm_error(str(e))
        state["visualizations"] = []
        observability.log_span(trace, "orchestrator.combine", output_data={"error": str(e)}, level="ERROR")
        return state

    try:
        parsed = _parse_json_llm_response(response.content)
        answer = parsed.get("answer") or ""
        raw_visualizations = parsed.get("visualizations") or []
    except (json.JSONDecodeError, ValueError) as e:
        logger.warning("Could not parse combine JSON, falling back to raw text: %s", e)
        answer = _extract_text(response.content)
        raw_visualizations = []

    state["final_answer"] = answer
    state["visualizations"] = _attach_visualization_data(raw_visualizations, responses)

    observability.log_span(
        trace, "orchestrator.combine",
        input_data={"domains": list(responses.keys())},
        output_data={"final_answer": state["final_answer"], "visualization_count": len(state["visualizations"])},
    )
    return state
