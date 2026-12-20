"""
Generic GraphQL executor for Control-Plane-authored "graphql"-type
dynamic ContextTaps (see ``ocf/dynamic_taps.py``). Same allow-listed-
settings security model as ``common/dynamic_api_client.py``, including
``API_*``-prefixed env var secret references (see
``common/external_auth.py``).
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

_resolve_api_secret = make_secret_resolver("API_")


def _resolve_endpoint(endpoint_setting: str) -> str:
    if endpoint_setting not in DYNAMIC_TAP_ALLOWED_BASE_URL_SETTINGS:
        raise ValueError(
            f"endpoint_setting '{endpoint_setting}' is not in the dynamic-tap allow-list "
            f"({DYNAMIC_TAP_ALLOWED_BASE_URL_SETTINGS})"
        )
    return getattr(get_settings(), endpoint_setting)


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


async def call_graphql(config: dict, args: dict[str, Any]) -> Any:
    """Execute one "graphql"-type dynamic ContextTap call.

    ``config`` (from the tap's definition) shape:
        endpoint_setting: str                  (required — allow-listed name)
        query: str                             (required — the query/mutation text)
        variable_mapping: {graphql_variable_name: arg_name}            (dynamic — value comes from an argument)
        fixed_variables: {graphql_variable_name: literal_value}        (constant — always sent as-is)
        headers: {header_name: literal_value}
        api_key_header: str                    (default "X-API-Key")
        api_key_setting: str                   (optional — allow-listed name)
    """
    settings = get_settings()
    endpoint = _resolve_endpoint(config["endpoint_setting"])

    variables: dict[str, Any] = dict(config.get("fixed_variables") or {})
    for var_name, arg_name in (config.get("variable_mapping") or {}).items():
        if arg_name in args:
            variables[var_name] = args[arg_name]

    headers = await _resolve_headers(config)

    verify = build_ssl_verify_arg(settings.ssl_cert_file)
    async with httpx.AsyncClient(timeout=settings.api_timeout_seconds, verify=verify) as client:
        response = await client.post(
            endpoint, json={"query": config["query"], "variables": variables}, headers=headers,
        )
        response.raise_for_status()
        payload = response.json()
        if payload.get("errors"):
            raise RuntimeError(f"GraphQL errors: {payload['errors']}")
        return payload.get("data")
