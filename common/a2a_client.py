"""
Generic A2A (Agent2Agent protocol) executor for Control-Plane-authored
"a2a"-type dynamic ContextTaps (see ``ocf/dynamic_taps.py``).

Unlike MCP servers (``ocf/mcp_manager.py``), there's no Agent Card
auto-discovery here — many real-world A2A agents don't expose a
reliable one, so an "a2a" tap is authored manually, exactly like an
"api"/"graphql" dynamic tap: the ops user writes its own
tap_id/description/args_schema, and ``config`` just points at the
target agent's endpoint + auth. The whole interaction is a single
JSON-RPC 2.0 ``message/send`` call carrying one free-text "utterance"
argument (whatever the OCF agent's own LLM decides to put there, the
same way it already fills in any other tap's arguments) — this
matches the actual protocol shape: an A2A agent exposes one generic
entry point, not many named operations like an MCP server's tools.

Most target agents are assumed synchronous (direct ``Message``
response, or a ``Task`` that's already terminal by the time this
returns) — see module-level ``DEFAULT_POLL_ATTEMPTS`` for the bounded
safety-net polling if an agent instead returns a still-processing
``Task``; this is NOT full long-running-task/streaming support.

Same allow-listed-settings + ``API_*``-prefixed-secret security model
as ``common/dynamic_api_client.py`` (see ``common/external_auth.py``).
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any

import httpx

from common.config import DYNAMIC_TAP_ALLOWED_BASE_URL_SETTINGS, get_settings
from common.external_auth import make_secret_resolver, resolve_auth_headers
from common.ssl_utils import build_ssl_verify_arg

logger = logging.getLogger(__name__)

_resolve_a2a_secret = make_secret_resolver("API_")

DEFAULT_POLL_ATTEMPTS = 4
DEFAULT_POLL_INTERVAL_SECONDS = 5

_TERMINAL_SUCCESS_STATES = {"completed", "TASK_STATE_COMPLETED"}
_TERMINAL_FAILURE_STATES = {
    "failed", "canceled", "rejected",
    "TASK_STATE_FAILED", "TASK_STATE_CANCELED", "TASK_STATE_REJECTED",
}


def _resolve_agent_url(agent_url_setting: str) -> str:
    if agent_url_setting not in DYNAMIC_TAP_ALLOWED_BASE_URL_SETTINGS:
        raise ValueError(
            f"agent_url_setting '{agent_url_setting}' is not in the dynamic-tap allow-list "
            f"({DYNAMIC_TAP_ALLOWED_BASE_URL_SETTINGS})"
        )
    return getattr(get_settings(), agent_url_setting)


def _extract_parts(parts: list[dict]) -> dict[str, Any]:
    """Flatten an A2A ``Part[]`` array (text / data / file parts) into
    a plain JSON-serializable dict, the same convention every other
    ContextTap's result already follows."""
    texts = []
    data_parts = []
    for part in parts or []:
        if part.get("text") is not None:
            texts.append(part["text"])
        elif part.get("data") is not None:
            data_parts.append(part["data"])
    result: dict[str, Any] = {}
    if texts:
        result["text"] = "\n".join(texts)
    if data_parts:
        result["data"] = data_parts if len(data_parts) > 1 else data_parts[0]
    return result


def _extract_result(rpc_result: dict) -> dict[str, Any]:
    """``rpc_result`` is the JSON-RPC response's ``result`` field —
    either a direct ``Message`` (has ``parts``) or a ``Task`` (has
    ``status``/``artifacts``). Returns ``{"_pending": True, ...}`` if
    the task is still processing, for the caller to poll."""
    if "parts" in rpc_result:
        return _extract_parts(rpc_result["parts"])

    status = rpc_result.get("status") or {}
    state = status.get("state")

    if state in _TERMINAL_SUCCESS_STATES:
        artifacts = rpc_result.get("artifacts") or []
        all_texts, all_data = [], []
        for artifact in artifacts:
            extracted = _extract_parts(artifact.get("parts") or [])
            if "text" in extracted:
                all_texts.append(extracted["text"])
            if "data" in extracted:
                all_data.append(extracted["data"])
        if not all_texts and not all_data and status.get("message"):
            return _extract_parts(status["message"].get("parts") or [])
        combined: dict[str, Any] = {}
        if all_texts:
            combined["text"] = "\n".join(all_texts)
        if all_data:
            combined["data"] = all_data if len(all_data) > 1 else all_data[0]
        return combined or {"status": state}

    if state in _TERMINAL_FAILURE_STATES:
        return {"error": f"Remote agent task ended in state '{state}'", "task": rpc_result}

    # Still processing (submitted/working/input-required/...).
    return {"_pending": True, "task_id": rpc_result.get("id"), "status": status}


