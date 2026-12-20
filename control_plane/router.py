"""
FastAPI router for the OCF Control Plane API.

Mounted into the single consolidated backend app (see ``main.py``) —
this router is JSON-API-only; the Control Plane's UI is a separate
static app (``web/control-plane/``) deployed independently (on KOB)
and calling this API remotely.

Lets an operational user:
  - see every registered OCF domain and their ContextTaps (id, type, description)
  - add/edit the domain's Ontology (entity/relationship model)
  - add/edit each ContextTap's Semantic glossary (field-level meaning)
  - add/edit each ContextTap's Access Control (allowed roles)
  - add/edit/delete/test whole ContextTaps ("api"/"graphql" dynamic taps,
    no code required — see ocf/dynamic_taps.py)
  - view/regenerate the generated <Domain>_OCF.md that the LLM reads
"""

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import PlainTextResponse

from common.auth import require_api_key
from common.config import DYNAMIC_TAP_ALLOWED_API_KEY_SETTINGS, DYNAMIC_TAP_ALLOWED_BASE_URL_SETTINGS
from control_plane import service
from control_plane.schemas import (
    AccessControlUpdateRequest,
    ActiveModelOut,
    ActiveModelSetRequest,
    AllowedDynamicTapSettingsOut,
    BusinessOntologyClassUpdateRequest,
    BusinessOntologyOut,
    ContextTapOut,
    DomainCreateRequest,
    DomainOut,
    DomainUpdateRequest,
    DynamicTapCreateRequest,
    DynamicTapOut,
    DynamicTapTestRequest,
    DynamicTapTestResponse,
    OCFDetailOut,
    OCFSummaryOut,
    LlmConnectivityTestRequest,
    LlmConnectivityTestResponse,
    LlmTestModelOut,
    McpServerCreateRequest,
    McpServerOut,
    OntologyEntityIn,
    OntologyUpdateRequest,
    SemanticUpdateRequest,
    TapOverrideUpdateRequest,
    TapRelationshipIn,
    TapRelationshipsUpdateRequest,
)
from ocf import registry

router = APIRouter(prefix="/control-plane", tags=["control-plane"], dependencies=[Depends(require_api_key)])


# ── Domains (Control-Plane-authored, no Python package required) ──
# A domain is just data (ocf/domains.yaml) + its config/ folder; see
# ocf/registry.py for how it becomes a full OCFDefinition.

def _domain_out(d) -> DomainOut:
    return DomainOut(
        domain_key=d.domain_key, display_name=d.display_name, description=d.description,
        status=d.status, has_package=registry.has_domain_package(d.domain_key),
    )


@router.get("/domains", response_model=list[DomainOut])
async def list_domains():
    return [_domain_out(d) for d in registry.all_ocfs()]


@router.post("/domains", response_model=DomainOut)
async def post_domain(body: DomainCreateRequest):
    try:
        service.create_domain(body.domain_key, body.display_name, body.description, body.status)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return _domain_out(registry.get(body.domain_key))


@router.put("/domains/{domain_key}", response_model=DomainOut)
async def put_domain(domain_key: str, body: DomainUpdateRequest):
    try:
        service.update_domain(domain_key, body.display_name, body.description, body.status)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return _domain_out(registry.get(domain_key))


@router.delete("/domains/{domain_key}")
async def delete_domain(domain_key: str):
    try:
        service.delete_domain(domain_key)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"status": "ok"}


@router.get("/ocfs", response_model=list[OCFSummaryOut])
async def list_ocfs():
    return [
        OCFSummaryOut(
            domain_key=d.domain_key, display_name=d.display_name, description=d.description,
            status=d.status, context_tap_count=len(d.context_taps),
            has_business_ontology=service.has_business_ontology(d.domain_key),
        )
        for d in registry.all_ocfs()
    ]


@router.get("/ocfs/{domain_key}", response_model=OCFDetailOut)
async def get_ocf(domain_key: str):
    try:
        d = registry.get(domain_key)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Unknown OCF domain '{domain_key}'")
    return OCFDetailOut(
        domain_key=d.domain_key, display_name=d.display_name, description=d.description, status=d.status,
        ontology=[OntologyEntityIn(name=e.name, description=e.description, relationships=e.relationships) for e in d.ontology],
        context_taps=[
            ContextTapOut(
                tap_id=t.tap_id, tap_type=t.tap_type, description=t.description,
                semantic=t.semantic, allowed_roles=t.allowed_roles, has_tool=t.tool is not None,
                source=t.source, is_overridden=t.is_overridden,
            )
            for t in d.context_taps
        ],
        relationships=[
            TapRelationshipIn(from_tap_id=r.from_tap_id, to_tap_id=r.to_tap_id, mapping=r.mapping)
            for r in d.relationships
        ],
        has_business_ontology=service.has_business_ontology(d.domain_key),
    )


