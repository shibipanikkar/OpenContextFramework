"""
Dynamic ContextTap factory — turns a Control-Plane-authored tap
*definition* (data stored in ``ocf/<domain>/config/dynamic_taps.yaml``,
CRUD'd via ``control_plane/service.py``) into a real LangChain tool at
``OCFDefinition``-build time, with no Python code required per tap.

Supported today: ``tap_type`` "api" (generic REST call via
``common/dynamic_api_client.py``), "graphql" (via
``common/graphql_client.py``), and "a2a" (Agent2Agent protocol — a
single ``message/send`` JSON-RPC call to a manually-configured external
agent, via ``common/a2a_client.py``; no Agent Card auto-discovery, as
most target agents don't expose a reliable one — authored by hand just
like "api"/"graphql"). "mcp" is accepted by the schema as a legacy
placeholder type but intentionally rejected by
``validate_dynamic_tap_definition`` — MCP taps are registered as
connections instead (``ocf/<domain>/config/mcp_servers.yaml``, see
``ocf/mcp_manager.py``), not authored here.

A definition dict (one entry of ``dynamic_taps.yaml``'s ``taps:`` list):
    tap_id: str
    tap_type: "api" | "graphql" | "a2a" | "mcp"
    description: str                 # becomes the tool's LLM-facing docstring
    args_schema: [{name, type, required, description}, ...]
    config: dict                     # shape depends on tap_type — see
                                      # common/dynamic_api_client.py /
                                      # common/graphql_client.py /
                                      # common/a2a_client.py docstrings
"""

from __future__ import annotations

import json
import logging
from typing import Any, Optional

from langchain_core.tools import StructuredTool
from pydantic import create_model

from common.a2a_client import call_a2a
from common.config import DYNAMIC_TAP_ALLOWED_API_KEY_SETTINGS, DYNAMIC_TAP_ALLOWED_BASE_URL_SETTINGS
from common.dynamic_api_client import call_api
from common.graphql_client import call_graphql
from ocf.base import ContextTapSpec

logger = logging.getLogger(__name__)

SUPPORTED_DYNAMIC_TAP_TYPES = ("api", "graphql", "a2a")
ALL_DYNAMIC_TAP_TYPES = ("api", "graphql", "a2a", "mcp")  # "mcp" is schema-valid but not executable here (see module docstring)

_PYTHON_TYPES: dict[str, type] = {
    "string": str,
    "integer": int,
    "number": float,
    "boolean": bool,
}


