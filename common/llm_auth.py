"""
LLM authentication for models served behind an enterprise API gateway.

Supports two gateway auth shapes out of the box:

- OAuth2 ``client_credentials`` (RFC 6749) token refresh, attached as a
  Bearer token — used for Vertex AI Model Garden-routed models
  (``build_vertex_gateway_chat_model``) and, by default, any other
  OpenAI-compatible gateway route (the fallback path in
  ``build_chat_model``).
- HTTP Basic auth (``base64(client_id:client_secret)``) — used for
  gateways that authenticate OpenAI-compatible routes this way
  (``build_gateway_basic_auth_chat_model``).

The OAuth2 token fetch itself is pluggable via ``LLM_AUTH_BACKEND``
(see ``_fetch_gateway_token`` below): a standards-only "generic"
backend (plain HTTP POST per RFC 6749, no vendor package required) is
the default, with room to plug in a vendor-specific SDK or any other
custom token-fetch function via a dotted import path.

For models that don't sit behind a gateway at all (a standard OpenAI
or Anthropic API key), see ``common/llm_providers.py`` instead.
"""

from __future__ import annotations

import base64
import importlib
import json
import logging
import math
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Optional

import httpx

logger = logging.getLogger(__name__)


def _disable_aia_auth_dotenv_autoload() -> None:
    """The optional ``aia_auth`` backend's ``aia_auth.conf`` auto-loads
    a ``.env`` at import time in a way that can raise on Windows/
    OneDrive paths and leaks blank env vars into ``os.environ``. Make
    that auto-load a no-op; client id/secret are passed to it
    explicitly instead. A no-op if ``aia_auth`` isn't installed."""
    try:
        import dotenv.main as _dotenv_main

        _dotenv_main.find_dotenv = lambda *args, **kwargs: ""
    except Exception as e:  # pragma: no cover - best-effort workaround
        logger.debug("Could not patch python-dotenv find_dotenv: %s", e)


_disable_aia_auth_dotenv_autoload()

try:
    from google.auth.credentials import Credentials as _GoogleCredentials  # type: ignore

    _GOOGLE_AUTH_AVAILABLE = True
except ImportError:
    _GoogleCredentials = object  # type: ignore
    _GOOGLE_AUTH_AVAILABLE = False

try:
    from aia_auth import auth as _aia_auth  # type: ignore

    _AIA_AUTH_AVAILABLE = True
except (ImportError, OSError) as e:
    _aia_auth = None
    _AIA_AUTH_AVAILABLE = False
    logger.debug(
        "Optional 'aia_auth' backend not available (only needed if "
        "LLM_AUTH_BACKEND=aia_auth is set) — Error: %s", e
    )


def get_correlation_id() -> str:
    return str(uuid.uuid4())


def decode_jwt_exp(token: str) -> Optional[int]:
    """Decode a JWT and return its 'exp' claim without verifying signature."""
    try:
        parts = token.split(".")
        if len(parts) != 3:
            return None
        payload = parts[1]
        padding = 4 - len(payload) % 4
        if padding != 4:
            payload += "=" * padding
        decoded = base64.b64decode(payload)
        return json.loads(decoded).get("exp")
    except Exception as e:
        logger.warning("Could not decode JWT exp claim: %s", e)
        return None


@dataclass
class LLMAuthSettings:
    """Auth configuration for an OAuth2 ``client_credentials``-fronted
    gateway route."""

    client_id: Optional[str]
    client_secret: Optional[str]
    base_url: str
    model: str
    use_sso: bool
    server_side_token_refresh: bool
    static_bearer_token: Optional[str]
    ssl_cert_file: Optional[str]
    gcp_project: str
    gcp_location: str
    auth_backend: str
    auth_token_url: Optional[str]