@router.put("/ocfs/{domain_key}/relationships")
async def put_tap_relationships(domain_key: str, body: TapRelationshipsUpdateRequest):
    """Replace the domain's "Tap Relationships" section (advisory hints
    for how one ContextTap's result commonly feeds another's
    argument — see ocf.base.TapRelationship)."""
    try:
        service.update_tap_relationships(domain_key, [r.model_dump() for r in body.relationships])
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"status": "ok"}


@router.put("/ocfs/{domain_key}/ontology")
async def put_ontology(domain_key: str, body: OntologyUpdateRequest):
    try:
        service.update_ontology(domain_key, [e.model_dump() for e in body.entities])
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return {"status": "ok"}


@router.put("/ocfs/{domain_key}/taps/{tap_id}/semantic")
async def put_semantic(domain_key: str, tap_id: str, body: SemanticUpdateRequest):
    try:
        service.update_semantic(domain_key, tap_id, body.fields)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return {"status": "ok"}


@router.put("/ocfs/{domain_key}/taps/{tap_id}/access-control")
async def put_access_control(domain_key: str, tap_id: str, body: AccessControlUpdateRequest):
    try:
        service.update_access_control(domain_key, tap_id, body.allowed_roles)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return {"status": "ok"}


@router.put("/ocfs/{domain_key}/taps/{tap_id}/override")
async def put_tap_override(domain_key: str, tap_id: str, body: TapOverrideUpdateRequest):
    """Override a code-defined tap's LLM-facing description (not its
    execution logic) — same pattern as the business ontology's class
    override below. Dynamic taps reject this; edit them directly via
    PUT .../dynamic-taps/{tap_id} instead."""
    try:
        service.update_tap_override(domain_key, tap_id, body.description)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"status": "ok"}


@router.delete("/ocfs/{domain_key}/taps/{tap_id}/override")
async def delete_tap_override(domain_key: str, tap_id: str):
    """Revert a code-defined tap's description back to its
    Python-sourced default (removes the override, if any)."""
    try:
        service.clear_tap_override(domain_key, tap_id)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return {"status": "ok"}


@router.get("/ocfs/{domain_key}/mcp-servers", response_model=list[McpServerOut])
async def get_mcp_servers(domain_key: str):
    try:
        ocf_def = registry.get(domain_key)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Unknown OCF domain '{domain_key}'")
    servers = service.list_mcp_servers(domain_key)
    out = []
    for name, cfg in servers.items():
        tool_count = sum(
            1 for t in ocf_def.context_taps if t.source == "mcp" and t.tap_id.startswith(f"mcp_{name}_")
        )
        # If a server is configured but has 0 tools, it likely failed to connect
        # (e.g., SSL error, unreachable URL). We'll indicate this in the UI.
        out.append(McpServerOut(
            server_name=name, transport=cfg.get("transport", "streamable_http"),
            url=cfg.get("url"), verify_ssl=cfg.get("verify_ssl", True),
            command=cfg.get("command"), args=cfg.get("args", []),
            auth=cfg.get("auth") or {"type": "none"}, tool_count=tool_count,
        ))
    return out


@router.put("/ocfs/{domain_key}/mcp-servers/{server_name}")
async def put_mcp_server(domain_key: str, server_name: str, body: McpServerCreateRequest):
    try:
        service.create_or_update_mcp_server(domain_key, server_name, body.model_dump())
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    try:
        await service.reconnect_mcp_servers(domain_key)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Could not connect MCP server '{server_name}': {e}")
    return {"status": "ok"}


@router.delete("/ocfs/{domain_key}/mcp-servers/{server_name}")
async def delete_mcp_server_endpoint(domain_key: str, server_name: str):
    try:
        service.delete_mcp_server(domain_key, server_name)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    await service.reconnect_mcp_servers(domain_key)
    return {"status": "ok"}


@router.post("/ocfs/{domain_key}/regenerate")
async def post_regenerate(domain_key: str):
    try:
        path = service.regenerate_markdown(domain_key)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return {"status": "ok", "path": path}


@router.get("/ocfs/{domain_key}/markdown", response_class=PlainTextResponse)
async def get_markdown(domain_key: str):
    try:
        return service.get_markdown(domain_key)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))


# ── Dynamic ContextTaps (Control-Plane-authored, no code) ──
# "api"/"graphql" taps are fully CRUD-able here; "mcp" is accepted by
# the schema but rejected at validation time until MCP server
# connection management is implemented (see README).

@router.get("/dynamic-taps/allowed-settings", response_model=AllowedDynamicTapSettingsOut)
async def get_allowed_dynamic_tap_settings():
    """The allow-listed setting *names* a dynamic tap's base_url_setting
    / endpoint_setting / api_key_setting may reference — never a literal
    URL/secret typed into the UI (see common/config.py)."""
    return AllowedDynamicTapSettingsOut(
        base_url_settings=DYNAMIC_TAP_ALLOWED_BASE_URL_SETTINGS,
        api_key_settings=DYNAMIC_TAP_ALLOWED_API_KEY_SETTINGS,
    )


