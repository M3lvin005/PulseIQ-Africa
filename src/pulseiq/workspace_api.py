"""Protected server-rendered workspace entry and validation-review navigation."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import quote
from uuid import UUID, uuid4

from psycopg import Connection
from psycopg.rows import TupleRow
from psycopg_pool import ConnectionPool
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import HTMLResponse
from starlette.routing import Route

from pulseiq.http_security import HttpSecurityPolicy, create_csp_nonce, security_headers
from pulseiq.identity import AuthenticatedActor, AuthorizationService, Permission, PostgresIdentityRepository
from pulseiq.identity.web import BrowserAuthenticationError, BrowserSessionCodec
from pulseiq.postgres import DatabaseScope
from pulseiq.quality_api import EvidenceCursorCodec
from pulseiq.rate_limit import RateLimitScope, RateLimitService
from pulseiq.workspaces import ValidationRunDirectoryService, WorkspaceAccessError, WorkspaceDirectoryService
from pulseiq.workspaces_postgres import PostgresValidationRunDirectory, PostgresWorkspaceDirectory

_PATH = re.compile(r"^/workspace(?:/organizations/([^/]+)/workspaces/([^/]+))?$")


@dataclass(frozen=True, slots=True)
class WorkspaceServices:
    directory: Callable[[AuthenticatedActor], WorkspaceDirectoryService]
    runs: Callable[[AuthenticatedActor, str, str], ValidationRunDirectoryService]


def postgres_workspace_services(
    pool: ConnectionPool[Connection[TupleRow]],
    *,
    clock: Callable[[], datetime],
) -> WorkspaceServices:
    def directory(actor: AuthenticatedActor) -> WorkspaceDirectoryService:
        return WorkspaceDirectoryService(PostgresWorkspaceDirectory(pool, actor_id=actor.actor_id), clock=clock)

    def runs(actor: AuthenticatedActor, organization: str, workspace: str) -> ValidationRunDirectoryService:
        scope = DatabaseScope(actor.actor_id, organization, workspace)
        identity = PostgresIdentityRepository(pool, scope)
        return ValidationRunDirectoryService(
            PostgresValidationRunDirectory(pool, scope),
            AuthorizationService(identity, identity, clock=clock),
            organization_id=organization,
            workspace_id=workspace,
        )

    return WorkspaceServices(directory, runs)


def _document(title: str, body: str, *, nonce: str) -> str:
    assets = Path(__file__).parent / "assets"
    css = (assets / "quality/review.css").read_text(encoding="utf-8")
    logo = (assets / "brand/symbol.svg").read_text(encoding="utf-8")
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<title>{escape(title)} · PulseIQ Africa</title><style nonce="{nonce}">{css}'
        ".identity{display:flex;align-items:center;gap:.7rem;color:var(--text);text-decoration:none}"
        ".identity svg{width:32px;height:32px}.cards{display:grid;gap:1rem;"
        "grid-template-columns:repeat(auto-fit,minmax(min(100%,280px),1fr));list-style:none;padding:0}"
        ".cards li{border:1px solid var(--line);border-radius:12px;padding:1.2rem;background:var(--surface)}"
        ".cards h2{font-size:1.15rem}a{color:var(--text)}.action{display:inline-block;"
        "border:1px solid var(--line);border-radius:8px;padding:.6rem .9rem;"
        "min-height:44px;text-decoration:none;background:var(--fill)}"
        '</style></head><body><a class="skip" href="#main">Skip to workspace content</a>'
        f'<header><a class="identity" href="/workspace"><span aria-hidden="true">{logo}</span>'
        "<strong>PulseIQ Africa</strong></a><span>Governed workspace</span></header>"
        f'<main id="main"><h1>{escape(title)}</h1>{body}</main></body></html>'
    )


def create_workspace_application(
    *,
    services: WorkspaceServices,
    sessions: BrowserSessionCodec,
    cursors: EvidenceCursorCodec,
    limits: RateLimitService,
    security: HttpSecurityPolicy,
    clock: Callable[[], datetime],
    cases_enabled: bool = False,
    activation_enabled: bool = False,
    analysis_enabled: bool = False,
    logout_enabled: bool = False,
    intake_enabled: bool = False,
    reports_enabled: bool = False,
    connections_enabled: bool = False,
) -> Starlette:
    async def handle(request: Request[Any]) -> HTMLResponse:
        nonce, request_id = create_csp_nonce(), str(uuid4())
        response_headers: dict[str, str] = {}
        status, title, body = 200, "Your workspaces", ""
        try:
            cookies = request.headers.getlist("cookie")
            if len(cookies) > 1:
                raise ValueError("Ambiguous cookie header.")
            actor = sessions.authenticate(cookies[0] if cookies else None, now=clock())
            directory = services.directory(actor)
            await run_in_threadpool(directory.require_session, actor)
            if request.method != "GET":
                status, title, body = 405, "Open workspace", "<p>Use a workspace link to continue.</p>"
                response_headers["Allow"] = "GET"
            else:
                match = _PATH.fullmatch(request.url.path)
                if match is None:
                    raise ValueError("Invalid workspace route.")
                if any(key != "cursor" or len(request.query_params.getlist(key)) != 1 for key in request.query_params):
                    raise ValueError("Invalid workspace query.")
                allowance = await run_in_threadpool(
                    limits.check,
                    RateLimitScope.WORKSPACE_READ_ACTOR,
                    subject=actor.actor_id,
                    request_id=request_id,
                )
                if not allowance.allowed:
                    status, title, body = 429, "Please wait", "<p>Wait before refreshing workspace evidence.</p>"
                    response_headers["Retry-After"] = str(allowance.retry_after_seconds)
                else:
                    organization, workspace = match.groups()
                    if organization is not None:
                        organization, workspace = str(UUID(organization)), str(UUID(workspace or ""))
                    binding = f"{actor.actor_id}:workspaces:{organization or ''}:{workspace or ''}"
                    cursor = request.query_params.get("cursor")
                    after = cursors.decode(cursor, binding=binding) if cursor else None
                    if after is not None and not isinstance(after, str):
                        raise ValueError("Invalid workspace cursor.")
                    if organization is None:
                        if after is not None:
                            UUID(after)
                        page = await run_in_threadpool(directory.list, actor, after=after)
                        body = (
                            "<p>Choose a workspace. Access is checked against your current membership each time.</p>"
                            '<ul class="cards">'
                        )
                        for entry in page.entries:
                            membership = entry.membership
                            href = (
                                f"/workspace/organizations/{UUID(membership.organization_id)}"
                                f"/workspaces/{UUID(membership.workspace_id)}"
                            )
                            body += (
                                f"<li><p>{escape(entry.organization_name)}</p><h2>{escape(entry.workspace_name)}</h2>"
                            )
                            body += f"<p>Your role: {escape(membership.role.value.replace('_', ' '))}</p>"
                            if directory.can(actor, membership, Permission.DATASET_VIEW):
                                body += f'<a class="action" href="{href}">Open validation evidence</a>'
                            else:
                                body += "<p>Your role does not include dataset review.</p>"
                            if cases_enabled and directory.can(actor, membership, Permission.CASE_VIEW):
                                case_href = (
                                    f"/api/v1/organizations/{membership.organization_id}/workspaces/"
                                    f"{membership.workspace_id}/cases/review"
                                )
                                body += f'<a class="action" href="{case_href}">Open investigations</a>'
                            if logout_enabled:
                                logout_href = (
                                    f"/api/v1/organizations/{UUID(membership.organization_id)}/workspaces/"
                                    f"{UUID(membership.workspace_id)}/logout"
                                )
                                body += f' <a href="{logout_href}">Sign out of this session</a>'
                            if intake_enabled and directory.can(actor, membership, Permission.DATASET_UPLOAD):
                                intake_href = (
                                    f"/api/v1/organizations/{UUID(membership.organization_id)}/workspaces/"
                                    f"{UUID(membership.workspace_id)}/intake/review"
                                )
                                body += f' <a class="action" href="{intake_href}">Save or resume an upload</a>'
                            if reports_enabled and directory.can(actor, membership, Permission.REPORT_VIEW):
                                report_href = (
                                    f"/api/v1/organizations/{UUID(membership.organization_id)}/workspaces/"
                                    f"{UUID(membership.workspace_id)}/reports/review"
                                )
                                body += f' <a class="action" href="{report_href}">Saved report history</a>'
                            if connections_enabled and directory.can(actor, membership, Permission.DATASET_VIEW):
                                connection_href = (
                                    f"/api/v1/organizations/{UUID(membership.organization_id)}/workspaces/"
                                    f"{UUID(membership.workspace_id)}/connections/review"
                                )
                                body += (
                                    f' <a class="action" href="{connection_href}">Connections and refresh alerts</a>'
                                )
                            body += "</li>"
                        body += "</ul>"
                        if not page.entries:
                            body += (
                                "<p>No permitted workspaces on this page. Complete sign-in requirements "
                                "or contact your workspace administrator.</p>"
                            )
                        next_after = page.next_after
                    else:
                        assert workspace is not None
                        runs = services.runs(actor, organization, workspace)
                        run_page = await run_in_threadpool(runs.list, actor, after=after)
                        title = run_page.workspace_name
                        body = '<p><a href="/workspace">All workspaces</a></p>'
                        if logout_enabled:
                            body += (
                                f'<p><a href="/api/v1/organizations/{organization}/workspaces/{workspace}/logout">'
                                "Sign out of this session</a></p>"
                            )
                        body += f"<p>{escape(run_page.organization_name)}</p><h2>Completed validation evidence</h2>"
                        body += (
                            "<p>Open a run to inspect its original checks and warning history."
                            ' This list does not approve activation.</p><ul class="cards">'
                        )
                        for run_entry in run_page.entries:
                            stamp = run_entry.completed_at.astimezone(UTC).strftime("%d %b %Y, %H:%M UTC")
                            href = (
                                f"/api/v1/organizations/{organization}/workspaces/{workspace}"
                                f"/validation-runs/{UUID(run_entry.validation_run_id)}/review"
                            )
                            body += f"<li><h3>Validation · {stamp}</h3><dl>"
                            for label, value in (
                                ("Records", run_entry.row_count),
                                ("Original score", f"{run_entry.composite_score:g}%"),
                                ("Blocking issues", run_entry.blocking_issue_count),
                                ("Original warnings", run_entry.warning_issue_count),
                            ):
                                body += f"<dt>{label}</dt><dd>{escape(str(value))}</dd>"
                            body += f'</dl><a class="action" href="{href}">Review validation</a>'
                            if (
                                activation_enabled
                                and run_entry.dataset_id
                                and await run_in_threadpool(runs.can_activate, actor, run_entry.dataset_id)
                            ):
                                activation_href = (
                                    f"/api/v1/organizations/{organization}/workspaces/{workspace}/datasets/"
                                    f"{UUID(run_entry.dataset_id)}/activation/review?run={UUID(run_entry.validation_run_id)}"
                                )
                                body += f' <a class="action" href="{activation_href}">Choose analysis version</a>'
                            if (
                                analysis_enabled
                                and run_entry.dataset_id
                                and await run_in_threadpool(runs.can_analyze, actor, run_entry.dataset_id)
                            ):
                                analysis_href = (
                                    f"/api/v1/organizations/{organization}/workspaces/{workspace}/datasets/"
                                    f"{UUID(run_entry.dataset_id)}/analysis/review"
                                )
                                body += (
                                    "<details><summary>Open active analysis</summary>"
                                    "<p>Choose a view enabled for the active version.</p><ul>"
                                )
                                for capability, label in (
                                    ("transaction_analytics", "Transactions"),
                                    ("customer_analytics", "Customers"),
                                    ("repayment_analytics", "Outcomes"),
                                ):
                                    body += f'<li><a href="{analysis_href}?capability={capability}">{label}</a></li>'
                                body += "</ul></details>"
                            body += "</li>"
                        body += "</ul>"
                        if not run_page.entries:
                            body += (
                                "<p>No completed validation runs on this page. A source must be imported, mapped "
                                "and validated before it appears here.</p>"
                            )
                        next_after = run_page.next_after
                    if next_after is not None:
                        token = cursors.encode(next_after, binding=binding)
                        body += f'<p><a class="action" href="?cursor={quote(token, safe="")}">Next page</a></p>'
                    if cursor:
                        body += f'<p><a href="{escape(request.url.path)}">First page</a></p>'
        except BrowserAuthenticationError:
            status, title, body = (
                401,
                "Sign in to continue",
                '<p>Your session is unavailable. <a href="/auth/sign-in">Sign in again</a>.</p>',
            )
        except WorkspaceAccessError as exc:
            status = 401 if exc.code == "session_inactive" else 403
            title, body = (
                "Access unavailable",
                '<p>Current access does not permit this view. <a href="/workspace">Return to workspaces</a>.</p>',
            )
        except ValueError:
            status, title, body = (
                400,
                "Selection unavailable",
                '<p>Open a fresh workspace link to continue.</p><a href="/workspace">All workspaces</a>',
            )
        except Exception:
            status, title, body = (
                503,
                "Workspace temporarily unavailable",
                "<p>Try again later. No access or evidence has been assumed.</p>",
            )
        response_headers.update(security_headers(security, csp_nonce=nonce, authenticated=True))
        response_headers["X-Request-ID"] = request_id
        body += f"<p>Request reference: {request_id}</p>"
        return HTMLResponse(_document(title, body, nonce=nonce), status_code=status, headers=response_headers)

    return Starlette(
        debug=False,
        routes=[
            Route(path, handle, methods=["GET", "POST", "HEAD", "OPTIONS", "PUT", "PATCH", "DELETE"])
            for path in ("/workspace", "/workspace/organizations/{organization}/workspaces/{workspace}")
        ],
    )
