"""Authenticated recurring history and owner-steward recovery controls."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from psycopg import Connection
from psycopg.rows import TupleRow
from psycopg_pool import ConnectionPool
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Route

from .http_security import CorsDenied, HttpSecurityPolicy, cors_headers, create_csp_nonce, security_headers
from .identity import PostgresIdentityRepository
from .identity.web import (
    BrowserAuthenticationError,
    BrowserRequestAuthenticator,
    BrowserSessionCodec,
    RequestIntegrityError,
)
from .postgres import DatabaseScope
from .rate_limit import RateLimitScope, RateLimitService
from .recurring import ConnectionError
from .recurring_adapters import _unique_pairs
from .recurring_postgres import PostgresRecurringRepository
from .recurring_review import recurring_review_html

_BASE = "/api/v1/organizations/{organization}/workspaces/{workspace}/connections/{resource}"


def create_recurring_application(
    *,
    pool: ConnectionPool[Connection[TupleRow]],
    sessions: BrowserSessionCodec,
    limits: RateLimitService,
    security: HttpSecurityPolicy,
    clock: Callable[[], datetime],
) -> Starlette:
    def unique_header(request: Request[Any], name: str) -> str | None:
        values = request.headers.getlist(name)
        if len(values) > 1:
            raise ValueError("Ambiguous request.")
        return values[0] if values else None

    def context(cookie: str | None, organization: str, workspace: str) -> tuple[Any, PostgresRecurringRepository]:
        for value in (organization, workspace):
            if str(UUID(value)) != value:
                raise ValueError("Canonical identifier required.")
        actor = sessions.authenticate(cookie, now=clock())
        scope = DatabaseScope(actor.actor_id, organization, workspace)
        actor = BrowserRequestAuthenticator(sessions, PostgresIdentityRepository(pool, scope)).authenticate(
            cookie, now=clock()
        )
        return actor, PostgresRecurringRepository(pool, scope)

    async def handle(request: Request[Any]) -> Response:
        reference = str(uuid4())
        nonce = create_csp_nonce()
        headers = security_headers(security, csp_nonce=nonce, authenticated=True)
        headers["X-Request-ID"] = reference

        def respond(value: object, status: int = 200) -> JSONResponse:
            return JSONResponse(
                json.loads(json.dumps(value, default=lambda value: value.isoformat())), status, headers=headers
            )

        try:
            origin = unique_header(request, "origin")
            if origin is not None:
                headers.update(
                    cors_headers(
                        security,
                        origin=origin,
                        requested_method=unique_header(request, "access-control-request-method")
                        if request.method == "OPTIONS"
                        else None,
                    )
                )
            if request.method == "OPTIONS":
                if origin is None:
                    raise RequestIntegrityError("origin_required")
                return respond({})
            resource = request.path_params["resource"]
            if request.query_params or resource not in {"review", "status", "control"}:
                return respond({"error": {"code": "resource_not_found"}}, 404)
            if request.method != ("POST" if resource == "control" else "GET"):
                return respond({"error": {"code": "method_not_allowed"}}, 405)
            actor, repository = await run_in_threadpool(
                context,
                unique_header(request, "cookie"),
                request.path_params["organization"],
                request.path_params["workspace"],
            )
            sessions.validate_request(
                actor,
                method=request.method,
                origin=origin,
                csrf_token=unique_header(request, "x-csrf-token"),
                sec_fetch_site=unique_header(request, "sec-fetch-site"),
            )
            decision = await run_in_threadpool(
                limits.check,
                RateLimitScope.CASE_WRITE_ACTOR if request.method == "POST" else RateLimitScope.WORKSPACE_READ_ACTOR,
                subject=actor.actor_id,
                request_id=reference,
            )
            if not decision.allowed:
                headers["Retry-After"] = str(decision.retry_after_seconds)
                return respond({"error": {"code": "rate_limited"}}, 429)
            if resource == "control":
                if (unique_header(request, "content-type") or "").split(";", 1)[0] != "application/json":
                    return respond({"error": {"code": "json_required"}}, 415)
                body = bytearray()
                async with asyncio.timeout(5):
                    async for chunk in request.stream():
                        body.extend(chunk)
                        if len(body) > 1024:
                            return respond({"error": {"code": "request_too_large"}}, 413)
                payload = json.loads(body, object_pairs_hook=_unique_pairs)
                if not isinstance(payload, dict) or set(payload) != {"connection_id", "action"}:
                    raise ValueError("Invalid request.")
                connection_id = str(UUID(payload["connection_id"]))
                if connection_id != payload["connection_id"] or payload["action"] not in {"retry", "pause", "resume"}:
                    raise ValueError("Invalid request.")
                await run_in_threadpool(repository.control, connection_id, payload["action"], clock())
                return respond({"status": "updated"})
            status = await run_in_threadpool(repository.status, clock())
            if resource == "review":
                return HTMLResponse(
                    recurring_review_html(
                        status=status,
                        api_base=request.url.path.removesuffix("/review"),
                        nonce=nonce,
                        csrf=sessions.issue(actor, now=clock()).csrf_token,
                        actor_id=actor.actor_id,
                    ),
                    headers=headers,
                )
            return respond(status)
        except (BrowserAuthenticationError, RequestIntegrityError, CorsDenied):
            return respond({"error": {"code": "request_not_authorized"}}, 403)
        except ConnectionError as exc:
            return respond({"error": {"code": exc.code}}, 403 if exc.code == "connection_access_denied" else 409)
        except (ValueError, TypeError, KeyError, TimeoutError):
            return respond({"error": {"code": "invalid_request"}}, 400)
        except Exception:
            # No source URL, provider error or credential is returned to browsers.
            return respond({"error": {"code": "connections_unavailable"}}, 503)

    return Starlette(routes=[Route(_BASE, handle, methods=["GET", "POST", "OPTIONS"])])
