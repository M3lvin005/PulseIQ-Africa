"""Small ASGI request driver independent of unit-test collection order."""

import asyncio
import json
from typing import Any


def request(application: Any, path: str, *, cookie: str, method: str = "GET") -> tuple[int, dict[str, str], Any]:
    async def run() -> tuple[int, dict[str, str], Any]:
        endpoint, _, query = path.partition("?")
        messages: list[dict[str, Any]] = []
        delivered = False

        async def receive() -> dict[str, Any]:
            nonlocal delivered
            if delivered:
                return {"type": "http.disconnect"}
            delivered = True
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message: dict[str, Any]) -> None:
            messages.append(message)

        await application(
            {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": method,
                "scheme": "https",
                "server": ("app.pulseiq.africa", 443),
                "client": ("127.0.0.1", 1234),
                "path": endpoint,
                "raw_path": endpoint.encode(),
                "root_path": "",
                "query_string": query.encode(),
                "headers": [(b"cookie", cookie.encode())],
            },
            receive,
            send,
        )
        start = messages[0]
        headers = {name.decode(): value.decode() for name, value in start["headers"]}
        payload = b"".join(message.get("body", b"") for message in messages[1:])
        content = payload.decode() if headers.get("content-type", "").startswith("text/html") else json.loads(payload)
        return start["status"], headers, content

    return asyncio.run(run())
