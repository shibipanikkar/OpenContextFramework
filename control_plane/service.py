"""
Business logic for the OCF Control Plane: read/write the per-domain
YAML config (ontology, semantic glossary, access control), rebuild the
in-memory ``OCFDefinition``, and regenerate the domain's Markdown OCF
file — the same on-disk artifact the LLM's system prompt is built from.
"""

from __future__ import annotations

import importlib
import re
from types import ModuleType
from typing import Any, Optional

from common.config import OCF_ROOT
from ocf import registry
from ocf.base import (
    DomainConfigPaths,
    load_dynamic_taps,
    load_tap_overrides,
    load_yaml,
    save_dynamic_taps,
    save_tap_overrides,
    save_yaml,
)
from ocf.md_generator import read_markdown, write_markdown

_DOMAIN_KEY_RE = re.compile(r"^[a-z][a-z0-9_]*$")


def _paths(domain_key: str) -> DomainConfigPaths:
    module = registry.get_module(domain_key)
    return DomainConfigPaths(module.CONFIG_DIR)


def _regenerate(domain_key: str) -> str:
    ocf_def = registry.reload_domain(domain_key)
    return write_markdown(ocf_def)


def _business_ontology_module(domain_key: str) -> Optional[ModuleType]:
    """Not every domain has a business-authored ontology — resolved
    dynamically (tries importing ``ocf/<domain>/business_ontology.py``),
    so this generalizes automatically if a domain adds one."""
    try:
        return importlib.import_module(f"ocf.{domain_key}.business_ontology")
    except ImportError:
        return None


def has_business_ontology(domain_key: str) -> bool:
    return _business_ontology_module(domain_key) is not None


# ── Domains (Control-Plane-authored, no Python package required) ──
# See ocf/registry.py / ocf/domains.yaml for the backing data model.

def create_domain(domain_key: str, display_name: str, description: str, status: str) -> None:
    if not _DOMAIN_KEY_RE.match(domain_key):
        raise ValueError("domain_key must be lowercase snake_case (e.g. 'warranty_claims')")

    manifests = registry.load_domain_manifests()
    if any(m["domain_key"] == domain_key for m in manifests):
        raise ValueError(f"Domain '{domain_key}' already exists")

    manifests.append({
        "domain_key": domain_key, "display_name": display_name,
        "description": description, "status": status,
    })
    registry.save_domain_manifests(manifests)

    # Seed an empty config/ folder so the domain is immediately usable
    # from the Control Plane's Ontology/Context Taps tabs.
    config_dir = OCF_ROOT / domain_key / "config"
    config_dir.mkdir(parents=True, exist_ok=True)
    for filename, default in [
        ("ontology.yaml", {"entities": []}),
        ("semantic.yaml", {}),
        ("access_control.yaml", {}),
        ("dynamic_taps.yaml", {"taps": []}),
        ("tap_overrides.yaml", {}),
    ]:
        path = config_dir / filename
        if not path.exists():
            save_yaml(path, default)

    registry.load_all(force=True)


def update_domain(
    domain_key: str, display_name: Optional[str], description: Optional[str], status: Optional[str],
) -> None:
    manifests = registry.load_domain_manifests()
    idx = next((i for i, m in enumerate(manifests) if m["domain_key"] == domain_key), None)
    if idx is None:
        raise KeyError(f"Unknown domain '{domain_key}'")

    if display_name is not None:
        manifests[idx]["display_name"] = display_name
    if description is not None:
        manifests[idx]["description"] = description
    if status is not None:
        manifests[idx]["status"] = status
    registry.save_domain_manifests(manifests)
    registry.load_all(force=True)


