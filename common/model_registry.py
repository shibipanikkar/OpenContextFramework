"""
Shared registry of selectable LLM models — the single source of truth
for both:

- ``common/llm_auth.py`` (production ``build_chat_model()`` — applies
  an active-model override from ``common/active_model.py`` if set).
- ``common/llm_connectivity.py`` (the Control Plane's "Test LLM
  Connectivity" module — lets an ops user try any of these before
  promoting one to be the active model).

Each entry's ``family`` determines which builder function in
``common/llm_auth.py`` / ``common/llm_providers.py`` knows how to
construct a working client for it. This project ships support for
four pluggable families out of the box, so any standards-compliant
model/gateway combination can be added here without touching the
dispatch logic:

- "vertex_gateway": Claude / Gemini via Vertex AI Model Garden, behind
  an enterprise API gateway doing OAuth2 ``client_credentials``
  (RFC 6749) — ``build_vertex_gateway_chat_model()``.
- "openai_gateway_basic_auth": any OpenAI-compatible model served
  behind an enterprise API gateway that authenticates with HTTP Basic
  auth (``base64(client_id:client_secret)``) instead of OAuth2 —
  ``build_gateway_basic_auth_chat_model()``.
- "openai_direct": any OpenAI (or OpenAI-API-compatible) model called
  directly with a standard API key, no gateway involved —
  ``build_openai_chat_model()`` in ``common/llm_providers.py``.
- "anthropic_direct": any Anthropic Claude model called directly with
  a standard API key, no gateway involved —
  ``build_anthropic_chat_model()`` in ``common/llm_providers.py``.

Add new entries here (and, if needed, a new builder function) to wire
in another vendor or deployment shape — nothing else in the Orchestrator,
Sub Agents, or OCF layer needs to change.
"""

from __future__ import annotations

AVAILABLE_MODELS: list[dict[str, str]] = [
    {"key": "claude-sonnet-5", "label": "Claude Sonnet 5 (Gateway)", "family": "vertex_gateway"},
    {"key": "claude-opus-4-6", "label": "Claude Opus 4.6 (Gateway)", "family": "vertex_gateway"},
    {"key": "gemini-3.7-flash", "label": "Gemini 3.7 Flash (Gateway)", "family": "vertex_gateway"},
    {"key": "gpt-oss-120b", "label": "GPT-OSS 120B (Gateway, Basic auth)", "family": "openai_gateway_basic_auth"},
    {"key": "gpt-4o-mini", "label": "GPT-4o mini (Direct OpenAI API)", "family": "openai_direct"},
    {"key": "claude-sonnet-4-5-direct", "label": "Claude Sonnet 4.5 (Direct Anthropic API)", "family": "anthropic_direct"},
]


def find_model_config(model_key: str) -> dict:
    for m in AVAILABLE_MODELS:
        if m["key"] == model_key:
            return m
    raise ValueError(f"Unknown model '{model_key}' (must be one of {[m['key'] for m in AVAILABLE_MODELS]})")


def is_known_model(model_key: str) -> bool:
    return any(m["key"] == model_key for m in AVAILABLE_MODELS)
