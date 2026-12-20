"""
Shared auth-header resolution for every "connect to an external HTTP
service" integration in this project: dynamic "api"/"graphql"/"a2a"
ContextTaps (``ocf/dynamic_taps.py``) and MCP servers
(``ocf/mcp_manager.py``). All three support the same three auth types:

    "none"                      — no Authorization header.
    "bearer_static"             — a static token from an env var
                                   (``token_env``).
    "oauth2_client_credentials" — a client-credentials token fetch,
                                   cached until shortly before expiry
                                   (``token_url``/``client_id``/
                                   ``client_secret_env``/``scope``).
    "basic"                     — HTTP Basic auth, username/password
                                   both from env vars (``username_env``/
                                   ``password_env``).

Security: a secret is ALWAYS referenced by the *name* of an environment
variable with a required prefix (enforced by ``make_secret_resolver``),
never a literal value typed into the Control Plane UI/API or persisted
to on-disk YAML. The prefix requirement is the important guardrail: it
stops a Control-Plane-authored tap/agent/server registration from
referencing an unrelated secret already configured for something else
in this process (e.g. ``llm_static_bearer_token`` or
``backend_api_key``) and having it sent to an arbitrary external URL.
Each integration surface gets its own prefix — ``API_`` for dynamic
api/graphql/a2a taps (``ocf/<domain>/config/dynamic_taps.yaml``),
``MCP_`` for MCP servers (``ocf/<domain>/config/mcp_servers.yaml``) —
so a misconfigured/leaked name is traceable to which surface authored
it.
"""

from __future__ import annotations

import os
import re
import time
from typing import Callable, Optional

import httpx

from common.ssl_utils import build_ssl_verify_arg

SUPPORTED_AUTH_TYPES = ("none", "bearer_static", "oauth2_client_credentials", "basic")

SecretResolver = Callable[[str], str]

# "token_url|client_id" -> (token, expires_at monotonic). Shared across
# every integration type using oauth2_client_credentials, keyed so a
# token fetched for one tap/server is reused by another referencing the
# exact same token endpoint + client_id.
_oauth_token_cache: dict[str, tuple[str, float]] = {}


def make_secret_resolver(prefix: str) -> SecretResolver:
    """Build a ``resolve_secret(env_var_name) -> str`` function that
    only accepts ``<prefix>*`` environment variable names, e.g.
    ``make_secret_resolver("API_")`` for dynamic taps,
    ``make_secret_resolver("MCP_")`` for MCP servers."""
    pattern = re.compile(rf"^{re.escape(prefix)}[A-Z0-9_]+$")

    def resolve_secret(env_var_name: str) -> str:
        if not env_var_name or not pattern.match(env_var_name):
            raise ValueError(
                f"Secret references must be an environment variable named '{prefix}*' (got '{env_var_name}')"
            )
        value = os.environ.get(env_var_name)
        if not value:
            raise ValueError(f"Environment variable '{env_var_name}' is not set")
        return value

    return resolve_secret


async def resolve_oauth2_token(auth_cfg: dict, resolve_secret: SecretResolver, ssl_cert_file: Optional[str] = None) -> str:
    """Client-credentials token fetch + cache, shared by every
    integration type that supports ``oauth2_client_credentials``."""
    token_url = auth_cfg["token_url"]
    client_id = auth_cfg["client_id"]
    client_secret = resolve_secret(auth_cfg["client_secret_env"])
    scope = auth_cfg.get("scope")
    cache_key = f"{token_url}|{client_id}"

    cached = _oauth_token_cache.get(cache_key)
    if cached and cached[1] > time.monotonic() + 30:  # 30s safety buffer before expiry
        return cached[0]

    data = {"grant_type": "client_credentials", "client_id": client_id, "client_secret": client_secret}
    if scope:
        data["scope"] = scope

    verify = build_ssl_verify_arg(ssl_cert_file)
    async with httpx.AsyncClient(timeout=30, verify=verify) as client:
        response = await client.post(token_url, data=data)
        response.raise_for_status()
        payload = response.json()

    token = payload["access_token"]
    expires_in = payload.get("expires_in", 3600)
    _oauth_token_cache[cache_key] = (token, time.monotonic() + expires_in)
    return token


async def resolve_auth_headers(
    auth_cfg: Optional[dict], resolve_secret: SecretResolver, ssl_cert_file: Optional[str] = None,
) -> dict[str, str]:
    """Build the ``Authorization`` header (if any) for one of the three
    supported auth types. ``resolve_secret`` must be scoped to the
    calling integration's env var prefix (see ``make_secret_resolver``)."""
    auth_cfg = auth_cfg or {}
    auth_type = auth_cfg.get("type", "none")
    if auth_type == "none":
        return {}
    if auth_type == "bearer_static":
        token = resolve_secret(auth_cfg["token_env"])
        return {"Authorization": f"Bearer {token}"}
    if auth_type == "oauth2_client_credentials":
        token = await resolve_oauth2_token(auth_cfg, resolve_secret, ssl_cert_file=ssl_cert_file)
        return {"Authorization": f"Bearer {token}"}
    if auth_type == "basic":
        import base64

        username = resolve_secret(auth_cfg["username_env"])
        password = resolve_secret(auth_cfg["password_env"])
        encoded = base64.b64encode(f"{username}:{password}".encode()).decode()
        return {"Authorization": f"Basic {encoded}"}
    raise ValueError(f"Unsupported auth type '{auth_type}' (must be one of {SUPPORTED_AUTH_TYPES})")