def get_llm_auth_settings(settings) -> LLMAuthSettings:
    """Build LLM gateway auth settings from ``common.config.Settings``
    (single source of truth for env parsing)."""
    return LLMAuthSettings(
        client_id=settings.client_id,
        client_secret=settings.client_secret,
        base_url=settings.llm_base_url,
        model=settings.llm_model,
        use_sso=settings.use_sso,
        server_side_token_refresh=settings.enable_token_refresh_at_server_side,
        static_bearer_token=settings.llm_static_bearer_token,
        ssl_cert_file=settings.ssl_cert_file,
        gcp_project=settings.llm_gcp_project,
        gcp_location=settings.llm_gcp_location,
        auth_backend=settings.llm_auth_backend,
        auth_token_url=settings.llm_auth_token_url,
    )


def is_claude_model(model: str) -> bool:
    """True for Anthropic Claude models served via Vertex AI Model
    Garden (the gateway's ``/genai/gcp/...``-style route)."""
    return model.lower().startswith("claude")


def _validate_client_credentials(settings: LLMAuthSettings) -> None:
    placeholder_id = {None, "", "Insert_your_client_id_here"}
    placeholder_secret = {None, "", "Insert_your_client_secret_here"}
    if settings.client_id in placeholder_id or settings.client_secret in placeholder_secret:
        raise ValueError(
            "CLIENT_ID / CLIENT_SECRET are not set. Set them in .env, or set "
            "USE_SSO=true, or set LLM_STATIC_BEARER_TOKEN for local testing."
        )


def _generic_oauth2_client_credentials(client_id, client_secret, token_url, verify=True):
    """Standards-only OAuth2 ``client_credentials`` grant (RFC 6749) —
    no vendor-specific SDK required. This is the default
    ``LLM_AUTH_BACKEND``; works against any spec-compliant token
    endpoint (``LLM_AUTH_TOKEN_URL``)."""
    if not token_url:
        raise RuntimeError(
            "LLM_AUTH_TOKEN_URL is not set — required for the default "
            "'generic' OAuth2 client_credentials backend. Set it to your "
            "gateway's token endpoint, or set LLM_STATIC_BEARER_TOKEN for "
            "local testing, or choose a different LLM_AUTH_BACKEND."
        )
    resp = httpx.post(
        token_url,
        data={"grant_type": "client_credentials", "client_id": client_id, "client_secret": client_secret},
        verify=verify,
        timeout=30.0,
    )
    resp.raise_for_status()
    data = resp.json()
    return SimpleNamespace(token=data["access_token"], expires_in=data.get("expires_in", 3600))


def _fetch_gateway_token(settings: LLMAuthSettings):
    """Fetch a fresh gateway bearer token via the configured
    ``LLM_AUTH_BACKEND``:

    - "generic" (default): standards-only OAuth2 ``client_credentials``
      HTTP POST (see ``_generic_oauth2_client_credentials``), no extra
      package required.
    - "aia_auth": an optional, Dell-gateway-specific backend (requires
      the 'aia-auth-client' package) — kept only for backward
      compatibility with existing Dell GenAI gateway deployments.
    - "module.path:function_name": a custom pluggable backend for any
      other vendor/gateway auth shape — must be a callable
      ``(client_id, client_secret) -> object`` with a ``.token``
      attribute (and optionally ``.expires_in``).
    """
    _validate_client_credentials(settings)
    backend_name = settings.auth_backend or "generic"
    logger.info("Fetching new LLM gateway bearer token via client_credentials (backend='%s')", backend_name)

    if backend_name == "generic":
        verify = _build_ssl_verify_arg(settings.ssl_cert_file)
        return _generic_oauth2_client_credentials(
            settings.client_id, settings.client_secret, settings.auth_token_url, verify=verify
        )

    if backend_name == "aia_auth":
        if not _AIA_AUTH_AVAILABLE:
            raise RuntimeError(
                "LLM_AUTH_BACKEND=aia_auth but the optional 'aia-auth-client' "
                "package is not installed. Install it, or switch to the "
                "default LLM_AUTH_BACKEND=generic (standards-only OAuth2 "
                "client_credentials) with LLM_AUTH_TOKEN_URL set instead."
            )
        return _aia_auth.client_credentials(settings.client_id, settings.client_secret)

    module_path, _, func_name = backend_name.partition(":")
    if not func_name:
        raise ValueError(
            f"Invalid LLM_AUTH_BACKEND '{backend_name}' — expected 'generic', "
            f"'aia_auth', or a custom backend as 'module.path:function_name'."
        )
    backend_fn = getattr(importlib.import_module(module_path), func_name)
    return backend_fn(settings.client_id, settings.client_secret)


