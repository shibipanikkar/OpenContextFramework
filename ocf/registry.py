"""
Central OCF registry — the single place new domain OCFs
(Billing, Warranty, Dispatch, Returns, ...) are wired in.

Domains themselves are data: ``ocf/domains.yaml`` lists every domain's
identity (domain_key, display_name, description, status) — a domain
needs **no Python package at all** to exist, just that entry plus
``ocf/<domain_key>/config/dynamic_taps.yaml`` (Control-Plane-authored
ContextTaps). A domain only needs a real ``ocf/<domain_key>/`` Python
package if it wants code-defined ContextTaps
(``ocf/<domain_key>/context_taps.py``) or a business-authored ontology
(``ocf/<domain_key>/business_ontology.py``) — see
``_build_domain_module`` below. Nothing in the Control Plane, the
Orchestrator, or any Sub Agent needs to change either way.
"""

import importlib
import logging
from types import ModuleType, SimpleNamespace
from typing import Any

from common.config import OCF_ROOT
from ocf.base import OCFDefinition, build_ocf_definition, load_yaml, save_yaml

logger = logging.getLogger(__name__)

DOMAINS_REGISTRY_PATH = OCF_ROOT / "domains.yaml"

_MODULES: dict[str, Any] = {}
_DEFINITIONS: dict[str, OCFDefinition] = {}


def load_domain_manifests() -> list[dict]:
    """The raw ``ocf/domains.yaml`` entries — exposed for the Control
    Plane's domain CRUD (``control_plane/service.py``)."""
    return load_yaml(DOMAINS_REGISTRY_PATH).get("domains", []) or []


def save_domain_manifests(manifests: list[dict]) -> None:
    save_yaml(DOMAINS_REGISTRY_PATH, {"domains": manifests})


def has_domain_package(domain_key: str) -> bool:
    """True if ``ocf/<domain_key>/`` is a real Python package exposing
    ``get_context_taps`` (code-defined taps and/or a business ontology)
    rather than a pure-config domain backed only by ``ocf/domains.yaml``
    + its ``config/`` folder. Checking ``get_context_taps`` specifically
    (not just import success) matters because a package-less domain's
    bare ``ocf/<domain_key>/`` directory (created to hold its
    ``config/`` folder) is itself importable as an implicit PEP 420
    namespace package — it just has none of the real module contract."""
    try:
        module = importlib.import_module(f"ocf.{domain_key}")
        return hasattr(module, "get_context_taps")
    except ImportError:
        return False


def _build_domain_module(manifest: dict) -> ModuleType | SimpleNamespace:
    """Resolve the module-like object ``ocf.base.build_ocf_definition``
    expects for one domain: the real ``ocf.<domain_key>`` package if it
    exists (for code-defined taps), merged with ``ocf/domains.yaml``'s
    metadata (the single source of truth for display_name/description/
    status, even for code-backed domains) — otherwise a lightweight
    shim for a fully Control-Plane-authored, package-less domain."""
    domain_key = manifest["domain_key"]
    config_dir = OCF_ROOT / domain_key / "config"
    get_context_taps = lambda: []

    try:
        code_module = importlib.import_module(f"ocf.{domain_key}")
        if hasattr(code_module, "get_context_taps"):
            get_context_taps = code_module.get_context_taps
            config_dir = getattr(code_module, "CONFIG_DIR", config_dir)
    except ImportError:
        pass

    return SimpleNamespace(
        DOMAIN_KEY=domain_key,
        DISPLAY_NAME=manifest.get("display_name", domain_key),
        DESCRIPTION=manifest.get("description", ""),
        STATUS=manifest.get("status", "active"),
        CONFIG_DIR=config_dir,
        get_context_taps=get_context_taps,
    )


def load_all(force: bool = False) -> None:
    """Read ``ocf/domains.yaml`` and (re)build every domain's
    ``OCFDefinition`` from its code (if any) + on-disk YAML config.
    Domains no longer present in ``domains.yaml`` (deleted via the
    Control Plane) are dropped from the in-memory registry too."""
    manifests = load_domain_manifests()
    current_keys = {m["domain_key"] for m in manifests}
    for stale_key in set(_MODULES) - current_keys:
        _MODULES.pop(stale_key, None)
        _DEFINITIONS.pop(stale_key, None)

    for manifest in manifests:
        domain_key = manifest["domain_key"]
        module = _build_domain_module(manifest)
        if force and hasattr(module, "__name__"):
            importlib.reload(module)
            module = _build_domain_module(manifest)
        _MODULES[domain_key] = module
        _DEFINITIONS[domain_key] = build_ocf_definition(module)
        logger.info(
            "Loaded OCF '%s' (status=%s, taps=%d)",
            domain_key, module.STATUS, len(_DEFINITIONS[domain_key].context_taps),
        )


def reload_domain(domain_key: str) -> OCFDefinition:
    """Re-read a domain's YAML config (after a Control Plane edit) and
    rebuild its ``OCFDefinition``, without re-importing any Python
    module (ContextTap code itself hasn't changed)."""
    module = _MODULES.get(domain_key)
    if module is None:
        raise KeyError(f"Unknown OCF domain '{domain_key}'")
    _DEFINITIONS[domain_key] = build_ocf_definition(module)
    return _DEFINITIONS[domain_key]


def get_module(domain_key: str):
    if domain_key not in _MODULES:
        load_all()
    if domain_key not in _MODULES:
        raise KeyError(f"Unknown OCF domain '{domain_key}'")
    return _MODULES[domain_key]


def get(domain_key: str) -> OCFDefinition:
    if domain_key not in _DEFINITIONS:
        load_all()
    if domain_key not in _DEFINITIONS:
        raise KeyError(f"Unknown OCF domain '{domain_key}'")
    return _DEFINITIONS[domain_key]


def all_ocfs() -> list[OCFDefinition]:
    if not _DEFINITIONS:
        load_all()
    return list(_DEFINITIONS.values())


def active_ocfs() -> list[OCFDefinition]:
    return [d for d in all_ocfs() if d.status == "active"]