def delete_domain(domain_key: str) -> None:
    if registry.has_domain_package(domain_key):
        raise ValueError(
            f"'{domain_key}' is backed by a Python package (ocf/{domain_key}/) "
            f"and can't be deleted from the Control Plane."
        )
    manifests = registry.load_domain_manifests()
    new_manifests = [m for m in manifests if m["domain_key"] != domain_key]
    if len(new_manifests) == len(manifests):
        raise KeyError(f"Unknown domain '{domain_key}'")
    registry.save_domain_manifests(new_manifests)
    registry.load_all(force=True)


def get_ontology(domain_key: str) -> list[dict]:
    paths = _paths(domain_key)
    return load_yaml(paths.ontology_path).get("entities", [])


def update_ontology(domain_key: str, entities: list[dict[str, Any]]) -> None:
    paths = _paths(domain_key)
    save_yaml(paths.ontology_path, {"entities": entities})
    _regenerate(domain_key)


def update_semantic(domain_key: str, tap_id: str, fields: dict[str, str]) -> None:
    ocf_def = registry.get(domain_key)
    if ocf_def.tap_by_id(tap_id) is None:
        raise KeyError(f"Unknown ContextTap '{tap_id}' in domain '{domain_key}'")
    paths = _paths(domain_key)
    semantic = load_yaml(paths.semantic_path)
    semantic[tap_id] = fields
    save_yaml(paths.semantic_path, semantic)
    _regenerate(domain_key)


def update_access_control(domain_key: str, tap_id: str, allowed_roles: list[str]) -> None:
    ocf_def = registry.get(domain_key)
    if ocf_def.tap_by_id(tap_id) is None:
        raise KeyError(f"Unknown ContextTap '{tap_id}' in domain '{domain_key}'")
    paths = _paths(domain_key)
    access_control = load_yaml(paths.access_control_path)
    access_control[tap_id] = {"allowed_roles": allowed_roles}
    save_yaml(paths.access_control_path, access_control)
    _regenerate(domain_key)


def update_tap_relationships(domain_key: str, relationships: list[dict[str, Any]]) -> None:
    """Replace the domain's "Tap Relationships" section (5th OCF
    section — advisory, not enforced; see ocf.base.TapRelationship)."""
    from ocf.base import load_tap_relationships, save_tap_relationships

    ocf_def = registry.get(domain_key)
    known_ids = {t.tap_id for t in ocf_def.context_taps}
    for rel in relationships:
        if rel.get("from_tap_id") not in known_ids:
            raise ValueError(f"Unknown from_tap_id '{rel.get('from_tap_id')}' in domain '{domain_key}'")
        if rel.get("to_tap_id") not in known_ids:
            raise ValueError(f"Unknown to_tap_id '{rel.get('to_tap_id')}' in domain '{domain_key}'")
    paths = _paths(domain_key)
    save_tap_relationships(paths.tap_relationships_path, relationships)
    _regenerate(domain_key)


# ── MCP servers (ocf/mcp_manager.py) — registration + reconnect; tools
# themselves are discovered, never manually authored. ──

def _mcp_servers_path(domain_key: str) -> Any:
    return _paths(domain_key).config_dir / "mcp_servers.yaml"


def list_mcp_servers(domain_key: str) -> dict[str, dict]:
    return load_yaml(_mcp_servers_path(domain_key)).get("servers", {}) or {}


def create_or_update_mcp_server(domain_key: str, server_name: str, server_cfg: dict) -> None:
    registry.get(domain_key)  # raises KeyError if unknown
    path = _mcp_servers_path(domain_key)
    servers = load_yaml(path).get("servers", {}) or {}
    servers[server_name] = server_cfg
    save_yaml(path, {"servers": servers})


def delete_mcp_server(domain_key: str, server_name: str) -> None:
    path = _mcp_servers_path(domain_key)
    servers = load_yaml(path).get("servers", {}) or {}
    if server_name not in servers:
        raise KeyError(f"Unknown MCP server '{server_name}' for domain '{domain_key}'")
    del servers[server_name]
    save_yaml(path, {"servers": servers})