def validate_dynamic_tap_definition(definition: dict, existing_tap_ids: set[str]) -> None:
    """Raise ``ValueError`` with a user-facing message if ``definition``
    isn't a valid, safe dynamic ContextTap. Called by both
    ``control_plane/service.py`` (before persisting) and
    ``ocf.base.build_ocf_definition`` (defense in depth)."""
    tap_id = definition.get("tap_id")
    if not tap_id or not isinstance(tap_id, str) or not tap_id.isidentifier():
        raise ValueError("tap_id must be a non-empty, Python-identifier-safe string (e.g. 'my_new_tap')")
    if tap_id in existing_tap_ids:
        raise ValueError(f"tap_id '{tap_id}' already exists for this domain")

    tap_type = definition.get("tap_type")
    if tap_type not in ALL_DYNAMIC_TAP_TYPES:
        raise ValueError(f"tap_type must be one of {ALL_DYNAMIC_TAP_TYPES} (got '{tap_type}')")
    if tap_type not in SUPPORTED_DYNAMIC_TAP_TYPES:
        raise ValueError(
            f"tap_type '{tap_type}' is not executable yet (MCP server connection "
            f"management isn't implemented) — use 'api' or 'graphql' for now."
        )

    if not definition.get("description"):
        raise ValueError("description is required (it becomes the tool's LLM-facing docstring)")

    arg_names = set()
    for arg in definition.get("args_schema") or []:
        name = arg.get("name")
        if not name or not isinstance(name, str) or not name.isidentifier():
            raise ValueError(f"invalid argument name: {name!r} (must be a Python-identifier-safe string)")
        if arg.get("type") not in _PYTHON_TYPES:
            raise ValueError(f"argument '{name}' has invalid type {arg.get('type')!r} (must be one of {list(_PYTHON_TYPES)})")
        arg_names.add(name)

    config = definition.get("config") or {}
    _validate_setting_reference(config, "api_key_setting", DYNAMIC_TAP_ALLOWED_API_KEY_SETTINGS, required=False)

    if tap_type == "api":
        for required_field in ("base_url_setting", "path_template"):
            if not config.get(required_field):
                raise ValueError(f"'api' config requires '{required_field}'")
        _validate_setting_reference(config, "base_url_setting", DYNAMIC_TAP_ALLOWED_BASE_URL_SETTINGS, required=True)
        for query_param_name, arg_name in (config.get("query_params") or {}).items():
            if arg_name not in arg_names:
                raise ValueError(f"query_params references unknown argument '{arg_name}' for param '{query_param_name}'")
    elif tap_type == "graphql":
        for required_field in ("endpoint_setting", "query"):
            if not config.get(required_field):
                raise ValueError(f"'graphql' config requires '{required_field}'")
        _validate_setting_reference(config, "endpoint_setting", DYNAMIC_TAP_ALLOWED_BASE_URL_SETTINGS, required=True)
        for var_name, arg_name in (config.get("variable_mapping") or {}).items():
            if arg_name not in arg_names:
                raise ValueError(f"variable_mapping references unknown argument '{arg_name}' for variable '{var_name}'")
    elif tap_type == "a2a":
        if not config.get("agent_url_setting"):
            raise ValueError("'a2a' config requires 'agent_url_setting'")
        _validate_setting_reference(config, "agent_url_setting", DYNAMIC_TAP_ALLOWED_BASE_URL_SETTINGS, required=True)
        utterance_arg = config.get("utterance_arg") or "utterance"
        if utterance_arg not in arg_names:
            raise ValueError(
                f"'a2a' config's utterance_arg '{utterance_arg}' must be one of this tap's "
                f"arguments ({sorted(arg_names)}) — add it to Arguments above"
            )


def _validate_setting_reference(config: dict, key: str, allow_list: list[str], required: bool) -> None:
    """Reject a dynamic tap definition up front (at create/update time,
    not just at execution time) if ``config[key]`` — a *name*, never a
    literal URL/secret — isn't in the given allow-list. This is the
    primary SSRF/secret-leak guardrail for Control-Plane-authored taps;
    see common/config.py for why the allow-list exists."""
    value = config.get(key)
    if not value:
        if required:
            raise ValueError(f"config requires '{key}'")
        return
    if value not in allow_list:
        raise ValueError(f"'{key}' must be one of {allow_list} (got '{value}') — see GET /control-plane/dynamic-taps/allowed-settings")


def _build_args_model(args_schema: list[dict]):
    fields: dict[str, Any] = {}
    for arg in args_schema or []:
        py_type = _PYTHON_TYPES[arg["type"]]
        if arg.get("required", True):
            fields[arg["name"]] = (py_type, ...)
        else:
            fields[arg["name"]] = (Optional[py_type], None)
    return create_model("DynamicTapArgs", **fields)


def build_context_tap_spec(definition: dict) -> ContextTapSpec:
    """Materialize one dynamic ContextTap definition into a real
    ``ContextTapSpec`` (a callable LangChain tool + metadata), the same
    shape a hand-written ``@tool`` in ``context_taps.py`` produces."""
    tap_id = definition["tap_id"]
    tap_type = definition["tap_type"]
    description = definition["description"]
    config = definition.get("config") or {}
    args_model = _build_args_model(definition.get("args_schema") or [])

    async def _run(**kwargs) -> str:
        try:
            if tap_type == "api":
                result = await call_api(config, kwargs)
            elif tap_type == "graphql":
                result = await call_graphql(config, kwargs)
            elif tap_type == "a2a":
                result = await call_a2a(config, kwargs)
            else:
                raise ValueError(f"tap_type '{tap_type}' is not executable")
            return json.dumps(result, default=str)
        except Exception as e:
            logger.exception("Dynamic ContextTap '%s' error", tap_id)
            return json.dumps({"error": str(e)})

    tool = StructuredTool.from_function(
        coroutine=_run,
        name=tap_id,
        description=description,
        args_schema=args_model,
    )

    return ContextTapSpec(
        tap_id=tap_id,
        tap_type=tap_type,
        tool=tool,
        base_description=description,
    )
