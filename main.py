"""
Single consolidated backend app — the one thing deployed to DataRobot.

Exposes:
  /orchestrator/*     the Orchestrating Agent
  /ocf/*              direct OCF access (bypasses Orchestrator/Sub Agent)
  /control-plane/*    OCF Control Plane API (ontology/semantic/access-control)

No UI is served from this app — both the Chat UI and the Control Plane UI
are separate static frontends deployed independently (on KOB), calling
this app's API remotely. See web/chat/ and web/control-plane/.
"""

import importlib
import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from common.config import get_settings
from control_plane import service
from control_plane.router import router as control_plane_router
from ocf import mcp_manager, registry
from ocf.http_router import router as ocf_direct_access_router
from orchestrator.router import router as orchestrator_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s")

settings = get_settings()

app = FastAPI(
    title="Open Context Framework — Backend",
    version="1.0.0",
    description=(
        "Orchestrating Agent (decompose/dispatch/combine across per-domain "
        "Sub Agents), direct OCF access, and the OCF Control Plane API — "
        "one deployable app (see main.py)."
    ),
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_allowed_origins.split(",")],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(orchestrator_router)
app.include_router(ocf_direct_access_router)
app.include_router(control_plane_router)


@app.on_event("startup")
async def _load_ocfs():
    registry.load_all()
    for ocf_def in registry.all_ocfs():
        # A domain may own a business_ontology module (parsing a
        # business-authored TTL + operational overrides) that generates
        # this domain's ontology.yaml — resync then reload so the
        # OCFDefinition (and therefore the LLM-facing prompt) reflects
        # the latest overrides.
        try:
            business_ontology = importlib.import_module(f"ocf.{ocf_def.domain_key}.business_ontology")
        except ImportError:
            continue
        business_ontology.sync_ontology_yaml()
        registry.reload_domain(ocf_def.domain_key)

    # Connect every domain's configured MCP servers (ocf/<domain>/config/
    # mcp_servers.yaml) and discover their tools — this is async and
    # happens once here (not on every synchronous build_ocf_definition
    # call), then the registry is rebuilt so the discovered MCP taps are
    # merged into each domain's OCFDefinition (see ocf/mcp_manager.py).
    config_dirs = {d.domain_key: registry.get_module(d.domain_key).CONFIG_DIR for d in registry.all_ocfs()}
    await mcp_manager.connect_all(config_dirs)
    registry.load_all(force=True)

    for ocf_def in registry.all_ocfs():
        service.regenerate_markdown(ocf_def.domain_key)


@app.on_event("shutdown")
async def _close_mcp_connections():
    await mcp_manager.close_all()


@app.get("/health", include_in_schema=False)
async def health():
    return {"status": "healthy"}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=settings.backend_port, reload=False)
