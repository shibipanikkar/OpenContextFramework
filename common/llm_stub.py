"""
Deterministic stub chat model for testing the full Orchestrator ->
Sub Agent -> OCF -> ContextTap pipeline without a working LLM gateway
connection. Enabled via ``LLM_STUB_MODE=true`` (see common/config.py).

This exercises every piece of *plumbing* a real model call would:
JSON response parsing in the Orchestrator's decompose/combine nodes,
the OCF agent's ReAct tool-calling loop, state transitions, and
visualization attachment — using simple, fully deterministic rules
instead of real reasoning.

What this CANNOT validate (inherent to being a stub, not a bug):
reasoning quality — correct domain routing for an ambiguous query,
correct choice of *which* tool to call for a given question, or a
well-written natural-language summary. For those, you need a real
model. To maximize plumbing coverage instead, the stub deliberately
takes the "call everything" approach: every ACTIVE domain is dispatched
to, and every one of its ContextTaps gets called once with placeholder
arguments inferred from its own args_schema.

Switch back to a real model by setting LLM_STUB_MODE=false (or
removing it) once real LLM gateway credentials are available — no
other code changes are needed; every call site here routes through the
same ``build_chat_model()`` choke point real models use.
"""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any, Optional

from langchain_core.messages import AIMessage, ToolMessage

logger = logging.getLogger(__name__)

STUB_TAG = "[STUB LLM]"


def _stub_value_for_schema(prop_schema: dict) -> Any:
    """A deterministic placeholder value for one JSON-schema property.
    Not a guess at *correct* input for any specific tool — a tap may
    well error on this value, which is fine: the error-handling path
    (ocf.agent_common._execute_taps_node's try/except) is itself part
    of the plumbing this stub is meant to exercise."""
    json_type = prop_schema.get("type")
    if json_type == "integer":
        return 1
    if json_type == "number":
        return 1.0
    if json_type == "boolean":
        return True
    if json_type == "array":
        return []
    if json_type == "object":
        return {}
    return "stub-test-value"


def _stub_args_for_tool(tool: Any) -> dict:
    """Build a kwargs dict covering every required argument of a bound
    LangChain tool, from its own args_schema — works for both
    dynamic-tap-generated tools (pydantic model) and MCP-discovered
    tools (plain JSON-schema dict)."""
    try:
        schema = tool.args_schema
        if not isinstance(schema, dict):
            schema = schema.model_json_schema()
    except Exception:
        logger.warning("%s could not introspect args_schema for tool '%s' — calling with no args.", STUB_TAG, getattr(tool, "name", "?"))
        return {}

    properties = schema.get("properties") or {}
    required = set(schema.get("required") or properties.keys())
    return {name: _stub_value_for_schema(prop_schema) for name, prop_schema in properties.items() if name in required}


class _BoundStubChatModel:
    """Returned by ``StubChatModel.bind_tools(tools)`` — mimics a
    tool-bound LangChain chat model for the OCF reasoning ReAct loop
    (``ocf/agent_common.py::_reasoning_node``)."""

    def __init__(self, tools: list):
        self._tools = tools

    async def ainvoke(self, messages, config: Optional[dict] = None) -> AIMessage:
        # A ToolMessage already in the conversation means we've already
        # made one tool-calling pass this turn — stop looping so the
        # ReAct graph terminates deterministically after exactly one pass.
        already_called = any(isinstance(m, ToolMessage) for m in messages)
        if already_called or not self._tools:
            return AIMessage(content=(
                f"{STUB_TAG} Finished a deterministic test pass "
                f"({len(self._tools)} tool(s) were available). No further "
                f"tools will be called by the stub."
            ))

        tool_calls = [
            {"name": tool.name, "args": _stub_args_for_tool(tool), "id": f"stub-{uuid.uuid4().hex[:8]}"}
            for tool in self._tools
        ]
        logger.info("%s calling %d tool(s): %s", STUB_TAG, len(tool_calls), [tc["name"] for tc in tool_calls])
        return AIMessage(content="", tool_calls=tool_calls)


class StubChatModel:
    """Deterministic drop-in replacement for a real LangChain chat
    model, selected by ``purpose`` (set by each call site via
    ``build_chat_model(..., purpose=...)``) so it returns the right
    response shape for whichever prompt is calling it. See module
    docstring for what this can/cannot validate."""

    def __init__(self, purpose: str = "generic"):
        self.purpose = purpose

    def bind_tools(self, tools: list) -> "_BoundStubChatModel":
        return _BoundStubChatModel(tools)

    async def ainvoke(self, messages, config: Optional[dict] = None) -> AIMessage:
        if self.purpose == "decompose":
            return self._decompose_response()
        if self.purpose == "combine":
            return self._combine_response()
        # "ocf_summarize", "ocf_reasoning" (only reached if a domain has
        # zero tools, since bind_tools() is used otherwise), or any
        # future/unlabeled call site.
        return AIMessage(content=f"{STUB_TAG} Deterministic stub response (purpose='{self.purpose}').")

    def _decompose_response(self) -> AIMessage:
        # Route to every ACTIVE domain (not just ones that genuinely
        # match the query) so dispatch -> OCF -> combine gets exercised
        # end-to-end for every registered domain without needing real
        # query understanding, which a stub cannot provide.
        from ocf import registry

        domains = {
            d.domain_key: f"{STUB_TAG} stub sub-query routed to '{d.domain_key}' (every active domain is dispatched to in stub mode)"
            for d in registry.all_ocfs() if d.status == "active"
        }
        logger.info("%s decompose routing to all active domains: %s", STUB_TAG, list(domains.keys()))
        return AIMessage(content=json.dumps(domains))

    def _combine_response(self) -> AIMessage:
        payload = {
            "answer": (
                f"{STUB_TAG} This is a deterministic stub answer — no real LLM call was made. "
                f"Each dispatched domain's ContextTaps were still called for real; see "
                f"`sub_agent_responses` / `contexttaps_used` in the full response for actual data."
            ),
            "visualizations": [],
        }
        return AIMessage(content=json.dumps(payload))
