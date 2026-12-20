"""Pydantic request/response models for the OCF Control Plane API."""

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


# ── MCP servers (ocf/mcp_manager.py) — tools are discovered, not
# authored, so this is server registration, not tap definition. ──

class McpServerAuthIn(BaseModel):
    type: Literal["none", "bearer_static", "oauth2_client_credentials"] = "none"
    token_env: Optional[str] = Field(default=None, description="bearer_static: an MCP_*-prefixed env var name.")
    token_url: Optional[str] = Field(default=None, description="oauth2_client_credentials: the token endpoint.")
    client_id: Optional[str] = Field(default=None, description="oauth2_client_credentials: not treated as secret.")
    client_secret_env: Optional[str] = Field(default=None, description="oauth2_client_credentials: an MCP_*-prefixed env var name.")
    scope: Optional[str] = None


class McpServerCreateRequest(BaseModel):
    transport: Literal["streamable_http", "stdio"] = "streamable_http"
    url: Optional[str] = Field(default=None, description="Required for transport=streamable_http.")
    verify_ssl: bool = Field(default=True, description="Disable SSL verification for self-signed certs (dev/testing only).")
    command: Optional[str] = Field(default=None, description="Required for transport=stdio.")
    args: list[str] = Field(default_factory=list)
    auth: McpServerAuthIn = Field(default_factory=McpServerAuthIn)


class McpServerOut(McpServerCreateRequest):
    server_name: str
    tool_count: int = 0


# ── Domains (Control-Plane-authored, no Python package required) ──
# See ocf/registry.py / ocf/domains.yaml for the backing data model.

class DomainCreateRequest(BaseModel):
    domain_key: str = Field(..., description="Lowercase snake_case, e.g. 'warranty_claims'.")
    display_name: str
    description: str = ""
    status: Literal["active", "coming_soon"] = "active"


class DomainUpdateRequest(BaseModel):
    display_name: Optional[str] = None
    description: Optional[str] = None
    status: Optional[Literal["active", "coming_soon"]] = None


class DomainOut(BaseModel):
    domain_key: str
    display_name: str
    description: str
    status: str
    has_package: bool = Field(
        description="True if backed by a real ocf/<domain_key>/ Python package "
        "(code-defined taps and/or a business ontology) — such domains can't be "
        "deleted from the Control Plane, only edited.",
    )


class OntologyEntityIn(BaseModel):
    name: str
    description: str = ""
    relationships: list[str] = Field(default_factory=list)


class OntologyUpdateRequest(BaseModel):
    entities: list[OntologyEntityIn]


class SemanticUpdateRequest(BaseModel):
    """Full field-name -> meaning glossary for one ContextTap."""

    fields: dict[str, str]


class AccessControlUpdateRequest(BaseModel):
    allowed_roles: list[str] = Field(
        default_factory=list,
        description="Roles allowed to execute this ContextTap. Empty = unrestricted.",
    )


class ContextTapOut(BaseModel):
    tap_id: str
    tap_type: str
    description: str
    semantic: dict[str, str]
    allowed_roles: list[str]
    has_tool: bool
    source: str = "code"  # "code" (semantic/access-control + description override editable) | "dynamic" (full CRUD)
    is_overridden: bool = False  # "code" taps only — true if description has a Control-Plane override


class TapOverrideUpdateRequest(BaseModel):
    """Override a code-defined tap's LLM-facing description without
    touching Python — its execution logic never changes this way."""

    description: Optional[str] = None


class OCFSummaryOut(BaseModel):
    domain_key: str
    display_name: str
    description: str
    status: str
    context_tap_count: int
    has_business_ontology: bool = False


class TapRelationshipIn(BaseModel):
    from_tap_id: str
    to_tap_id: str
    mapping: str = Field(description="Free-text: how from_tap_id's result maps into to_tap_id's argument(s).")


class TapRelationshipsUpdateRequest(BaseModel):
    relationships: list[TapRelationshipIn]


