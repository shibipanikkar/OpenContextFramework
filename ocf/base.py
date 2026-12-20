"""
Core Open Context Format (OCF) data model.

One ``OCFDefinition`` exists per domain (e.g. "Billing", "Warranty",
...). It is assembled from three sources every time it's (re)built:

1. **Code** — each ``ocf/<domain>/__init__.py`` module exposes a fixed
   set of ``ContextTapSpec`` objects (the tap's stable id, its type —
   API / GraphQL / MCP / parametrized SQL / other — and the LangChain
   tool that actually executes it, or ``None`` for a not-yet-available
   stub domain).
2. **Config (YAML, control-plane editable)** — ``ocf/<domain>/config/``
   holds ``ontology.yaml`` (entity/relationship model),
   ``semantic.yaml`` (field-level meaning per ContextTap), and
   ``access_control.yaml`` (allowed roles per ContextTap). Operational
   users edit these through the OCF Control Plane; nothing in the
   Sub Agent or Orchestrator graphs needs to change when they do.
3. **Dynamic taps (YAML, control-plane *authored*)** —
   ``ocf/<domain>/config/dynamic_taps.yaml`` holds whole ContextTap
   *definitions* (not just glossary/roles for an existing one) created
   through the Control Plane with no Python code — see
   ``ocf/dynamic_taps.py`` for how a definition becomes a real tool.
4. **Tap overrides (YAML, control-plane editable)** —
   ``ocf/<domain>/config/tap_overrides.yaml`` lets a code-defined tap's
   LLM-facing ``description`` be edited without touching Python, the
   same "override + reset to default" pattern this project uses for a
   domain's business ontology. A code-defined tap's actual execution
   logic (the Python function itself) is never editable this way.

The merged result is both (a) handed to the OCF's own LangGraph agent
for tool binding + access-control enforcement, and (b) rendered to a
Markdown file (``ocf/generated/<Domain>_OCF.md``) that is injected into
the LLM's system prompt alongside the native LangChain tool schemas.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Optional

import yaml

logger = logging.getLogger(__name__)

TapType = Literal["api", "graphql", "a2a", "mcp", "sql", "other"]
TapSource = Literal["code", "dynamic", "mcp"]
DomainStatus = Literal["active", "coming_soon"]


def load_yaml(path: Path) -> dict:
    if not path.exists():
        return {}
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    return data or {}


def save_yaml(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        yaml.safe_dump(data, f, sort_keys=False, allow_unicode=True)


@dataclass
class OntologyEntity:
    """One entity (class) in a domain's ontology — an entity/relationship
    model an operational user can add to via the Control Plane."""

    name: str
    description: str = ""
    relationships: list[str] = field(default_factory=list)


@dataclass
class ContextTapSpec:
    """The code-defined, non-editable half of a ContextTap: its stable
    id, its type, the actual LangChain tool that executes it (``None``
    for stub/coming-soon domains), and a base description sourced from
    the tool's docstring."""

    tap_id: str
    tap_type: TapType
    tool: Optional[Any]
    base_description: str


@dataclass
class ContextTap:
    """A ContextTapSpec merged with its Control-Plane-editable semantic
    glossary and access-control roles — what the OCF agent and Control
    Plane actually operate on."""

    tap_id: str
    tap_type: TapType
    tool: Optional[Any]
    description: str
    semantic: dict[str, str] = field(default_factory=dict)
    allowed_roles: list[str] = field(default_factory=list)
    # "code" = defined in ocf/<domain>/context_taps.py (not Control-Plane
    # removable); "dynamic" = authored via the Control Plane with no code,
    # stored in ocf/<domain>/config/dynamic_taps.yaml (fully CRUD-able).
    source: TapSource = "code"
    # True if a "code" tap's description is currently overridden via
    # ocf/<domain>/config/tap_overrides.yaml (always False for "dynamic"
    # taps — those are already fully editable, no separate override layer).
    is_overridden: bool = False

    def is_allowed(self, role: Optional[str]) -> bool:
        """Empty ``allowed_roles`` means unrestricted (allow every
        role, including no role supplied). Otherwise the caller's role
        must be explicitly present in the allow-list."""
        if not self.allowed_roles:
            return True
        return role is not None and role in self.allowed_roles

    def semantic_glossary_block(self) -> str:
        if not self.semantic:
            return "(no field-level semantics registered for this ContextTap)"
        return "\n".join(f"  - {field_name}: {meaning}" for field_name, meaning in self.semantic.items())


