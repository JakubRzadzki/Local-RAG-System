"""Protection against other websites sending requests to this local app."""

from collections.abc import Collection

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


class OriginCheckMiddleware:
    """Refuse state-changing requests that a browser sends from an unknown origin.

    CORS only stops a foreign page from *reading* a response; a simple form POST is still
    delivered and executed. Browsers always attach ``Origin`` to such requests, so an unknown
    one is rejected. Clients that send no ``Origin`` (curl, scripts) are not browsers and
    cannot be abused this way. The origin is not compared with ``Host``, because a DNS
    rebinding attack makes those two match.
    """

    def __init__(self, app: ASGIApp, allowed_origins: Collection[str]) -> None:
        self._app = app
        self._allowed = frozenset(allowed_origins)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] not in SAFE_METHODS:
            origin = Headers(scope=scope).get("origin")
            if origin is not None and origin not in self._allowed:
                response = JSONResponse(
                    {"detail": f"Origin '{origin}' is not allowed. Add it to RAG_CORS_ORIGINS."},
                    status_code=403,
                )
                await response(scope, receive, send)
                return
        await self._app(scope, receive, send)
