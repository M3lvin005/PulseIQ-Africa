"""Native POST logout with audited revocation before browser-cookie removal."""

from __future__ import annotations

import asyncio
import html
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import parse_qsl
from uuid import UUID, uuid4

from psycopg import Connection
from psycopg.rows import TupleRow
from psycopg_pool import ConnectionPool
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import HTMLResponse
from starlette.routing import Route

from .cases import CaseScope
from .http_security import HttpSecurityPolicy, create_csp_nonce, security_headers
from .identity import AuthenticatedActor, PostgresIdentityRepository, RevokeSession, SessionAdministrationService
from .identity.ports import MembershipReader, SessionStatusReader
from .identity.sessions import SessionAdministrationError
from .identity.web import (
    BrowserAuthenticationError,
    BrowserRequestAuthenticator,
    BrowserSessionCodec,
    RequestIntegrityError,
)
from .postgres import DatabaseScope
from .rate_limit import RateLimitScope, RateLimitService

_BASE = "/api/v1/organizations/{organization}/workspaces/{workspace}/logout"


@dataclass(frozen=True, slots=True)
class LogoutRequestServices:
    sessions: SessionStatusReader
    memberships: MembershipReader
    administration: SessionAdministrationService


def postgres_logout_services(
    pool: ConnectionPool[Connection[TupleRow]], *, clock: Callable[[], datetime]
) -> Callable[[AuthenticatedActor, CaseScope], LogoutRequestServices]:
    def create(actor: AuthenticatedActor, scope: CaseScope) -> LogoutRequestServices:
        identity = PostgresIdentityRepository(
            pool, DatabaseScope(actor.actor_id, scope.organization_id, scope.workspace_id)
        )
        return LogoutRequestServices(
            identity,
            identity,
            SessionAdministrationService(identity, clock=clock, event_id_factory=lambda: str(uuid4())),
        )

    return create


class _RequestError(ValueError):
    def __init__(self, status: int, message: str) -> None:
        self.status, self.message = status, message


def _uuid(value: str) -> str:
    if str(UUID(value)) != value:
        raise ValueError("Canonical UUID required.")
    return value


