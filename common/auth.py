"""
Placeholder backend authentication, shared by every router
(``/orchestrator/*``, ``/ocf/*``, ``/control-plane/*``).

This is a stand-in for real gateway/IdP auth. The LLM gateway auth
pattern already used in this project (``common/llm_auth.py``) is OAuth2
client-credentials, which is appropriate for server-to-server calls
where a secret can be kept safely — it is NOT appropriate for a
browser-based UI, since a client secret embedded in JS served to every
user's browser isn't a secret. A browser SPA/static UI calling through
your organization's internal gateway will need an interactive flow
(e.g. Authorization Code + PKCE against your IdP) instead — swap
``require_api_key`` below for that once the exact gateway contract is
confirmed with the platform/infra team.

Until then, this is a single shared static API key (``BACKEND_API_KEY``)
so every router has *some* form of caller authentication rather than
none. It intentionally says nothing about *which role* the caller may
act as — that's the separate, per-request ``role`` field that each
OCF's own ContextTap access control enforces (see ocf/base.py).
"""

from typing import Optional

from fastapi import Header, HTTPException

from common.config import get_settings

API_KEY_HEADER_NAME = "X-Backend-Api-Key"


async def require_api_key(x_backend_api_key: Optional[str] = Header(default=None, alias=API_KEY_HEADER_NAME)) -> None:
    settings = get_settings()
    if not settings.backend_api_key:
        return  # no key configured -> left open (local/dev only)
    if x_backend_api_key != settings.backend_api_key:
        raise HTTPException(status_code=401, detail=f"Missing or invalid {API_KEY_HEADER_NAME} header.")