class ClientCredentialsAuth(httpx.Auth):
    """httpx.Auth implementation that performs client-side OAuth2
    client-credentials token fetch/refresh and attaches the bearer
    token (plus a correlation id) to every outgoing request."""

    def __init__(self, settings: LLMAuthSettings):
        self.settings = settings
        self.token: Optional[str] = settings.static_bearer_token
        self.last_refreshed = math.floor(time.time())
        self.valid_until = (
            math.floor(time.time()) + 10**9
            if settings.static_bearer_token
            else math.floor(time.time()) - 1
        )

    def auth_flow(self, request: httpx.Request):
        request.headers["x-correlation-id"] = get_correlation_id()
        request.headers["Authorization"] = f"Bearer {self._get_bearer_token()}"
        yield request

    def _is_expired(self) -> bool:
        return time.time() >= self.valid_until

    def _get_bearer_token(self) -> str:
        if not self._is_expired() and self.token:
            return self.token

        resp = _fetch_gateway_token(self.settings)
        self.token = resp.token
        self.last_refreshed = math.floor(time.time())
        self.valid_until = self.last_refreshed + getattr(resp, "expires_in", 3600)
        exp_claim = decode_jwt_exp(self.token)
        logger.info("LLM gateway token refreshed, exp_claim=%s", exp_claim)
        return self.token


def build_default_headers() -> dict:
    return {
        "x-correlation-id": get_correlation_id(),
        "accept": "*/*",
        "Content-Type": "application/json",
    }


def _build_ssl_verify_arg(cert_file: Optional[str]):
    """Resolve the ``verify`` argument for ``httpx.Client`` using the OS
    certificate store instead of certifi (see reference implementation
    for why — avoids OneDrive-placeholder cert file read errors).

    Delegates to ``common.ssl_utils`` so every outbound httpx client in
    this project (LLM gateway, Langfuse, dynamic API/GraphQL
    ContextTaps) shares the same corporate-proxy-aware TLS handling."""
    from common.ssl_utils import build_ssl_verify_arg

    return build_ssl_verify_arg(cert_file)


def build_http_client(settings: LLMAuthSettings) -> httpx.Client:
    verify = _build_ssl_verify_arg(settings.ssl_cert_file)
    return httpx.Client(auth=ClientCredentialsAuth(settings), verify=verify, timeout=60.0)


def build_async_http_client(settings: LLMAuthSettings) -> httpx.AsyncClient:
    verify = _build_ssl_verify_arg(settings.ssl_cert_file)
    return httpx.AsyncClient(auth=ClientCredentialsAuth(settings), verify=verify, timeout=60.0)


class GatewayCredentials(_GoogleCredentials):
    """``google.auth.credentials.Credentials`` subclass that
    authenticates against the configured gateway's client_credentials
    flow instead of real GCP credentials — required by
    ``ChatAnthropicVertex`` to call Claude models via a gateway."""

    def __init__(self, settings: LLMAuthSettings):
        if not _GOOGLE_AUTH_AVAILABLE:
            raise RuntimeError(
                "google-auth is not installed. Install 'google-auth' "
                "(pulled in by langchain-google-vertexai / anthropic[vertex]) "
                "to use Claude models via Vertex AI."
            )
        super().__init__()

        self.settings = settings
        self.token: Optional[str] = settings.static_bearer_token
        self.expiry: Optional[datetime] = (
            datetime.now(timezone.utc) + timedelta(days=365)
            if settings.static_bearer_token
            else None
        )

    @property
    def expired(self) -> bool:
        if self.expiry is None:
            return True
        return datetime.now(timezone.utc) >= self.expiry

    @property
    def valid(self) -> bool:
        return self.token is not None and not self.expired

    def refresh(self, request) -> None:
        resp = _fetch_gateway_token(self.settings)
        self.token = resp.token
        self.expiry = datetime.now(timezone.utc) + timedelta(
            seconds=getattr(resp, "expires_in", 3600)
        )
        exp_claim = decode_jwt_exp(self.token)
        logger.info("LLM gateway token refreshed, exp_claim=%s", exp_claim)