@router.get("/ocfs/{domain_key}/dynamic-taps", response_model=list[DynamicTapOut])
async def get_dynamic_taps(domain_key: str):
    try:
        registry.get(domain_key)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Unknown OCF domain '{domain_key}'")
    return service.list_dynamic_taps(domain_key)


@router.post("/ocfs/{domain_key}/dynamic-taps", response_model=DynamicTapOut)
async def post_dynamic_tap(domain_key: str, body: DynamicTapCreateRequest):
    definition = body.model_dump()
    try:
        service.create_dynamic_tap(domain_key, definition)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return body


@router.put("/ocfs/{domain_key}/dynamic-taps/{tap_id}", response_model=DynamicTapOut)
async def put_dynamic_tap(domain_key: str, tap_id: str, body: DynamicTapCreateRequest):
    definition = body.model_dump()
    try:
        service.update_dynamic_tap(domain_key, tap_id, definition)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return body


@router.delete("/ocfs/{domain_key}/dynamic-taps/{tap_id}")
async def delete_dynamic_tap(domain_key: str, tap_id: str):
    try:
        service.delete_dynamic_tap(domain_key, tap_id)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return {"status": "ok"}


@router.post("/ocfs/{domain_key}/dynamic-taps/test", response_model=DynamicTapTestResponse)
async def post_test_dynamic_tap(domain_key: str, body: DynamicTapTestRequest):
    """Execute a draft definition once (not persisted) so the UI can
    validate it before saving — ``domain_key`` is accepted for routing
    symmetry/future per-domain allow-lists but the test itself doesn't
    require the tap to belong to any particular domain yet."""
    try:
        result = await service.test_dynamic_tap(body.definition.model_dump(), body.sample_args)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Test execution error: {e}")
    return DynamicTapTestResponse(result=result)


# ── Business ontology (e.g. a domain's OWL/Turtle ontology) ──

@router.get("/ocfs/{domain_key}/business-ontology", response_model=BusinessOntologyOut)
async def get_business_ontology(domain_key: str):
    try:
        return BusinessOntologyOut(**service.get_business_ontology(domain_key))
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/ocfs/{domain_key}/business-ontology/ttl", response_class=PlainTextResponse)
async def get_business_ontology_ttl(domain_key: str):
    try:
        return service.get_business_ontology_ttl(domain_key)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.put("/ocfs/{domain_key}/business-ontology/classes/{class_name}")
async def put_business_ontology_class(domain_key: str, class_name: str, body: BusinessOntologyClassUpdateRequest):
    try:
        service.update_business_ontology_class(domain_key, class_name, body.description, body.relationships)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return {"status": "ok"}


@router.delete("/ocfs/{domain_key}/business-ontology/classes/{class_name}")
async def delete_business_ontology_class_override(domain_key: str, class_name: str):
    """Revert a class back to its TTL-derived description/relationships
    (removes the operational override, if any)."""
    try:
        service.clear_business_ontology_class_override(domain_key, class_name)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return {"status": "ok"}


# ── LLM Connectivity (common/llm_connectivity.py) — standalone model
# sanity check, bypasses OCF/ContextTap/Orchestrator entirely. ──

@router.get("/llm-connectivity/models", response_model=list[LlmTestModelOut])
async def get_llm_test_models():
    from common.llm_connectivity import TEST_MODELS

    return [LlmTestModelOut(**m) for m in TEST_MODELS]


@router.post("/llm-connectivity/test", response_model=LlmConnectivityTestResponse)
async def post_llm_connectivity_test(body: LlmConnectivityTestRequest):
    from common.llm_connectivity import test_model_connectivity

    result = await test_model_connectivity(body.model, body.question)
    return LlmConnectivityTestResponse(
        ok=result.ok, model=result.model, latency_ms=result.latency_ms,
        response_text=result.response_text, error=result.error,
    )


@router.get("/llm-connectivity/active-model", response_model=ActiveModelOut)
async def get_active_model_endpoint():
    from common.active_model import get_active_model

    return ActiveModelOut(model_key=get_active_model())


@router.put("/llm-connectivity/active-model", response_model=ActiveModelOut)
async def put_active_model_endpoint(body: ActiveModelSetRequest):
    """Promote a model verified via the connectivity tester to be what
    every real Orchestrator/Sub Agent/OCF LLM call uses — no .env edit
    or restart needed; common.llm_auth.build_chat_model() re-reads this
    on every call."""
    from common.active_model import set_active_model
    from common.model_registry import is_known_model

    if not is_known_model(body.model_key):
        raise HTTPException(status_code=400, detail=f"Unknown model '{body.model_key}'")
    set_active_model(body.model_key)
    return ActiveModelOut(model_key=body.model_key)


@router.delete("/llm-connectivity/active-model", response_model=ActiveModelOut)
async def delete_active_model_endpoint():
    """Clear the active-model override — reverts to LLM_MODEL from .env."""
    from common.active_model import set_active_model

    set_active_model(None)
    return ActiveModelOut(model_key=None)


@router.get("/health")
async def health():
    return {"status": "healthy"}
