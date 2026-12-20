"""
Generic REST executor for Control-Plane-authored "api"-type dynamic
ContextTaps (see ``ocf/dynamic_taps.py``). Unlike a hand-written,
domain-specific HTTP client, this takes the HTTP shape
(method, path template, param mapping, headers) as *data* — a tap
definition stored in ``ocf/<domain>/config/dynamic_taps.yaml`` — so no
Python code is required per tap.

Security: ``base_url_setting`` / ``api_key_setting`` must be a *name*
from ``common.config``'s allow-lists, never a literal URL/secret typed
into the Control Plane — see ``common/config.py`` for why. A tap's
``auth.token_env``/``auth.client_secret_env`` must likewise be the
*name* of an ``API_*``-prefixed environment variable (see
``common/external_auth.py``) — never a literal secret, and never an
arbitrary existing ``Settings`` attribute name (which would let a tap
reference an unrelated secret configured for something else, e.g.
``backend_api_key``).
"""

import logging
from typing import Any

import httpx

from common.config import (
    DYNAMIC_TAP_ALLOWED_API_KEY_SETTINGS,
    DYNAMIC_TAP_ALLOWED_BASE_URL_SETTINGS,
    get_settings,
)
from common.external_auth import make_secret_resolver, resolve_auth_headers
from common.ssl_utils import build_ssl_verify_arg

logger = logging.getLogger(__name__)

# Dynamic "api"/"graphql"/"a2a" ContextTaps all share this env var
# prefix for auth secrets — distinct from MCP servers' "MCP_" prefix
# (see common/external_auth.py).
_resolve_api_secret = make_secret_resolver("API_")


def _substitute_body_template(template: Any, args: dict[str, Any]) -> Any:
    """Recursively substitute ``"{arg_name}"`` placeholder strings inside
    a literal JSON structure (dict/list, any nesting depth) with the real
    argument value — preserving that argument's actual type (so a
    boolean/number argument doesn't get stringified). Non-placeholder
    strings (including ones that merely *contain* a placeholder among
    other text) and non-string literals are left untouched as constants.
    This is what lets ``body_template`` express deeply nested request
    bodies (e.g. an envelope wrapping a payload wrapping the real
    fields) that the flat ``query_params``-as-body mechanism below
    cannot — see ``call_api``'s docstring."""
    if isinstance(template, str) and template.startswith("{") and template.endswith("}"):
        arg_name = template[1:-1]
        if arg_name in args:
            return args[arg_name]
        return template
    if isinstance(template, dict):
        return {k: _substitute_body_template(v, args) for k, v in template.items()}
    if isinstance(template, list):
        return [_substitute_body_template(v, args) for v in template]
    return template


def _resolve_base_url(base_url_setting: str) -> str:
    if base_url_setting not in DYNAMIC_TAP_ALLOWED_BASE_URL_SETTINGS:
        raise ValueError(
            f"base_url_setting '{base_url_setting}' is not in the dynamic-tap allow-list "
            f"({DYNAMIC_TAP_ALLOWED_BASE_URL_SETTINGS})"
        )
    return getattr(get_settings(), base_url_setting)


async def _resolve_headers(config: dict) -> dict[str, str]:
    headers = dict(config.get("headers") or {})
    settings = get_settings()
    headers.update(await resolve_auth_headers(config.get("auth"), _resolve_api_secret, ssl_cert_file=settings.ssl_cert_file))

    # api_key_setting is a separate, older mechanism — still supported
    # as a fallback/additional header, validated against its own
    # allow-list (not a secret-env-var reference).
    api_key_setting = config.get("api_key_setting")
    if api_key_setting:
        if api_key_setting not in DYNAMIC_TAP_ALLOWED_API_KEY_SETTINGS:
            raise ValueError(
                f"api_key_setting '{api_key_setting}' is not in the dynamic-tap allow-list "
                f"({DYNAMIC_TAP_ALLOWED_API_KEY_SETTINGS})"
            )
        api_key_value = getattr(settings, api_key_setting)
        if api_key_value:
            headers[config.get("api_key_header", "X-API-Key")] = api_key_value
    return headers


async def call_api(config: dict, args: dict[str, Any]) -> Any:
    """Execute one "api"-type dynamic ContextTap call.

    ``config`` (from the tap's definition) shape:
        method: "GET" | "POST" | ...           (default "GET")
        base_url_setting: str                  (required — allow-listed name)
        path_template: str                     (required — "{arg_name}" placeholders)
        query_params: {query_param_name: arg_name}            (dynamic — value comes from an argument)
        fixed_query_params: {query_param_name: literal_value} (constant — always sent as-is)
        headers: {header_name: literal_value}
        api_key_header: str                    (default "X-API-Key")
        api_key_setting: str                   (optional — allow-listed name)
        body_template: dict | list              (optional — for non-GET methods only. A
            literal JSON structure, any nesting depth, with "{arg_name}" placeholder
            strings substituted with the real argument value at call time (preserving
            its type). Additive, not a replacement: if omitted, the body falls back to
            the flat query_params-as-body behavior below (unchanged). Use this for any
            request body that isn't a flat single-level object — e.g. an envelope like
            {"messageHeader": {...}, "messagePayload": {"payload": {"field": "{arg}"}}}.
    """
    settings = get_settings()
    base_url = _resolve_base_url(config["base_url_setting"])
    path = config["path_template"].format(**args)

    # Fixed (literal) params first so a dynamic mapping can still
    # override one by the same name if ever needed.
    query_params: dict[str, Any] = dict(config.get("fixed_query_params") or {})
    for param_name, arg_name in (config.get("query_params") or {}).items():
        if arg_name in args and args[arg_name] is not None:
            query_params[param_name] = args[arg_name]

    headers = await _resolve_headers(config)
    method = (config.get("method") or "GET").upper()
    url = f"{base_url}{path}"

    body_template = config.get("body_template")
    if method != "GET" and body_template is not None:
        body: Any = _substitute_body_template(body_template, args)
    else:
        body = query_params if method != "GET" else None

    verify = build_ssl_verify_arg(settings.ssl_cert_file)
    async with httpx.AsyncClient(timeout=settings.api_timeout_seconds, verify=verify) as client:
        response = await client.request(
            method, url,
            params=query_params if method == "GET" else None,
            json=body,
            headers=headers,
        )
        response.raise_for_status()
        return response.json()