def build_plain_http_client(settings: LLMAuthSettings) -> httpx.Client:
    verify = _build_ssl_verify_arg(settings.ssl_cert_file)
    return httpx.Client(verify=verify, timeout=60.0)


def build_plain_async_http_client(settings: LLMAuthSettings) -> httpx.AsyncClient:
    verify = _build_ssl_verify_arg(settings.ssl_cert_file)
    return httpx.AsyncClient(verify=verify, timeout=60.0)


def build_vertex_gateway_chat_model(settings, temperature: Optional[float] = None, model_name: Optional[str] = None):
    """Build a LangChain ``ChatAnthropicVertex`` instance pointed at an
    enterprise gateway's ``/genai/gcp/...``-style Vertex AI Model
    Garden route, authenticated via OAuth2 ``client_credentials``
    (``LLM_AUTH_BACKEND`` — see ``_fetch_gateway_token``).

    ``model_name`` overrides ``settings.llm_model`` for this one build —
    used by ``common/llm_connectivity.py``'s Control Plane connectivity
    tester to try other Vertex Model Garden models (e.g. Gemini, which
    many gateways expose through the same Anthropic-compatible request
    shape as Claude) without touching the global ``.env``/restarting."""
    try:
        from anthropic import AnthropicVertex, AsyncAnthropicVertex
        from langchain_google_vertexai.model_garden import ChatAnthropicVertex
    except ImportError as e:
        raise RuntimeError(
            f"LLM_MODEL='{settings.llm_model}' requires 'anthropic[vertex]' and "
            f"'langchain_google_vertexai' (pinned versions in requirements.txt), "
            f"but they're not importable in this Python environment ({e}). This "
            f"usually means the process isn't running from the project's .venv — "
            f"run via '.venv\\Scripts\\python -m uvicorn main:app ...' (or activate "
            f"the venv first) instead of a bare 'python'/global interpreter."
        ) from e

    auth_settings = get_llm_auth_settings(settings)
    resolved_model = model_name or auth_settings.model
    credentials = GatewayCredentials(auth_settings)
    http_client = build_plain_http_client(auth_settings)
    http_async_client = build_plain_async_http_client(auth_settings)
    default_headers = build_default_headers()

    resolved_temperature = (
        temperature if temperature is not None else settings.llm_temperature
    )

    llm = ChatAnthropicVertex(
        model_name=resolved_model,
        project=auth_settings.gcp_project,
        location=auth_settings.gcp_location,
        base_url=auth_settings.base_url,
        credentials=credentials,
        additional_headers=default_headers,
        temperature=(None if resolved_temperature == 0.0 else resolved_temperature),
        max_tokens=settings.llm_max_tokens,
    )

    llm.client = AnthropicVertex(
        project_id=auth_settings.gcp_project,
        region=auth_settings.gcp_location,
        base_url=auth_settings.base_url,
        max_retries=0,
        credentials=credentials,
        http_client=http_client,
        default_headers=default_headers,
        timeout=llm.timeout,
    )
    llm.async_client = AsyncAnthropicVertex(
        project_id=auth_settings.gcp_project,
        region=auth_settings.gcp_location,
        base_url=auth_settings.base_url,
        max_retries=0,
        credentials=credentials,
        http_client=http_async_client,
        default_headers=default_headers,
        timeout=llm.timeout,
    )
    return llm


