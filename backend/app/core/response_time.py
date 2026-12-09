"""`X-Response-Time-Ms` response header, kept from the previous middleware.

It is listed under "Exposes" in INTEGRATIONS.md, so it stays. The request id and the
access log now come from `app.core.observability`.
"""

import time

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send


class ResponseTimeMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = time.perf_counter()

        async def timed_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                elapsed_ms = (time.perf_counter() - started) * 1000
                MutableHeaders(scope=message)["X-Response-Time-Ms"] = f"{elapsed_ms:.2f}"
            await send(message)

        await self.app(scope, receive, timed_send)
