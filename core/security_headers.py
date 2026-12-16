from __future__ import annotations

import os
import secrets

from starlette.middleware.base import BaseHTTPMiddleware


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        # Per-response nonce permits explicitly authorised server-rendered
        # inline scripts without enabling CSP 'unsafe-inline'.
        nonce = secrets.token_hex(16)
        request.state.csp_nonce = nonce

        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        # Verified Canvas LTI launches may be embedded only by the known,
        # account-configured Canvas origins. Ordinary pages stay DENY.
        frame_ancestors = getattr(request.state, "lti_frame_ancestors", ())
        if not (
            request.url.path in ("/lti/launch", "/lti/deep-link/submit")
            and frame_ancestors
        ):
            response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault(
            "Referrer-Policy", "strict-origin-when-cross-origin"
        )
        if request.url.path == "/settings/lti/canvas/callback":
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["Cache-Control"] = "no-store"
        response.headers.setdefault(
            "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
        )
        if request.url.path == "/lti/launch" and frame_ancestors:
            from core.lti.settings import frame_csp

            response.headers["Content-Security-Policy"] = frame_csp(
                tuple(frame_ancestors)
            )
        else:
            # Only the console needs blob media for a local file preview.
            media_sources = (
                "'self' blob:"
                if request.url.path.rstrip("/") == "/studio/console"
                else "'self'"
            )
            response.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'self'; "
                f"script-src 'self' 'nonce-{nonce}'; "
                "script-src-attr 'none'; "
                "style-src 'self'; "
                "style-src-attr 'none'; "
                "img-src 'self' data: blob:; "
                f"media-src {media_sources}; "
                "font-src 'self' data:; "
                "connect-src 'self'; "
                "object-src 'none'; "
                "base-uri 'self'; "
                "frame-ancestors 'none'; "
                "form-action 'self'",
            )
        if os.getenv("APP_ENV", "development").strip().lower() == "production":
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        return response