async def reconnect_mcp_servers(domain_key: str) -> None:
    """Re-run MCP tool discovery for one domain (after a server is
    added/edited/removed) and rebuild its OCFDefinition + markdown."""
    from ocf import mcp_manager

    await mcp_manager.connect_domain(domain_key, _paths(domain_key).config_dir)
    # Force reload the domain to pick up the newly-discovered MCP tools
    registry.load_all(force=True)
    _regenerate(domain_key)


def regenerate_markdown(domain_key: str) -> str:
    return _regenerate(domain_key)


def get_markdown(domain_key: str) -> str:
    ocf_def = registry.get(domain_key)
    return read_markdown(ocf_def)


# ── Business ontology (e.g. Deliver's OWL/Turtle ontology) ──

def get_business_ontology(domain_key: str) -> dict:
    module = _business_ontology_module(domain_key)
    if module is None:
        raise KeyError(f"Domain '{domain_key}' has no business ontology")

    ontology = module.parse_business_ontology()
    overrides = module.load_overrides()

    classes = [
        {
            "name": cls.name,
            "label": cls.label,
            "definition": cls.definition,
            "editorial_note": cls.editorial_note,
            "description": module.class_display_description(ontology, overrides, cls.name),
            "relationships": module.class_display_relationships(ontology, overrides, cls.name),
            "attributes": [
                {"name": a.name, "label": a.label, "definition": a.definition, "range_type": a.range_type}
                for a in ontology.attributes_for(cls.name)
            ],
            "is_overridden": cls.name in overrides,
        }
        for cls in ontology.classes
    ]
    relationships = [
        {
            "name": rel.name, "label": rel.label, "definition": rel.definition,
            "domain_classes": rel.domain_classes, "range_classes": rel.range_classes,
            "inverse_of": rel.inverse_of,
        }
        for rel in ontology.relationships
    ]
    return {
        "title": ontology.title, "description": ontology.description, "version": ontology.version,
        "classes": classes, "relationships": relationships,
    }


def get_business_ontology_ttl(domain_key: str) -> str:
    module = _business_ontology_module(domain_key)
    if module is None:
        raise KeyError(f"Domain '{domain_key}' has no business ontology")
    return module.get_raw_ttl_text()


def update_business_ontology_class(
    domain_key: str, class_name: str, description: Optional[str], relationships: Optional[list[str]],
) -> None:
    module = _business_ontology_module(domain_key)
    if module is None:
        raise KeyError(f"Domain '{domain_key}' has no business ontology")

    ontology = module.parse_business_ontology()
    if ontology.class_by_name(class_name) is None:
        raise KeyError(f"Unknown class '{class_name}' in domain '{domain_key}' business ontology")

    module.save_override(class_name, description=description, relationships=relationships)
    module.sync_ontology_yaml()  # regenerate the LLM-facing ontology.yaml
    _regenerate(domain_key)      # reload OCFDefinition + regenerate the Markdown OCF


def clear_business_ontology_class_override(domain_key: str, class_name: str) -> None:
    module = _business_ontology_module(domain_key)
    if module is None:
        raise KeyError(f"Domain '{domain_key}' has no business ontology")

    ontology = module.parse_business_ontology()
    if ontology.class_by_name(class_name) is None:
        raise KeyError(f"Unknown class '{class_name}' in domain '{domain_key}' business ontology")

    module.clear_override(class_name)
    module.sync_ontology_yaml()
    _regenerate(domain_key)


# ── Code-defined tap overrides (description only — the execution logic
# of a "code" tap is always Python, never editable via the Control
# Plane; same override + reset-to-default pattern as the business
# ontology above) ──

