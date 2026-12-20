"""
MCP ContextTap manager — connects to each domain's configured MCP
servers (``ocf/<domain>/config/mcp_servers.yaml``), discovers their
tools, and caches them as ``ContextTapSpec``s for
``ocf.base.build_ocf_definition`` to merge in.

Unlike API/GraphQL dynamic taps (a single stateless HTTP call per
invocation, built fresh on every ``OCFDefinition`` rebuild), MCP tools
are *discovered* from a server, not authored per-tap — so discovery
happens once per domain (at FastAPI startup, via ``connect_all``, or
on-demand via ``connect_domain`` after a Control Plane edit to that
domain's ``mcp_servers.yaml``), and the result is cached here rather
than rebuilt on every synchronous ``build_ocf_definition`` call.

``mcp_servers.yaml`` schema (one entry under ``servers:``):
    <server_name>:
      transport: "streamable_http" | "stdio"
      # streamable_http:
      url: str
      verify_ssl: bool  # optional, default true. Set false for self-signed certs (dev/testing only)
      auth:
        type: "none" | "bearer_static" | "oauth2_client_credentials"
        # bearer_static:
        token_env: str          # an MCP_*-prefixed env var name (see common/external_auth.py)
        # oauth2_client_credentials:
        token_url: str
        client_id: str          # not treated as secret
        client_secret_env: str  # an MCP_*-prefixed env var name
        scope: str               # optional
      # stdio:
      command: str
      args: [str, ...]
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import httpx
from langchain_mcp_adapters.client import MultiServerMCPClient
from mcp.shared._httpx_utils import McpHttpClientFactory

from common.external_auth import SUPPORTED_AUTH_TYPES, make_secret_resolver, resolve_auth_headers
from ocf.base import ContextTapSpec, load_yaml

logger = logging.getLogger(__name__)

SUPPORTED_TRANSPORTS = ("streamable_http", "stdio")

_domain_specs: dict[str, list[ContextTapSpec]] = {}
_domain_clients: dict[str, MultiServerMCPClient] = {}
_resolve_mcp_secret = make_secret_resolver("MCP_")


def load_mcp_servers(config_path: Path) -> dict[str, dict]:
    return load_yaml(config_path).get("servers", {}) or {}


def _create_httpx_client_factory(verify_ssl: bool = True) -> McpHttpClientFactory:
    """Create a custom httpx client factory with optional SSL verification bypass."""
    def factory(
        headers: dict[str, str] | None = None,
        timeout: httpx.Timeout | None = None,
        auth: httpx.Auth | None = None,
    ) -> httpx.AsyncClient:
        kwargs: dict[str, Any] = {
            "follow_redirects": True,
            "verify": verify_ssl,
        }
        if timeout is None:
            kwargs["timeout"] = httpx.Timeout(30.0)
        else:
            kwargs["timeout"] = timeout
        if headers is not None:
            kwargs["headers"] = headers
        if auth is not None:
            kwargs["auth"] = auth
        return httpx.AsyncClient(**kwargs)
    return factory


async def _build_connection(server_name: str, server_cfg: dict) -> dict:
    transport = server_cfg.get("transport")
    if transport not in SUPPORTED_TRANSPORTS:
        raise ValueError(
            f"Unsupported MCP transport '{transport}' for server '{server_name}' "
            f"(must be one of {SUPPORTED_TRANSPORTS})"
        )

    if transport == "stdio":
        return {"transport": "stdio", "command": server_cfg["command"], "args": server_cfg.get("args", [])}

    headers = await resolve_auth_headers(server_cfg.get("auth"), _resolve_mcp_secret)
    verify_ssl = server_cfg.get("verify_ssl", True)
    connection = {"transport": "streamable_http", "url": server_cfg["url"], "headers": headers or None}
    if not verify_ssl:
        connection["httpx_client_factory"] = _create_httpx_client_factory(verify_ssl=False)
    return connection


async def connect_domain(domain_key: str, config_dir: Path) -> list[ContextTapSpec]:
    """(Re)connect to every MCP server configured for one domain and
    discover its tools, wrapping each as a ``ContextTapSpec``
    (``tap_id`` = ``mcp_<server_name>_<tool_name>``). Called once at
    startup for every domain (see ``main.py``) and again whenever a
    domain's ``mcp_servers.yaml`` is edited via the Control Plane."""
    servers_cfg = load_mcp_servers(config_dir / "mcp_servers.yaml")
    if not servers_cfg:
        _domain_specs[domain_key] = []
        _domain_clients.pop(domain_key, None)
        return []

    connections: dict[str, dict] = {}
    for server_name, server_cfg in servers_cfg.items():
        try:
            connections[server_name] = await _build_connection(server_name, server_cfg)
        except Exception:
            logger.exception(
                "Failed to build MCP connection for server '%s' (domain '%s') — skipping.",
                server_name, domain_key,
            )

    specs: list[ContextTapSpec] = []
    if connections:
        client = MultiServerMCPClient(connections)
        for server_name in connections:
            try:
                tools = await client.get_tools(server_name=server_name)
            except Exception:
                logger.exception(
                    "Failed to discover tools from MCP server '%s' (domain '%s') — skipping.",
                    server_name, domain_key,
                )
                continue
            for tool in tools:
                original_tool_name = tool.name
                tap_id = f"mcp_{server_name}_{original_tool_name}"
                # The underlying LangChain tool's own .name is what gets
                # advertised to the LLM via bind_tools() and is therefore
                # what appears in the model's tool_calls — it MUST match
                # tap_id (not the MCP server's original tool name), since
                # ocf.agent_common._execute_taps_node looks up the called
                # tool via OCFDefinition.tap_by_id(call["name"]). The
                # actual outbound MCP call is unaffected by this rename:
                # langchain_mcp_adapters captures the real tool name in a
                # closure at tool-construction time, not via self.name.
                tool.name = tap_id
                base_description = tool.description or f"MCP tool '{original_tool_name}' from server '{server_name}'."
                specs.append(ContextTapSpec(tap_id=tap_id, tap_type="mcp", tool=tool, base_description=base_description))
        _domain_clients[domain_key] = client

    _domain_specs[domain_key] = specs
    logger.info("Connected MCP servers for domain '%s': %d tool(s) discovered.", domain_key, len(specs))
    return specs


def get_mcp_tap_specs(domain_key: str) -> list[ContextTapSpec]:
    """Cached MCP-discovered ``ContextTapSpec``s for one domain — read
    by ``ocf.base.build_ocf_definition``. Empty until ``connect_domain``/
    ``connect_all`` has run at least once for this domain."""
    return _domain_specs.get(domain_key, [])


async def connect_all(domain_config_dirs: dict[str, Path]) -> None:
    """``{domain_key: config_dir}`` for every registered domain —
    called once at FastAPI startup (see ``main.py``)."""
    for domain_key, config_dir in domain_config_dirs.items():
        try:
            await connect_domain(domain_key, config_dir)
        except Exception:
            logger.exception("Failed to connect MCP servers for domain '%s'.", domain_key)


async def close_all() -> None:
    """Best-effort cleanup at FastAPI shutdown."""
    for domain_key, client in list(_domain_clients.items()):
        close = getattr(client, "aclose", None) or getattr(client, "close", None)
        if close is not None:
            try:
                result = close()
                if hasattr(result, "__await__"):
                    await result
            except Exception:
                logger.exception("Error closing MCP client for domain '%s'.", domain_key)
    _domain_clients.clear()
