"""
Standalone LLM connectivity tester for the Control Plane's "Test LLM
Connectivity" module — sends one simple question directly to a
selected model (no OCF/ContextTap/Orchestrator involved at all) to
verify the configured LLM gateway/API connection + credentials are
working, and reports latency/errors clearly.

Model builders live in ``common/llm_auth.py`` (shared with the real
production ``build_chat_model()`` path) so a model verified here
behaves identically when promoted to the active model via
``common/active_model.py``. The registry of selectable models lives in
``common/model_registry.py``.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from langchain_core.messages import HumanMessage

from common.config import get_settings
from common.model_registry import AVAILABLE_MODELS, find_model_config

# Re-exported for backward compatibility with callers importing TEST_MODELS.
TEST_MODELS = AVAILABLE_MODELS


@dataclass
class ConnectivityTestResult:
    ok: bool
    model: str
    latency_ms: float
    response_text: str = ""
    error: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


async def test_model_connectivity(model_key: str, question: str) -> ConnectivityTestResult:
    """Send one message to ``model_key`` and report success/failure +
    latency — never raises; failures are captured in the result."""
    from common.llm_auth import build_gateway_basic_auth_chat_model, build_vertex_gateway_chat_model
    from common.llm_providers import build_anthropic_chat_model, build_openai_chat_model

    start = time.monotonic()
    try:
        model_cfg = find_model_config(model_key)
        settings = get_settings()
        family = model_cfg["family"]
        if family == "vertex_gateway":
            llm = build_vertex_gateway_chat_model(settings, temperature=0.0, model_name=model_key)
        elif family == "openai_gateway_basic_auth":
            llm = build_gateway_basic_auth_chat_model(settings, temperature=0.0, model_name=model_key)
        elif family == "openai_direct":
            llm = build_openai_chat_model(settings, temperature=0.0, model_name=model_key)
        elif family == "anthropic_direct":
            llm = build_anthropic_chat_model(settings, temperature=0.0, model_name=model_key)
        else:
            raise ValueError(f"Unsupported model family '{family}'")

        response = await llm.ainvoke([HumanMessage(content=question)])
        latency_ms = (time.monotonic() - start) * 1000
        content = response.content
        if isinstance(content, list):
            # Some providers (e.g. Claude) may return content blocks.
            text = "".join(
                block if isinstance(block, str) else block.get("text", "")
                for block in content
            )
        else:
            text = str(content)
        return ConnectivityTestResult(ok=True, model=model_key, latency_ms=latency_ms, response_text=text)
    except Exception as e:
        latency_ms = (time.monotonic() - start) * 1000
        return ConnectivityTestResult(ok=False, model=model_key, latency_ms=latency_ms, error=str(e))