def build_gateway_basic_auth_chat_model(settings, temperature: Optional[float] = None, model_name: Optional[str] = None):
    """Build a LangChain ``ChatOpenAI`` instance for an OpenAI-compatible
    gateway route that authenticates with HTTP **Basic** auth
    (``base64(LLM_CLIENT_ID:LLM_CLIENT_SECRET)``) instead of OAuth2 —
    sent as the ``Authorization`` header (overriding the OpenAI SDK's
    default Bearer scheme), plus two extra headers carrying the same
    id/secret as plain values (header names configurable via
    ``LLM_GATEWAY_CLIENT_ID_HEADER`` / ``LLM_GATEWAY_CLIENT_SECRET_HEADER``
    — some gateways expect vendor-prefixed names, e.g.
    ``x-dell-client-id``). ``LLM_API_KEY`` is only a fallback
    ``api_key`` value if client_id/secret aren't set."""
    import httpx
    from langchain_openai import ChatOpenAI

    if not settings.llm_client_id or not settings.llm_client_secret:
        raise ValueError("LLM_CLIENT_ID / LLM_CLIENT_SECRET are not set — required for this gateway's Basic-auth models.")

    resolved_model = model_name or settings.llm_model
    basic_auth = base64.b64encode(f"{settings.llm_client_id}:{settings.llm_client_secret}".encode()).decode()
    extra_headers = {
        settings.llm_gateway_client_id_header: settings.llm_client_id,
        settings.llm_gateway_client_secret_header: settings.llm_client_secret,
        "Authorization": f"Basic {basic_auth}",
    }
    verify = False if settings.llm_gateway_basic_auth_skip_ssl_verify else _build_ssl_verify_arg(settings.ssl_cert_file)
    http_client = httpx.Client(verify=verify, timeout=60.0)
    http_async_client = httpx.AsyncClient(verify=verify, timeout=60.0)

    return ChatOpenAI(
        model=resolved_model,
        base_url=settings.llm_openai_dev_base_url,
        api_key=basic_auth,  # required to be non-empty by the SDK; overridden by default_headers above
        default_headers=extra_headers,
        http_client=http_client,
        http_async_client=http_async_client,
        temperature=(temperature if temperature is not None else settings.llm_temperature),
        max_tokens=settings.llm_max_tokens,
    )