async def call_a2a(config: dict, args: dict[str, Any]) -> Any:
    """Execute one "a2a"-type dynamic ContextTap call — forwards the
    LLM-authored utterance to an external agent via a single
    ``message/send`` JSON-RPC 2.0 call, with a short bounded poll
    (``tasks/get``) if the agent returns a still-processing ``Task``.

    ``config`` (from the tap's definition) shape:
        agent_url_setting: str      (required — allow-listed name, the agent's A2A endpoint URL)
        utterance_arg: str          (default "utterance" — which argument's value to forward as the message text)
        auth: {type, token_env, token_url, client_id, client_secret_env, scope}  (optional — defaults to "none")
        timeout_seconds: int        (optional — per-request HTTP timeout, defaults to api_timeout_seconds)
        poll_attempts: int          (default 4 — extra polls if the agent returns a non-terminal Task)
        poll_interval_seconds: int  (default 5)
    """
    settings = get_settings()
    agent_url = _resolve_agent_url(config["agent_url_setting"])
    utterance_arg = config.get("utterance_arg") or "utterance"
    if utterance_arg not in args or args[utterance_arg] is None:
        raise ValueError(f"'a2a' tap call is missing its utterance argument '{utterance_arg}'")
    utterance = str(args[utterance_arg])

    headers = await resolve_auth_headers(config.get("auth"), _resolve_a2a_secret, ssl_cert_file=settings.ssl_cert_file)
    headers["Content-Type"] = "application/json"
    timeout = config.get("timeout_seconds") or settings.api_timeout_seconds
    verify = build_ssl_verify_arg(settings.ssl_cert_file)

    def _rpc_body(method: str, params: dict) -> dict:
        return {"jsonrpc": "2.0", "id": str(uuid.uuid4()), "method": method, "params": params}

    send_body = _rpc_body("message/send", {
        "message": {"role": "user", "messageId": str(uuid.uuid4()), "parts": [{"text": utterance}]},
    })

    async with httpx.AsyncClient(timeout=timeout, verify=verify) as client:
        response = await client.post(agent_url, json=send_body, headers=headers)
        response.raise_for_status()
        payload = response.json()
        if payload.get("error"):
            return {"error": f"A2A agent returned a JSON-RPC error: {payload['error']}"}

        rpc_result = payload.get("result") or {}
        extracted = _extract_result(rpc_result)
        task_id = rpc_result.get("id")

        poll_attempts = config.get("poll_attempts", DEFAULT_POLL_ATTEMPTS)
        poll_interval = config.get("poll_interval_seconds", DEFAULT_POLL_INTERVAL_SECONDS)
        attempt = 0
        while extracted.get("_pending") and task_id and attempt < poll_attempts:
            await asyncio.sleep(poll_interval)
            poll_response = await client.post(agent_url, json=_rpc_body("tasks/get", {"id": task_id}), headers=headers)
            poll_response.raise_for_status()
            poll_payload = poll_response.json()
            if poll_payload.get("error"):
                return {"error": f"A2A agent returned a JSON-RPC error while polling: {poll_payload['error']}"}
            extracted = _extract_result(poll_payload.get("result") or {})
            attempt += 1

        if extracted.get("_pending"):
            return {"error": "Remote A2A agent did not complete the task within the polling window."}
        return extracted
