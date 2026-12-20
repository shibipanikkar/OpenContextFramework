"""
Renders an ``OCFDefinition`` to the Markdown file that is (a) the
human-readable artifact operational users see in the Control Plane and
(b) part of what's injected into the OCF agent's system prompt
alongside the native LangChain tool-call schemas.
"""

from __future__ import annotations

from datetime import datetime, timezone

from common.config import OCF_GENERATED_DIR
from ocf.base import OCFDefinition


def render_markdown(ocf_def: OCFDefinition) -> str:
    lines: list[str] = []
    lines.append(f"# {ocf_def.display_name} OCF")
    lines.append("")
    lines.append(f"**Domain key:** `{ocf_def.domain_key}`  ")
    lines.append(f"**Status:** {ocf_def.status.upper()}  ")
    lines.append(f"**Generated:** {datetime.now(timezone.utc).isoformat()}Z")
    lines.append("")
    lines.append("## Description")
    lines.append(ocf_def.description)
    lines.append("")

    lines.append("## Ontology")
    if not ocf_def.ontology:
        lines.append("_No ontology entities registered yet._")
    else:
        for entity in ocf_def.ontology:
            lines.append(f"### {entity.name}")
            lines.append(entity.description)
            if entity.relationships:
                lines.append("")
                lines.append("Relationships:")
                for rel in entity.relationships:
                    lines.append(f"- {rel}")
            lines.append("")

    lines.append("## Context Taps")
    if not ocf_def.context_taps:
        lines.append("_No ContextTaps registered yet — this domain is not wired up._")
    else:
        lines.append(f"{len(ocf_def.context_taps)} ContextTap(s).")
        lines.append("")
        for tap in ocf_def.context_taps:
            lines.append(f"### `{tap.tap_id}` ({tap.tap_type.upper()})")
            lines.append(tap.description)
            lines.append("")
            lines.append("**Semantic glossary:**")
            lines.append(tap.semantic_glossary_block())
            lines.append("")
            roles = ", ".join(tap.allowed_roles) if tap.allowed_roles else "ALL (unrestricted)"
            lines.append(f"**Access control — allowed roles:** {roles}")
            lines.append("")

    lines.append("## Tap Relationships")
    lines.append(
        "_Advisory hints — not enforced — describing how one ContextTap's "
        "result commonly feeds another's argument (e.g. a search tool's "
        "result field that must be passed verbatim into a fetch tool)._"
    )
    lines.append("")
    if not ocf_def.relationships:
        lines.append("_No tap relationships registered yet — each ContextTap can be called independently._")
    else:
        for rel in ocf_def.relationships:
            lines.append(f"- `{rel.from_tap_id}` → `{rel.to_tap_id}`: {rel.mapping}")
    lines.append("")

    return "\n".join(lines)


def write_markdown(ocf_def: OCFDefinition) -> str:
    """Render + write the OCF markdown file, returning its path."""
    OCF_GENERATED_DIR.mkdir(parents=True, exist_ok=True)
    path = OCF_GENERATED_DIR / f"{ocf_def.display_name}_OCF.md"
    path.write_text(render_markdown(ocf_def), encoding="utf-8")
    return str(path)


def read_markdown(ocf_def: OCFDefinition) -> str:
    path = OCF_GENERATED_DIR / f"{ocf_def.display_name}_OCF.md"
    if not path.exists():
        write_markdown(ocf_def)
    return path.read_text(encoding="utf-8")
