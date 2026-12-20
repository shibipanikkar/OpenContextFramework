"""
Shared configuration for the Orchestrating Agent, its domain Sub
Agents, the Open Context Format (OCF) layer, and the OCF
Control Plane.
"""

from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings
from functools import lru_cache

# Resolve to the repo-root .env regardless of the process's current
# working directory.
_ENV_FILE = Path(__file__).resolve().parent.parent / ".env"

# pydantic-settings' `env_file` (below) only populates *declared* Settings
# fields from .env — it does NOT inject arbitrary extra keys into the
# process's real os.environ. But common/external_auth.py's secret
# resolution for dynamic ContextTaps/MCP servers (API_*/MCP_*-prefixed
# env vars, intentionally NOT pre-declared Settings fields, since any
# domain can introduce new ones at runtime) reads via plain
# os.environ.get(). Without this explicit load, any such secret appears
# "not set" even though it's correctly present in .env. Passing an
# explicit path avoids relying on find_dotenv()'s search (which
# common/llm_auth.py deliberately neuters for an unrelated reason).
load_dotenv(dotenv_path=_ENV_FILE, override=False)

REPO_ROOT = Path(__file__).resolve().parent.parent
OCF_ROOT = REPO_ROOT / "ocf"
OCF_GENERATED_DIR = OCF_ROOT / "generated"

# ── Dynamic ContextTap (Control-Plane-authored) settings allow-list ──
# A dynamic "api"/"graphql" ContextTap definition (see ocf/dynamic_taps.py,
# ocf/<domain>/config/dynamic_taps.yaml) references a *name* from these
# lists for its base URL / API key — never a literal URL or secret typed
# into the Control Plane UI — so an ops-authored tap can't point the LLM
# at an arbitrary host (SSRF) or leak a raw secret through editable YAML.
# Add new upstream base-URL/key settings here as they're introduced.
DYNAMIC_TAP_ALLOWED_BASE_URL_SETTINGS = [
    "open_meteo_base_url",
    "artic_base_url",  # kept for reference, but blocked by Cloudflare bot-protection — see open_library_base_url instead
    "open_library_base_url",
    "countries_graphql_base_url",
    "hello_a2a_agent_url",
    "frankfurter_api_base_url",
    "dev_board_agent_url",
]
DYNAMIC_TAP_ALLOWED_API_KEY_SETTINGS: list[str] = []


