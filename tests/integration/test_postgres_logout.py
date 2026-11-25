"""Native logout revokes the real scoped server session and appends its audit."""

import asyncio
import re
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode

import psycopg
from psycopg_pool import ConnectionPool
from test_postgres_identity_rls import (
    ACTOR_A,
    ORG_A,
    ORG_B,
    SESSION_A,
    WORKSPACE_A,
    WORKSPACE_B,
    _configure_application_role,
)
from test_postgres_identity_rls import migrated_database as migrated_database

from pulseiq.http_security import HttpSecurityPolicy
from pulseiq.identity import AuthenticatedActor, BrowserSessionKey, BrowserSessionPolicy
from pulseiq.identity.web import BrowserSessionCodec
from pulseiq.logout_api import create_logout_application, postgres_logout_services
from pulseiq.rate_limit import InMemoryRateLimitStore, RateLimitService


def test_native_logout_commits_revocation_and_audit_in_exact_workspace(migrated_database: str) -> None:
    now = datetime.now(UTC)
    origin = "https://saved.pulseiq.africa"
    with psycopg.connect(migrated_database) as connection:
        row = connection.execute(
            "SELECT authenticated_at,expires_at FROM pulseiq.sessions WHERE session_id=%s", (SESSION_A,)
        ).fetchone()
    assert row is not None
    actor = AuthenticatedActor(ACTOR_A, SESSION_A, row[0], row[1], ("mfa",))
    codec = BrowserSessionCodec(
        BrowserSessionKey("test", b"a" * 32, b"b" * 32), policy=BrowserSessionPolicy(frozenset({origin}))
    )
    envelope = codec.issue(actor, now=now)
    cookie = envelope.set_cookie.split(";", 1)[0]
    base = f"/api/v1/organizations/{ORG_A}/workspaces/{WORKSPACE_A}/logout"
    with ConnectionPool(migrated_database, min_size=1, max_size=2, configure=_configure_application_role) as pool:
        app = create_logout_application(
            services=postgres_logout_services(pool, clock=lambda: now),
            sessions=codec,
            limits=RateLimitService(InMemoryRateLimitStore(), subject_pepper=b"c" * 32, clock=lambda: now),
            security=HttpSecurityPolicy(origin, frozenset({origin})),
            clock=lambda: now,
        )

        async def request(path: str, method: str = "GET", payload: bytes = b"") -> tuple[int, dict[str, str], str]:
            messages: list[dict[str, Any]] = []

            async def receive() -> dict[str, Any]:
                return {"type": "http.request", "body": payload, "more_body": False}

            async def send(message: dict[str, Any]) -> None:
                messages.append(message)

            await app(
                {
                    "type": "http",
                    "http_version": "1.1",
                    "method": method,
                    "scheme": "https",
                    "path": path,
                    "raw_path": path.encode(),
                    "query_string": b"",
                    "server": ("saved.pulseiq.africa", 443),
                    "client": ("127.0.0.1", 1234),
                    "headers": [
                        (b"cookie", cookie.encode()),
                        (b"origin", origin.encode()),
                        (b"content-type", b"application/x-www-form-urlencoded"),
                        (b"sec-fetch-site", b"same-origin"),
                    ],
                },
                receive,
                send,
            )
            start = messages[0]
            return (
                start["status"],
                {k.decode(): v.decode() for k, v in start["headers"]},
                b"".join(message.get("body", b"") for message in messages[1:]).decode(),
            )

        status, _, _ = asyncio.run(request(f"/api/v1/organizations/{ORG_B}/workspaces/{WORKSPACE_B}/logout"))
        assert status == 403
        status, _, markup = asyncio.run(request(base))
        assert status == 200
        csrf = re.search(r'name="csrf" value="([^"]+)"', markup)
        request_id = re.search(r'name="request_id" value="([^"]+)"', markup)
        assert csrf and request_id
        status, headers, _ = asyncio.run(
            request(
                base,
                "POST",
                urlencode(
                    {
                        "csrf": csrf.group(1),
                        "request_id": request_id.group(1),
                    }
                ).encode(),
            )
        )
        assert status == 200 and "Max-Age=0" in headers["set-cookie"]
        assert asyncio.run(request(base))[0] == 401
    with psycopg.connect(migrated_database) as connection:
        assert connection.execute(
            "SELECT status FROM pulseiq.sessions WHERE session_id=%s", (SESSION_A,)
        ).fetchone() == ("revoked",)
        assert connection.execute(
            "SELECT organization_id::text,workspace_id::text,actor_id::text FROM pulseiq.audit_events "
            "WHERE action='session.revoked' AND target_id=%s",
            (SESSION_A,),
        ).fetchall() == [(ORG_A, WORKSPACE_A, ACTOR_A)]
