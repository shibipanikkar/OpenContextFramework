"""
Shared TLS-verification helper for every outbound ``httpx`` client in
this project (the LLM gateway, Langfuse, and Control-Plane-authored
dynamic API/GraphQL ContextTaps).

Corporate networks commonly run a TLS-inspecting proxy that re-signs
outbound HTTPS traffic with its own root CA — that CA is installed in
the OS certificate store (so normal browsers/OS tools trust it) but
NOT in ``certifi``'s bundled CA list, which is what ``httpx`` uses by
default. That mismatch surfaces as ``SSL: CERTIFICATE_VERIFY_FAILED:
self-signed certificate in certificate chain`` even for a publicly
trusted site. Building the SSL context from the OS store instead of
certifi fixes this without disabling verification.
"""

from __future__ import annotations

import logging
import ssl
from typing import Optional

logger = logging.getLogger(__name__)


def build_ssl_verify_arg(cert_file: Optional[str] = None):
    """Resolve the ``verify`` argument for ``httpx.Client``/``AsyncClient``.

    If ``cert_file`` is set (``SSL_CERT_FILE`` env var), use it directly.
    Otherwise build an ``ssl.SSLContext`` from the OS certificate store
    (handles a corporate TLS-inspecting proxy's root CA), falling back
    to httpx's own certifi-based default if that fails for any reason.
    """
    if cert_file:
        return cert_file
    try:
        context = ssl.create_default_context()
        context.load_default_certs(ssl.Purpose.SERVER_AUTH)
        return context
    except Exception as e:
        logger.warning(
            "Could not build SSL context from the OS certificate store "
            "(%s); falling back to httpx's default (certifi-based) "
            "verification.", e,
        )
        return True