def build_chat_model(settings, temperature: Optional[float] = None, purpose: str = "generic"):
    """Build the LangChain chat model used by every real Orchestrator/
    Sub Agent/OCF LLM call — the single choke point for all pluggable
    LLM families.

    Resolution order:
    1. ``settings.llm_stub_mode`` — deterministic ``StubChatModel``
       (see ``common/llm_stub.py``), no real model call.
    2. An active-model override set via the Control Plane's "Test LLM
       Connectivity" module (``common/active_model.py``) — lets an ops
       user promote whichever model they just verified works to be
       what every real Orchestrator/Sub Agent/OCF LLM call uses,
       without editing ``.env``/restarting (the override file is
       re-read on every call). Dispatches on the model's ``family`` in
       ``common/model_registry.py``.
    3. ``settings.llm_provider`` — "openai" or "anthropic" call the
       vendor's API directly with a standard API key
       (``common/llm_providers.py``), no gateway involved.
    4. The default ("gateway"): ``settings.llm_model`` from ``.env`` —
       Claude/Gemini models route to ``ChatAnthropicVertex`` via OAuth2,
       everything else to a generic OpenAI-compatible ``ChatOpenAI``
       client, also via OAuth2 client_credentials (set an active-model
       override to use the Basic-auth gateway shape instead).

    ``purpose`` tells the stub which prompt shape is calling it (every
    real call site passes this; it's a no-op for a real model)."""
    if getattr(settings, "llm_stub_mode", False):
        from common.llm_stub import StubChatModel

        logger.info("LLM_STUB_MODE is enabled — using a deterministic StubChatModel (purpose='%s'), no real model call will be made.", purpose)
        return StubChatModel(purpose=purpose)

    from common.active_model import get_active_model
    from common.model_registry import find_model_config

    active_model_key = get_active_model()
    if active_model_key:
        try:
            model_cfg = find_model_config(active_model_key)
        except ValueError:
            logger.warning(
                "Active-model override '%s' is not a recognized model — ignoring it and falling back to LLM_MODEL from .env.",
                active_model_key,
            )
            model_cfg = None
        if model_cfg is not None:
            logger.info("Using active-model override '%s' (family='%s') for this LLM call.", active_model_key, model_cfg["family"])
            family = model_cfg["family"]
            if family == "vertex_gateway":
                return build_vertex_gateway_chat_model(settings, temperature=temperature, model_name=active_model_key)
            if family == "openai_gateway_basic_auth":
                return build_gateway_basic_auth_chat_model(settings, temperature=temperature, model_name=active_model_key)
            if family == "openai_direct":
                from common.llm_providers import build_openai_chat_model

                return build_openai_chat_model(settings, temperature=temperature, model_name=active_model_key)
            if family == "anthropic_direct":
                from common.llm_providers import build_anthropic_chat_model

                return build_anthropic_chat_model(settings, temperature=temperature, model_name=active_model_key)
            logger.warning("Active-model override '%s' has an unsupported family '%s' — falling back to LLM_MODEL from .env.", active_model_key, family)

    provider = (getattr(settings, "llm_provider", "gateway") or "gateway").lower()
    if provider == "openai":
        from common.llm_providers import build_openai_chat_model

        return build_openai_chat_model(settings, temperature=temperature)
    if provider == "anthropic":
        from common.llm_providers import build_anthropic_chat_model

        return build_anthropic_chat_model(settings, temperature=temperature)

    if is_claude_model(settings.llm_model):
        return build_vertex_gateway_chat_model(settings, temperature=temperature)

    from langchain_openai import ChatOpenAI

    auth_settings = get_llm_auth_settings(settings)
    http_client = build_http_client(auth_settings)
    http_async_client = build_async_http_client(auth_settings)

    return ChatOpenAI(
        model=auth_settings.model,
        base_url=auth_settings.base_url,
        http_client=http_client,
        http_async_client=http_async_client,
        api_key="unused-auth-handled-by-http-client",
        default_headers=build_default_headers(),
        temperature=(
            temperature if temperature is not None else settings.llm_temperature
        ),
        max_tokens=settings.llm_max_tokens,
    )


def _is_rate_limit_error(e: Exception) -> bool:
    """Duck-typed so this works for both the Anthropic SDK's
    ``RateLimitError`` (Claude/Vertex path) and OpenAI's (the
    ChatOpenAI path) without importing either SDK's exception classes
    directly here."""
    status_code = getattr(e, "status_code", None)
    if status_code == 429:
        return True
    return "RateLimitError" in type(e).__name__


async def ainvoke_with_retry(
    llm,
    messages,
    config: Optional[dict] = None,
    max_attempts: int = 6,
    base_delay: float = 5.0,
    max_delay: float = 60.0,
):
    """``llm.ainvoke(...)`` with an outer exponential-backoff retry
    specifically for rate-limit (429) errors from the LLM gateway/API.

    The gateway's own client-side SDK retries are disabled
    (``max_retries=0`` in ``build_vertex_gateway_chat_model``) and
    LangChain's internal retry wrapper only gives a couple of short,
    fast attempts (observed: ~10s total) — nowhere near enough when the
    gateway is under sustained load (observed in practice: even
    trivial prompts failing most of the time, recovering within
    ~10-20s). This wraps the *whole* call with a longer, explicit
    backoff instead. Any non-rate-limit exception is raised
    immediately — this is not a general "retry everything" wrapper.
    """
    attempt = 0
    while True:
        try:
            return await llm.ainvoke(messages, config=config)
        except Exception as e:
            attempt += 1
            if not _is_rate_limit_error(e) or attempt >= max_attempts:
                raise
            delay = min(base_delay * (2 ** (attempt - 1)), max_delay)
            logger.warning(
                "Rate-limited by the LLM gateway/API (attempt %d/%d) — retrying in %.1fs. Error: %s",
                attempt, max_attempts, delay, e,
            )
            import asyncio

            await asyncio.sleep(delay)