@dataclass
class TapRelationship:
    """An ADVISORY (not enforced) hint that one ContextTap's output
    commonly feeds into another's input — the 5th OCF section
    ("Tap Relationships"), alongside Ontology/ContextTaps/Semantic/
    Access Control. The LLM still decides at runtime whether/how to use
    this; nothing here changes the ReAct execution loop. Primarily
    useful for MCP-discovered tool pairs (e.g. a "search" tool whose
    result field must be passed *verbatim* into a "fetch" tool) where
    the model might otherwise paraphrase/truncate a value it should
    copy exactly."""

    from_tap_id: str
    to_tap_id: str
    mapping: str  # free-text, e.g. "result.results[].contentUrl -> url (pass through verbatim)"


@dataclass
class OCFDefinition:
    """The fully assembled Open Context Format for one domain."""

    domain_key: str
    display_name: str
    description: str
    status: DomainStatus
    ontology: list[OntologyEntity]
    context_taps: list[ContextTap]
    relationships: list[TapRelationship] = field(default_factory=list)

    def tap_by_id(self, tap_id: str) -> Optional[ContextTap]:
        return next((t for t in self.context_taps if t.tap_id == tap_id), None)

    def tools(self) -> list[Any]:
        """Every ContextTap's LangChain tool, for binding to the LLM.
        Access control is enforced at *execution* time, not at bind
        time, so the LLM can still be told a tap exists (and why it was
        denied) rather than silently never seeing it."""
        return [t.tool for t in self.context_taps if t.tool is not None]

    def tools_by_id(self) -> dict[str, Any]:
        return {t.tap_id: t.tool for t in self.context_taps if t.tool is not None}

    def ontology_context_block(self) -> str:
        if not self.ontology:
            return "(no ontology entities registered for this domain yet)"
        lines = []
        for entity in self.ontology:
            lines.append(f"- {entity.name}: {entity.description}")
            for rel in entity.relationships:
                lines.append(f"    -> {rel}")
        return "\n".join(lines)

    def relationships_block(self) -> str:
        if not self.relationships:
            return "(no tap relationships registered for this domain — each ContextTap can be called independently)"
        lines = []
        for rel in self.relationships:
            lines.append(f"- {rel.from_tap_id} -> {rel.to_tap_id}: {rel.mapping}")
        return "\n".join(lines)


class DomainConfigPaths:
    """Standard config file layout under ``ocf/<domain>/config/``."""

    def __init__(self, config_dir: Path):
        self.config_dir = config_dir
        self.ontology_path = config_dir / "ontology.yaml"
        self.semantic_path = config_dir / "semantic.yaml"
        self.access_control_path = config_dir / "access_control.yaml"
        self.dynamic_taps_path = config_dir / "dynamic_taps.yaml"
        self.tap_overrides_path = config_dir / "tap_overrides.yaml"
        self.tap_relationships_path = config_dir / "tap_relationships.yaml"


def load_tap_relationships(path: Path) -> list[dict]:
    """Load the 5th OCF section — advisory tap-to-tap data-flow hints
    (see ``TapRelationship``). Absent file / empty list = no
    relationships registered yet."""
    return load_yaml(path).get("relationships", []) or []


def save_tap_relationships(path: Path, relationships: list[dict]) -> None:
    save_yaml(path, {"relationships": relationships})


def load_dynamic_taps(path: Path) -> list[dict]:
    """Load Control-Plane-authored dynamic ContextTap definitions (see
    ``ocf/dynamic_taps.py``). Absent file / empty list = no dynamic taps
    for this domain yet."""
    return load_yaml(path).get("taps", []) or []


def save_dynamic_taps(path: Path, taps: list[dict]) -> None:
    save_yaml(path, {"taps": taps})


def load_tap_overrides(path: Path) -> dict[str, dict]:
    """Load code-defined-tap description overrides, keyed by tap_id
    (see ``ContextTap.is_overridden`` / the module docstring)."""
    return load_yaml(path)


