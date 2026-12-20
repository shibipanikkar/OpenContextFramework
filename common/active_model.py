"""
Persisted "active model" override for the real Orchestrator/OCF
pipeline (``common/llm_auth.py::build_chat_model()``) — lets an ops
user test several models via the Control Plane's "Test LLM
Connectivity" module, then promote whichever one actually works to be
the model every real OCF/Sub Agent/Orchestrator LLM call uses, without
editing ``.env`` or restarting the backend.

Stored as a tiny JSON file (not in Settings/.env) specifically so it
can change at runtime — ``common.config.get_settings()`` is
``@lru_cache``'d for the process lifetime, but this file is re-read on
every ``build_chat_model()`` call, so a change here takes effect on
the very next LLM call.
"""

from __future__ import annotations

import json
import logging
from typing import Optional

from common.config import REPO_ROOT

logger = logging.getLogger(__name__)

ACTIVE_MODEL_PATH = REPO_ROOT / "active_model.json"


def get_active_model() -> Optional[str]:
    """The ops-selected model_key to use for every real LLM call, or
    ``None`` if no override is set (falls back to ``LLM_MODEL`` from
    ``.env``)."""
    if not ACTIVE_MODEL_PATH.exists():
        return None
    try:
        data = json.loads(ACTIVE_MODEL_PATH.read_text(encoding="utf-8"))
        return data.get("model_key") or None
    except Exception:
        logger.exception("Could not read active_model.json — falling back to LLM_MODEL from .env")
        return None


def set_active_model(model_key: Optional[str]) -> None:
    """Set (or clear, if ``model_key`` is ``None``) the active-model
    override."""
    if model_key is None:
        ACTIVE_MODEL_PATH.unlink(missing_ok=True)
        logger.info("Cleared active-model override — reverting to LLM_MODEL from .env")
        return
    ACTIVE_MODEL_PATH.write_text(json.dumps({"model_key": model_key}), encoding="utf-8")
    logger.info(
        "Active-model override set to '%s' — every real OCF/Orchestrator LLM call will use this model.",
        model_key,
    )