def create_logout_application(
    *,
    services: Callable[[AuthenticatedActor, CaseScope], LogoutRequestServices],
    sessions: BrowserSessionCodec,
    limits: RateLimitService,
    security: HttpSecurityPolicy,
    clock: Callable[[], datetime],
) -> Starlette:
    """No password collection, GET mutation, external redirect or pool ownership."""

    def header(request: Request[Any], key: str) -> str | None:
        values = request.headers.getlist(key)
        if len(values) > 1:
            raise _RequestError(400, "Ambiguous request headers.")
        return values[0] if values else None

    def authenticate(cookie: str | None, scope: CaseScope) -> tuple[AuthenticatedActor, LogoutRequestServices]:
        actor = sessions.authenticate(cookie, now=clock())
        bound = services(actor, scope)
        actor = BrowserRequestAuthenticator(sessions, bound.sessions).authenticate(cookie, now=clock())
        membership = bound.memberships.find_active(
            actor_id=actor.actor_id, organization_id=scope.organization_id, workspace_id=scope.workspace_id
        )
        if membership is None:
            raise _RequestError(403, "This workspace cannot be used to record your sign-out.")
        return actor, bound

    def page(title: str, content: str, *, status: int, request_id: str) -> HTMLResponse:
        nonce = create_csp_nonce()
        headers = security_headers(security, csp_nonce=nonce, authenticated=True)
        headers["X-Request-ID"] = request_id
        escaped_nonce = html.escape(nonce, quote=True)
        markup = (
            f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(title)} · PulseIQ</title>'
            f'<style nonce="{escaped_nonce}">'
            "body{font:16px/1.6 system-ui,sans-serif;background:#f5f6f8;color:#202937;margin:0}"
            "main{max-width:620px;margin:64px auto;padding:28px;background:#fff;border:1px solid #dce1e7;border-radius:14px}"
            "h1{font-size:1.8rem;letter-spacing:-.03em}a{color:#244fa6}button{font:inherit;background:#244fa6;"
            "color:#fff;border:0;border-radius:7px;padding:10px 18px;cursor:pointer}"
            "a:focus-visible,button:focus-visible{outline:2px solid #1b55b6;outline-offset:3px}"
            "@media(max-width:700px){main{margin:24px 12px;padding:22px}}"
            f"</style></head><body><main><h1>{html.escape(title)}</h1>{content}</main></body></html>"
        )
        return HTMLResponse(markup, status_code=status, headers=headers)

    async def handle(request: Request[Any]) -> HTMLResponse:
        request_id = str(uuid4())
        try:
            scope = CaseScope(_uuid(request.path_params["organization"]), _uuid(request.path_params["workspace"]))
            if request.method not in ("GET", "POST"):
                raise _RequestError(405, "Use the sign-out confirmation form.")
            if request.url.query:
                raise _RequestError(400, "Unexpected sign-out query.")
            actor, bound = await run_in_threadpool(authenticate, header(request, "cookie"), scope)
            allowance = await run_in_threadpool(
                limits.check, RateLimitScope.WORKSPACE_READ_ACTOR, subject=actor.actor_id, request_id=request_id
            )
            if not allowance.allowed:
                result = page("Please wait", "<p>Try signing out again shortly.</p>", status=429, request_id=request_id)
                result.headers["Retry-After"] = str(allowance.retry_after_seconds)
                return result
            if request.method == "GET":
                csrf = sessions.issue(actor, now=clock()).csrf_token
                action = html.escape(request.url.path, quote=True)
                content = (
                    "<p>Sign out of this saved-workspace session on this browser. Other signed-in sessions stay active. "
                    "Saved records follow the workspace’s retention policy.</p>"
                    f'<form action="{action}" method="post"><input type="hidden" name="csrf" value="{html.escape(csrf, quote=True)}">'
                    f'<input type="hidden" name="request_id" value="{request_id}"><button type="submit">Sign out</button></form>'
                    '<p><a href="/workspaces">Keep working</a></p>'
                )
                return page("Sign out", content, status=200, request_id=request_id)
            if header(request, "content-type") not in (
                "application/x-www-form-urlencoded",
                "application/x-www-form-urlencoded; charset=UTF-8",
            ):
                raise _RequestError(415, "Use the sign-out confirmation form.")
            length = header(request, "content-length")
            if length is not None and (not length.isdecimal() or int(length) > 2048):
                raise _RequestError(413, "The sign-out request is too large.")
            body = bytearray()
            async with asyncio.timeout(5):
                async for chunk in request.stream():
                    if len(body) + len(chunk) > 2048:
                        raise _RequestError(413, "The sign-out request is too large.")
                    body.extend(chunk)
            text = body.decode("ascii")
            if re.search(r"%(?![0-9a-fA-F]{2})", text):
                raise ValueError("Invalid form encoding.")
            pairs = parse_qsl(
                text, keep_blank_values=True, strict_parsing=True, encoding="utf-8", errors="strict", max_num_fields=2
            )
            fields = dict(pairs)
            if len(pairs) != 2 or set(fields) != {"csrf", "request_id"} or not fields["csrf"]:
                raise ValueError("Invalid sign-out fields.")
            command_id = _uuid(fields["request_id"])
            sessions.validate_request(
                actor,
                method="POST",
                origin=header(request, "origin"),
                csrf_token=fields["csrf"],
                sec_fetch_site=header(request, "sec-fetch-site"),
            )
            await run_in_threadpool(
                bound.administration.logout,
                RevokeSession(
                    actor,
                    scope.organization_id,
                    scope.workspace_id,
                    "Actor signed out of the current browser session.",
                    command_id,
                ),
            )
            response = page(
                "Signed out",
                "<p>This session has been revoked. Saved workspace data was not deleted.</p>"
                '<p><a href="/auth/login">Sign in again</a></p>',
                status=200,
                request_id=request_id,
            )
            response.headers["Set-Cookie"] = sessions.clear_cookie()
            return response
        except BrowserAuthenticationError:
            status, message = 401, "This session is unavailable or has expired. Sign in again if you want to return."
        except RequestIntegrityError:
            status, message = 403, "The sign-out request could not be verified. Reopen the confirmation form and retry."
        except SessionAdministrationError:
            status, message = 401, "This session is no longer active. Sign in again if you want to return."
        except _RequestError as error:
            status, message = error.status, error.message
        except (ValueError, TypeError, UnicodeError):
            status, message = 400, "The sign-out request is invalid. Reopen the confirmation form and retry."
        except TimeoutError:
            status, message = 408, "The sign-out request timed out. Reopen the confirmation form and retry."
        except Exception:
            status, message = (
                503,
                "Sign-out could not be confirmed. Keep this page open and retry; your session cookie was not cleared.",
            )
        return page(
            "Sign-out unavailable",
            f'<p role="alert">{html.escape(message)}</p><p><a href="/workspaces">Return to saved workspaces</a></p>',
            status=status,
            request_id=request_id,
        )

    return Starlette(
        debug=False, routes=[Route(_BASE, handle, methods=["GET", "POST", "HEAD", "OPTIONS", "PUT", "PATCH", "DELETE"])]
    )