class Settings(BaseSettings):
    # ── Public, no-auth example APIs (public_info_service domain) ──
    open_meteo_base_url: str = "https://api.open-meteo.com"
    artic_base_url: str = "https://api.artic.edu"  # blocked by Cloudflare bot-protection (403) — do not use for new taps
    open_library_base_url: str = "https://openlibrary.org"
    countries_graphql_base_url: str = "https://countries.trevorblades.com"
    hello_a2a_agent_url: str = "https://hello.a2aregistry.org"
    frankfurter_api_base_url: str = "https://api.frankfurter.dev/v1"  # api.frankfurter.app now 301-redirects here
    dev_board_agent_url: str = "https://a2aboard.com/a2a"  # posts publicly to a2aboard.com's live message board — see tap description

    # ── LLM — pluggable across gateway and direct-vendor families (see
    # common/llm_auth.py and common/llm_providers.py). None of these
    # have vendor-specific defaults; fill in your own deployment's
    # values in .env. ──

    # "gateway" (default): route through an enterprise API gateway,
    # using client_id/client_secret below. "openai" / "anthropic":
    # call that vendor's standard API directly (see common/llm_providers.py).
    llm_provider: str = "gateway"

    # -- Gateway auth (OAuth2 client_credentials, RFC 6749, or HTTP
    # Basic auth for the *_basic_auth family — see common/llm_auth.py) --
    client_id: Optional[str] = None
    client_secret: Optional[str] = None
    # "generic" (default): standards-only OAuth2 client_credentials HTTP
    # POST to llm_auth_token_url, no vendor SDK required. "aia_auth": an
    # optional legacy backend for Dell GenAI gateway deployments.
    # "module.path:function_name": a custom pluggable backend for any
    # other vendor/gateway auth shape.
    llm_auth_backend: str = "generic"
    llm_auth_token_url: Optional[str] = None
    llm_base_url: str = ""
    llm_model: str = "gpt-oss-120b"
    llm_temperature: float = 0.0
    llm_max_tokens: int = 4096
    use_sso: bool = False
    enable_token_refresh_at_server_side: bool = False
    llm_static_bearer_token: Optional[str] = None
    ssl_cert_file: Optional[str] = None
    llm_gcp_project: str = ""
    # "CLAUDE_REGION" takes priority over "LLM_GCP_LOCATION" when both
    # are set — Claude-on-Vertex deployments often require a specific
    # region (e.g. "us-east5") rather than "global", and a gateway admin
    # handing out a region typically calls it "CLAUDE_REGION".
    llm_gcp_location: str = Field(default="global", validation_alias=AliasChoices("CLAUDE_REGION", "LLM_GCP_LOCATION"))

    # -- Gateway, HTTP Basic auth family (common/llm_auth.py's
    # build_gateway_basic_auth_chat_model) — a DIFFERENT auth shape than
    # the OAuth2 client_credentials flow above: HTTP Basic auth plus two
    # extra headers carrying the client id/secret as plain values. The
    # header names are configurable since some gateways expect
    # vendor-prefixed names (e.g. "x-dell-client-id"). LLM_API_KEY is
    # only a fallback api_key value if client_id/secret aren't set. ──
    llm_client_id: Optional[str] = None
    llm_client_secret: Optional[str] = None
    llm_api_key: Optional[str] = None
    llm_openai_dev_base_url: str = ""
    llm_gateway_client_id_header: str = "x-client-id"
    llm_gateway_client_secret_header: str = "x-client-secret"
    # Some corporate gateways have certificate issues even with
    # OS-cert-store verification (see common/ssl_utils.py) — set this to
    # skip TLS verification for this specific route if needed. Defaults
    # to secure (verify enabled).
    llm_gateway_basic_auth_skip_ssl_verify: bool = False

    # -- Direct vendor APIs (no gateway) — common/llm_providers.py ──
    openai_api_key: Optional[str] = None
    openai_base_url: Optional[str] = None  # set for an OpenAI-API-compatible endpoint other than api.openai.com
    anthropic_api_key: Optional[str] = None

    # Deterministic stub model (see common/llm_stub.py) for testing the
    # full Orchestrator -> Sub Agent -> OCF pipeline without working LLM
    # credentials. Set back to false (or unset) once real credentials
    # are available — no other change needed.
    llm_stub_mode: bool = False

    # ── Server (single consolidated app: /orchestrator/*, /ocf/*,
    # /control-plane/* — see main.py) ──
    backend_port: int = 9001
    # Comma-separated list of allowed CORS origins (the KOB-hosted static
    # UIs' origin(s) in production). Defaults to "*" for local/dev.
    cors_allowed_origins: str = "*"

    # ── Backend API key placeholder ──
    # A stand-in for real gateway/IdP auth (e.g. your organization's
    # internal gateway, OAuth Authorization Code + PKCE for the
    # browser-based UIs) —
    # swap this out once that flow is confirmed. If set, every request to
    # /orchestrator/*, /ocf/*, and /control-plane/* must send it via the
    # X-Backend-Api-Key header. `role` remains a separate, caller-supplied
    # field enforced per-tap by each OCF's own access control — this key
    # only authenticates *that a request is allowed to reach the backend
    # at all*, not which role it may act as. Leave unset for local/dev.
    backend_api_key: Optional[str] = None

    # ── ReAct / retry limits ──
    max_react_iterations: int = 6
    api_timeout_seconds: int = 60

    # ── Langfuse Observability ──
    langfuse_public_key: Optional[str] = None
    langfuse_secret_key: Optional[str] = None
    langfuse_host: str = Field(
        default="https://cloud.langfuse.com",
        validation_alias=AliasChoices("LANGFUSE_BASE_URL", "LANGFUSE_HOST"),
    )
    langfuse_enabled: bool = True

    class Config:
        env_file = _ENV_FILE
        env_file_encoding = "utf-8"
        extra = "ignore"


@lru_cache()
def get_settings() -> Settings:
    return Settings()
