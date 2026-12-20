"""
Direct, vendor-standard chat model builders — no enterprise gateway
involved. Use these when you have a plain OpenAI or Anthropic API key
rather than routing through an internal gateway (``common/llm_auth.py``
handles the gateway-routed families instead).

Selected via ``common/model_registry.py``'s "openai_direct" /
"anthropic_direct" families, or as the default ("no active-model
override") path when ``LLM_PROVIDER=openai`` or ``LLM_PROVIDER=anthropic``
— see ``common/llm_auth.py::build_chat_model()``, the single choke
point every real Orchestrator/Sub Agent/OCF LLM call goes through.

Add a new function here (plus a registry entry in
``common/model_registry.py`` and a dispatch branch in
``build_chat_model()``) to plug in another vendor's standard API.
"""

from __future__ import annotations

from typing import Optional


def build_openai_chat_model(settings, temperature: Optional[float] = None, model_name: Optional[str] = None):
    """Build a LangChain ``ChatOpenAI`` instance against the standard
    OpenAI API (or any OpenAI-API-compatible endpoint, via
    ``OPENAI_BASE_URL`` — e.g. Azure OpenAI's compatible mode, a local
    vLLM/Ollama server, etc.)."""
    from langchain_openai import ChatOpenAI

    if not settings.openai_api_key:
        raise ValueError("OPENAI_API_KEY is not set — required for direct OpenAI (or OpenAI-compatible) models.")

    return ChatOpenAI(
        model=model_name or settings.llm_model,
        api_key=settings.openai_api_key,
        base_url=settings.openai_base_url or None,
        temperature=(temperature if temperature is not None else settings.llm_temperature),
        max_tokens=settings.llm_max_tokens,
    )


def build_anthropic_chat_model(settings, temperature: Optional[float] = None, model_name: Optional[str] = None):
    """Build a LangChain ``ChatAnthropic`` instance against the
    standard Anthropic API (not Vertex AI Model Garden — see
    ``common/llm_auth.py::build_vertex_gateway_chat_model`` for that).

    Requires the optional ``langchain-anthropic`` package (not pinned
    in requirements.txt by default, to avoid disturbing this project's
    carefully pinned dependency stack — add it yourself if you want to
    use this family: ``pip install langchain-anthropic``)."""
    try:
        from langchain_anthropic import ChatAnthropic
    except ImportError as e:
        raise RuntimeError(
            "Direct Anthropic models require the optional 'langchain-anthropic' "
            "package, which isn't installed. Run 'pip install langchain-anthropic' "
            "(see common/llm_providers.py for why it isn't pinned by default)."
        ) from e

    if not settings.anthropic_api_key:
        raise ValueError("ANTHROPIC_API_KEY is not set — required for direct Anthropic models.")

    return ChatAnthropic(
        model=model_name or settings.llm_model,
        api_key=settings.anthropic_api_key,
        temperature=(temperature if temperature is not None else settings.llm_temperature),
        max_tokens_to_sample=settings.llm_max_tokens,
    )