def update_tap_override(domain_key: str, tap_id: str, description: Optional[str]) -> None:
    ocf_def = registry.get(domain_key)
    tap = ocf_def.tap_by_id(tap_id)
    if tap is None:
        raise KeyError(f"Unknown ContextTap '{tap_id}' in domain '{domain_key}'")
    if tap.source != "code":
        raise ValueError(f"'{tap_id}' is a dynamic tap — edit it directly via PUT .../dynamic-taps/{tap_id} instead")

    path = _paths(domain_key).tap_overrides_path
    overrides = load_tap_overrides(path)
    overrides[tap_id] = {k: v for k, v in {"description": description}.items() if v}
    save_tap_overrides(path, overrides)
    _regenerate(domain_key)


def clear_tap_override(domain_key: str, tap_id: str) -> None:
    ocf_def = registry.get(domain_key)
    tap = ocf_def.tap_by_id(tap_id)
    if tap is None:
        raise KeyError(f"Unknown ContextTap '{tap_id}' in domain '{domain_key}'")

    path = _paths(domain_key).tap_overrides_path
    overrides = load_tap_overrides(path)
    overrides.pop(tap_id, None)
    save_tap_overrides(path, overrides)
    _regenerate(domain_key)


# ── Dynamic ContextTaps (Control-Plane-authored, no code) ──
# See ocf/dynamic_taps.py for the definition schema + validation and
# ocf.base.build_ocf_definition for how these merge with code-defined
# taps into one OCFDefinition.

def list_dynamic_taps(domain_key: str) -> list[dict]:
    return load_dynamic_taps(_paths(domain_key).dynamic_taps_path)


def create_dynamic_tap(domain_key: str, definition: dict[str, Any]) -> None:
    from ocf.dynamic_taps import validate_dynamic_tap_definition

    ocf_def = registry.get(domain_key)  # raises KeyError if domain_key is unknown
    existing_ids = {t.tap_id for t in ocf_def.context_taps}
    validate_dynamic_tap_definition(definition, existing_ids)  # raises ValueError

    path = _paths(domain_key).dynamic_taps_path
    taps = load_dynamic_taps(path)
    taps.append(definition)
    save_dynamic_taps(path, taps)
    _regenerate(domain_key)


def update_dynamic_tap(domain_key: str, tap_id: str, definition: dict[str, Any]) -> None:
    from ocf.dynamic_taps import validate_dynamic_tap_definition

    path = _paths(domain_key).dynamic_taps_path
    taps = load_dynamic_taps(path)
    idx = next((i for i, t in enumerate(taps) if t.get("tap_id") == tap_id), None)
    if idx is None:
        raise KeyError(f"Unknown dynamic ContextTap '{tap_id}' in domain '{domain_key}'")

    ocf_def = registry.get(domain_key)
    existing_ids = {t.tap_id for t in ocf_def.context_taps if t.tap_id != tap_id}
    validate_dynamic_tap_definition(definition, existing_ids)  # raises ValueError

    taps[idx] = definition
    save_dynamic_taps(path, taps)
    _regenerate(domain_key)


def delete_dynamic_tap(domain_key: str, tap_id: str) -> None:
    path = _paths(domain_key).dynamic_taps_path
    taps = load_dynamic_taps(path)
    new_taps = [t for t in taps if t.get("tap_id") != tap_id]
    if len(new_taps) == len(taps):
        raise KeyError(f"Unknown dynamic ContextTap '{tap_id}' in domain '{domain_key}'")
    save_dynamic_taps(path, new_taps)
    _regenerate(domain_key)


async def test_dynamic_tap(definition: dict[str, Any], sample_args: dict[str, Any]) -> Any:
    """Execute a draft dynamic ContextTap definition once, without
    persisting it, so the Control Plane UI can validate a definition
    (path templates, GraphQL queries, etc.) before saving it."""
    import json

    from ocf.dynamic_taps import build_context_tap_spec, validate_dynamic_tap_definition

    validate_dynamic_tap_definition(definition, existing_tap_ids=set())
    spec = build_context_tap_spec(definition)
    raw = await spec.tool.ainvoke(sample_args)
    return json.loads(raw) if isinstance(raw, str) else raw