class OCFDetailOut(BaseModel):
    domain_key: str
    display_name: str
    description: str
    status: str
    ontology: list[OntologyEntityIn]
    context_taps: list[ContextTapOut]
    relationships: list[TapRelationshipIn] = Field(default_factory=list)
    has_business_ontology: bool = False


# ── Business ontology (e.g. a domain's OWL/Turtle ontology) ──

class BusinessOntologyAttributeOut(BaseModel):
    name: str
    label: str
    definition: str
    range_type: str


class BusinessOntologyRelationshipOut(BaseModel):
    name: str
    label: str
    definition: str
    domain_classes: list[str]
    range_classes: list[str]
    inverse_of: Optional[str] = None


class BusinessOntologyClassOut(BaseModel):
    name: str
    label: str
    definition: str
    editorial_note: str
    description: str
    relationships: list[str]
    attributes: list[BusinessOntologyAttributeOut]
    is_overridden: bool


class BusinessOntologyOut(BaseModel):
    title: str
    description: str
    version: str
    classes: list[BusinessOntologyClassOut]
    relationships: list[BusinessOntologyRelationshipOut]


class BusinessOntologyClassUpdateRequest(BaseModel):
    description: Optional[str] = None
    relationships: Optional[list[str]] = None


# ── Dynamic ContextTaps (Control-Plane-authored, no code) ──
# See ocf/dynamic_taps.py for the full definition schema + validation.

class DynamicTapArgIn(BaseModel):
    name: str
    type: Literal["string", "integer", "number", "boolean"]
    required: bool = True
    description: str = ""


class DynamicTapCreateRequest(BaseModel):
    tap_id: str
    tap_type: Literal["api", "graphql", "a2a", "mcp"]
    description: str
    args_schema: list[DynamicTapArgIn] = Field(default_factory=list)
    config: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "Type-specific connection details. 'api': method, base_url_setting, "
            "path_template, query_params, headers, api_key_setting, auth. 'graphql': "
            "endpoint_setting, query, variable_mapping, headers, api_key_setting, auth. "
            "'a2a' (Agent2Agent protocol — no Agent Card discovery, manually configured): "
            "agent_url_setting, utterance_arg (which args_schema field to forward as the "
            "message text, default 'utterance'), auth. "
            "base_url_setting/endpoint_setting/agent_url_setting/api_key_setting must be a "
            "name from the server's allow-list (GET /control-plane/dynamic-taps/allowed-settings), "
            "never a literal URL or secret. 'auth' (optional): {type: 'none'|'bearer_static'|'oauth2_client_credentials', "
            "token_env (bearer_static), token_url/client_id/client_secret_env/scope (oauth2_client_credentials)}. "
            "Secrets are referenced by env var name (API_*-prefixed for taps, MCP_*-prefixed for MCP servers)."
        ),
    )


class DynamicTapOut(DynamicTapCreateRequest):
    pass


class DynamicTapTestRequest(BaseModel):
    definition: DynamicTapCreateRequest
    sample_args: dict[str, Any] = Field(default_factory=dict)


class DynamicTapTestResponse(BaseModel):
    result: Any


class AllowedDynamicTapSettingsOut(BaseModel):
    base_url_settings: list[str]
    api_key_settings: list[str]


# ── LLM Connectivity (common/llm_connectivity.py) — a standalone,
# domain-agnostic sanity check: send one question straight to a
# selected model, bypassing OCF/ContextTap/Orchestrator entirely, to
# verify gateway credentials/routing are working. ──

class LlmTestModelOut(BaseModel):
    key: str
    label: str
    family: str


class LlmConnectivityTestRequest(BaseModel):
    model: str
    question: str = Field(default="Say hello in one short sentence, and name which model you are.", max_length=2000)


class LlmConnectivityTestResponse(BaseModel):
    ok: bool
    model: str
    latency_ms: float
    response_text: str = ""
    error: str = ""


class ActiveModelOut(BaseModel):
    model_key: Optional[str] = Field(
        default=None,
        description="The ops-promoted model every real Orchestrator/Sub Agent/OCF LLM call uses, "
                    "or null if no override is set (falls back to LLM_MODEL from .env).",
    )


class ActiveModelSetRequest(BaseModel):
    model_key: str