def save_tap_overrides(path: Path, overrides: dict[str, dict]) -> None:
    save_yaml(path, overrides)


def build_ocf_definition(module: Any) -> OCFDefinition:
    """Build an ``OCFDefinition`` from a domain module (see
    ``ocf/registry.py::_build_domain_module`` for the expected module
    contract — ``DOMAIN_KEY``/``DISPLAY_NAME``/``CONFIG_DIR``/
    ``get_context_taps``) plus its current on-disk YAML config — code-defined
    ContextTaps (``module.get_context_taps()``) merged with any
    Control-Plane-authored dynamic ones (``config/dynamic_taps.yaml``)."""
    paths = DomainConfigPaths(module.CONFIG_DIR)
    ontology_raw = load_yaml(paths.ontology_path).get("entities", [])
    semantic_raw = load_yaml(paths.semantic_path)
    access_control_raw = load_yaml(paths.access_control_path)
    dynamic_taps_raw = load_dynamic_taps(paths.dynamic_taps_path)
    tap_overrides_raw = load_tap_overrides(paths.tap_overrides_path)
    relationships_raw = load_tap_relationships(paths.tap_relationships_path)

    ontology = [
        OntologyEntity(
            name=e["name"],
            description=e.get("description", ""),
            relationships=e.get("relationships", []) or [],
        )
        for e in ontology_raw
    ]

    def _merge(spec, source: TapSource) -> ContextTap:
        tap_semantic = semantic_raw.get(spec.tap_id, {}) or {}
        tap_access = access_control_raw.get(spec.tap_id, {}) or {}
        override = tap_overrides_raw.get(spec.tap_id) if source == "code" else None
        return ContextTap(
            tap_id=spec.tap_id,
            tap_type=spec.tap_type,
            tool=spec.tool,
            description=(override or {}).get("description") or spec.base_description,
            semantic=tap_semantic,
            allowed_roles=tap_access.get("allowed_roles", []) or [],
            source=source,
            is_overridden=override is not None,
        )

    context_taps: list[ContextTap] = [_merge(spec, "code") for spec in module.get_context_taps()]
    existing_ids = {t.tap_id for t in context_taps}

    if dynamic_taps_raw:
        # Lazy import: ocf.dynamic_taps imports ContextTapSpec from this
        # module, so importing it at module load time would be circular.
        from ocf.dynamic_taps import build_context_tap_spec

        for definition in dynamic_taps_raw:
            tap_id = definition.get("tap_id")
            if tap_id in existing_ids:
                logger.warning(
                    "Dynamic ContextTap '%s' for domain '%s' collides with a "
                    "code-defined tap_id — skipping.", tap_id, module.DOMAIN_KEY,
                )
                continue
            try:
                spec = build_context_tap_spec(definition)
            except Exception:
                logger.exception(
                    "Failed to build dynamic ContextTap '%s' for domain '%s' — skipping.",
                    tap_id, module.DOMAIN_KEY,
                )
                continue
            context_taps.append(_merge(spec, "dynamic"))
            existing_ids.add(tap_id)

    # MCP-discovered taps (cached by ocf.mcp_manager — discovery is
    # async and happens at startup/reconnect, not on every synchronous
    # build_ocf_definition call). Lazy import avoids a circular import
    # (ocf.mcp_manager imports ContextTapSpec from this module).
    from ocf.mcp_manager import get_mcp_tap_specs

    for spec in get_mcp_tap_specs(module.DOMAIN_KEY):
        if spec.tap_id in existing_ids:
            logger.warning(
                "MCP ContextTap '%s' for domain '%s' collides with an "
                "existing tap_id — skipping.", spec.tap_id, module.DOMAIN_KEY,
            )
            continue
        context_taps.append(_merge(spec, "mcp"))
        existing_ids.add(spec.tap_id)

    relationships = [
        TapRelationship(
            from_tap_id=r["from_tap_id"], to_tap_id=r["to_tap_id"], mapping=r.get("mapping", ""),
        )
        for r in relationships_raw
    ]

    return OCFDefinition(
        domain_key=module.DOMAIN_KEY,
        display_name=module.DISPLAY_NAME,
        description=module.DESCRIPTION,
        status=module.STATUS,
        ontology=ontology,
        context_taps=context_taps,
        relationships=relationships,
    )
