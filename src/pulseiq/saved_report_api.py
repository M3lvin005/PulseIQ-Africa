"""Protected immutable report history with native save confirmation and downloads."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl
from uuid import UUID, uuid4

from psycopg import Connection
from psycopg.rows import TupleRow
from psycopg_pool import ConnectionPool
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Route

from .datasets.activation_service import ActivationError, ActivationScope
from .datasets.active_analysis import ActiveAnalysisError
from .datasets.contracts import DatasetCapability
from .datasets.validation import DatasetValidationStorage
from .http_security import CorsDenied, HttpSecurityPolicy, cors_headers, create_csp_nonce, security_headers
from .identity import AuthenticatedActor, AuthorizationService, PostgresIdentityRepository
from .identity.ports import SessionStatusReader
from .identity.web import (
    BrowserAuthenticationError,
    BrowserRequestAuthenticator,
    BrowserSessionCodec,
    RequestIntegrityError,
)
from .postgres import DatabaseScope
from .rate_limit import RateLimitScope, RateLimitService
from .report import build_saved_analysis_pdf
from .saved_analysis import SavedAnalysisError
from .saved_analysis_api import postgres_saved_analysis_services
from .saved_reports import SavedReport, SavedReportError, SavedReportService
from .saved_reports_postgres import PostgresSavedReportRepository

_BASE = "/api/v1/organizations/{organization}/workspaces/{workspace}/datasets/{dataset}/reports"
_WORKSPACE_BASE = "/api/v1/organizations/{organization}/workspaces/{workspace}/reports"
_FIELDS = {"capability", "activation", "revision"}


@dataclass(frozen=True, slots=True)
class SavedReportRequestServices:
    sessions: SessionStatusReader
    reports: SavedReportService


def postgres_saved_report_services(
    pool: ConnectionPool[Connection[TupleRow]], storage: DatasetValidationStorage, *, clock: Callable[[], datetime]
) -> Callable[[AuthenticatedActor, ActivationScope], SavedReportRequestServices]:
    analyses = postgres_saved_analysis_services(pool, storage, clock=clock)

    def create(actor: AuthenticatedActor, scope: ActivationScope) -> SavedReportRequestServices:
        database_scope = DatabaseScope(actor.actor_id, scope.organization_id, scope.workspace_id)
        identity = PostgresIdentityRepository(pool, database_scope)
        return SavedReportRequestServices(
            identity,
            SavedReportService(
                PostgresSavedReportRepository(pool, database_scope),
                analyses(actor, scope).analysis,
                AuthorizationService(identity, identity, clock=clock),
                clock=clock,
            ),
        )

    return create


class _RequestError(ValueError):
    def __init__(self, status: int, code: str) -> None:
        self.status, self.code = status, code


def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate field.")
        result[key] = value
    return result


def _nonfinite(value: str) -> Any:
    raise ValueError("Non-finite JSON is invalid.")


def _uuid(value: str) -> str:
    if str(UUID(value)) != value:
        raise ValueError("Canonical UUID required.")
    return value


def _selection(fields: dict[str, Any], *, native: bool) -> tuple[DatasetCapability, str, int]:
    if set(fields) != _FIELDS:
        raise ValueError("Choose an exact report source.")
    if not isinstance(fields["capability"], str) or not isinstance(fields["activation"], str):
        raise ValueError("Invalid report source.")
    revision = fields["revision"]
    if native:
        if not isinstance(revision, str) or re.fullmatch(r"[1-9][0-9]{0,18}", revision) is None:
            raise ValueError("Invalid revision.")
        revision = int(revision)
    if type(revision) is not int or not 1 <= revision < 2**63:
        raise ValueError("Invalid revision.")
    return DatasetCapability(fields["capability"]), _uuid(fields["activation"]), revision


def _metadata(report: SavedReport) -> dict[str, Any]:
    source = json.loads(report.snapshot_json)
    return {
        "report_id": report.report_id,
        "actor_id": report.actor_id,
        "created_at": report.created_at.astimezone(UTC).isoformat(),
        "activation_id": report.activation_id,
        "activation_revision": report.activation_revision,
        "snapshot_sha256": report.snapshot_sha256,
        "document_sha256": report.document_sha256,
        "request_id": report.request_id,
        "command_sha256": report.command_sha256,
        "selected_capability": source["selected_capability"],
        "lineage": source["lineage"],
    }


def _page(title: str, content: str, nonce: str) -> str:
    css = (Path(__file__).parent / "assets/quality/review.css").read_text(encoding="utf-8")
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>{escape(title)} · PulseIQ Africa</title><style nonce="{nonce}">{css}</style></head>'
        '<body><a class="skip" href="#main">Skip to reports</a><header><strong>PulseIQ Africa</strong>'
        '<a href="/workspace">Workspaces</a></header><main id="main">'
        f"<h1>{escape(title)}</h1>{content}</main></body></html>"
    )


def _form(base: str, fields: dict[str, Any], csrf: str, key: str, actor_id: str) -> str:
    hidden = {**fields, "csrf": csrf, "request_id": key, "actor_id": actor_id}
    return (
        f'<form action="{escape(base, quote=True)}" method="post">'
        + "".join(
            f'<input type="hidden" name="{escape(name)}" value="{escape(str(value), quote=True)}">'
            for name, value in hidden.items()
        )
        + "<p>Retain this exact aggregate snapshot, original warnings and a standalone HTML report in this workspace. "
        "It will follow the workspace retention policy. Source records are not included.</p>"
        + '<button type="submit">Save this report</button></form>'
    )


def create_saved_report_application(
    *,
    services: Callable[[AuthenticatedActor, ActivationScope], SavedReportRequestServices],
    sessions: BrowserSessionCodec,
    limits: RateLimitService,
    security: HttpSecurityPolicy,
    clock: Callable[[], datetime],
) -> Starlette:
    def header(request: Request[Any], name: str) -> str | None:
        values = request.headers.getlist(name)
        if len(values) > 1:
            raise _RequestError(400, "ambiguous_header")
        return values[0] if values else None

    def authenticate(
        cookie: str | None, scope: ActivationScope
    ) -> tuple[AuthenticatedActor, SavedReportRequestServices]:
        actor = sessions.authenticate(cookie, now=clock())
        bound = services(actor, scope)
        actor = BrowserRequestAuthenticator(sessions, bound.sessions).authenticate(cookie, now=clock())
        return actor, bound

    async def handle(request: Request[Any]) -> Response:
        request_id, nonce = str(uuid4()), create_csp_nonce()
        cors: dict[str, str] = {}
        native, fields, command_key, csrf, original_actor = False, {}, "", "", ""
        recovery_actor: AuthenticatedActor | None = None
        base = request.url.path.split("/reports", 1)[0] + "/reports"
        status, code = 503, "service_unavailable"
        try:
            origin = header(request, "origin")
            if origin is not None:
                cors = cors_headers(
                    security,
                    origin=origin,
                    requested_method=header(request, "access-control-request-method")
                    if request.method == "OPTIONS"
                    else None,
                )
            headers = {**security_headers(security, csp_nonce=nonce), **cors, "X-Request-ID": request_id}
            scope = ActivationScope(
                _uuid(request.path_params["organization"]),
                _uuid(request.path_params["workspace"]),
                _uuid(request.path_params.get("dataset", str(UUID(int=0)))),
            )
            workspace_history = "dataset" not in request.path_params
            if request.method == "OPTIONS":
                if origin is None:
                    raise _RequestError(403, "origin_required")
                return JSONResponse({}, headers=headers)
            review = request.url.path.endswith("/reports/review")
            session = request.url.path.endswith("/reports/session")
            download = request.path_params.get("report_id")
            if request.method not in ("GET", "POST") or (request.method == "POST" and request.url.path != base):
                raise _RequestError(405, "method_not_allowed")
            if workspace_history and request.method != "GET":
                raise _RequestError(405, "method_not_allowed")
            actor, bound = await run_in_threadpool(authenticate, header(request, "cookie"), scope)
            recovery_actor = actor
            await run_in_threadpool(bound.reports.check_access, actor, scope)
            rate_scope = (
                RateLimitScope.REPORT_GENERATE_ACTOR
                if request.method == "POST"
                else RateLimitScope.EXPORT_ACTOR
                if download
                else RateLimitScope.WORKSPACE_READ_ACTOR
            )
            allowance = await run_in_threadpool(limits.check, rate_scope, subject=actor.actor_id, request_id=request_id)
            if not allowance.allowed:
                return JSONResponse(
                    {"error": {"code": "rate_limited", "request_id": request_id}},
                    429,
                    headers={**headers, "Retry-After": str(allowance.retry_after_seconds)},
                )
            if request.method == "POST":
                if request.url.query:
                    raise ValueError("Unexpected query.")
                content_type = header(request, "content-type")
                native = content_type in {
                    "application/x-www-form-urlencoded",
                    "application/x-www-form-urlencoded; charset=UTF-8",
                }
                if content_type != "application/json" and not native:
                    raise _RequestError(415, "unsupported_media_type")
                length = header(request, "content-length")
                if length is not None and (not length.isdecimal() or int(length) > 8192):
                    raise _RequestError(413, "request_too_large")
                body = bytearray()
                async with asyncio.timeout(5):
                    async for chunk in request.stream():
                        if len(body) + len(chunk) > 8192:
                            raise _RequestError(413, "request_too_large")
                        body.extend(chunk)
                if native:
                    text = body.decode("ascii")
                    if re.search(r"%(?![0-9a-fA-F]{2})", text):
                        raise ValueError("Invalid encoding.")
                    pairs = parse_qsl(
                        text, keep_blank_values=True, strict_parsing=True, errors="strict", max_num_fields=6
                    )
                    fields = _object(pairs)
                    csrf = fields.pop("csrf")
                    command_key = _uuid(fields.pop("request_id"))
                    original_actor = _uuid(fields.pop("actor_id"))
                    if original_actor != actor.actor_id:
                        raise _RequestError(403, "original_author_required")
                else:
                    fields = json.loads(body, object_pairs_hook=_object, parse_constant=_nonfinite)
                    if not isinstance(fields, dict):
                        raise ValueError("Invalid body.")
                    command_key = _uuid(header(request, "idempotency-key") or "")
                    csrf = header(request, "x-csrf-token") or ""
                capability, activation, revision = _selection(fields, native=native)
                sessions.validate_request(
                    actor,
                    method="POST",
                    origin=origin,
                    csrf_token=csrf,
                    sec_fetch_site=header(request, "sec-fetch-site"),
                )
                result = await run_in_threadpool(
                    bound.reports.save,
                    actor,
                    scope,
                    capability=capability,
                    activation_id=activation,
                    activation_revision=revision,
                    request_id=command_key,
                )
                if native:
                    return HTMLResponse(
                        _page(
                            "Report saved",
                            "<p>The exact report is retained.</p>"
                            f'<p><a href="{escape(base)}/{result.report_id}/download">Download HTML report</a> · '
                            f'<a href="{escape(base)}/{result.report_id}/download?format=pdf">'
                            "Download PDF report</a></p>"
                            f'<p><a href="{escape(base)}/review">Report history</a></p>',
                            nonce,
                        ),
                        headers=headers,
                    )
                return JSONResponse(_metadata(result), 200, headers=headers)
            sessions.validate_request(
                actor,
                method="GET",
                origin=origin,
                csrf_token=header(request, "x-csrf-token"),
                sec_fetch_site=header(request, "sec-fetch-site"),
            )
            if session or download:
                if session:
                    if request.url.query:
                        raise ValueError("Unexpected query.")
                    return JSONResponse(
                        {"actor_id": actor.actor_id, "csrf_token": sessions.issue(actor, now=clock()).csrf_token},
                        headers=headers,
                    )
                if (
                    len(request.url.query) > 64
                    or set(request.query_params) - {"format"}
                    or any(len(request.query_params.getlist(k)) != 1 for k in request.query_params)
                ):
                    raise ValueError("Unexpected query.")
                download_format = request.query_params.get("format", "html")
                if download_format not in {"html", "pdf", "json"}:
                    raise ValueError("Select a supported report format.")
                result = await run_in_threadpool(bound.reports.get, actor, scope, _uuid(str(download)))
                if download_format == "pdf":
                    pdf = await run_in_threadpool(
                        build_saved_analysis_pdf,
                        json.loads(result.snapshot_json),
                        snapshot_sha256=result.snapshot_sha256,
                        report_id=result.report_id,
                        created_at=result.created_at.astimezone(UTC).isoformat(),
                    )
                    headers["Content-Disposition"] = f'attachment; filename="pulseiq-report-{result.report_id}.pdf"'
                    return Response(pdf, media_type="application/pdf", headers=headers)
                if download_format == "json":
                    headers["Content-Disposition"] = f'attachment; filename="pulseiq-report-{result.report_id}.json"'
                    return Response(result.snapshot_json, media_type="application/json", headers=headers)
                headers.update(security_headers(security, csp_nonce=result.document_nonce))
                headers["Content-Disposition"] = f'attachment; filename="pulseiq-report-{result.report_id}.html"'
                return HTMLResponse(result.document_html, headers=headers)
            if len(request.url.query) > 512 or any(
                len(request.query_params.getlist(k)) != 1 for k in request.query_params
            ):
                raise ValueError("Invalid history query.")
            selection = dict(request.query_params)
            content = ""
            if review and set(selection) == _FIELDS:
                if workspace_history:
                    raise ValueError("Choose a dataset analysis before retaining a report.")
                capability, activation, revision = _selection(selection, native=True)
                await run_in_threadpool(
                    bound.reports.preview,
                    actor,
                    scope,
                    capability=capability,
                    activation_id=activation,
                    activation_revision=revision,
                )
                content += (
                    f"<h2>Confirm report</h2><p>Activation {escape(activation)}, revision {revision}.</p>"
                    + _form(
                        base, selection, sessions.issue(actor, now=clock()).csrf_token, str(uuid4()), actor.actor_id
                    )
                )
                selection = {}
            if set(selection) - {"after", "limit"}:
                raise ValueError("Unexpected history query.")
            after = _uuid(selection["after"]) if "after" in selection else None
            limit = int(selection.get("limit", "25"))
            values = await run_in_threadpool(
                bound.reports.list_workspace if workspace_history else bound.reports.list,
                actor,
                scope,
                after=after,
                limit=limit,
            )
            next_after = values[-1].report_id if len(values) == limit else None
            if review:
                content += (
                    "<h2>Saved report history</h2><p>Downloads retain the original snapshot "
                    "even after another version is activated.</p><ol>"
                )
                for item in values:
                    item_base = (
                        f"/api/v1/organizations/{scope.organization_id}/workspaces/{scope.workspace_id}"
                        f"/datasets/{item.scope.dataset_id}/reports"
                    )
                    content += (
                        f'<li><a href="{escape(item_base)}/{item.report_id}/download">'
                        f"Report (HTML) · {escape(item.created_at.isoformat())}</a> · "
                        f'<a href="{escape(item_base)}/{item.report_id}/download?format=pdf">PDF</a> · '
                        f'<a href="{escape(item_base)}/{item.report_id}/download?format=json">JSON</a>'
                        f"<p>Activation {item.activation_revision} · snapshot {item.snapshot_sha256[:16]}</p></li>"
                    )
                content += "</ol>" if values else "</ol><p>No reports have been retained for this dataset.</p>"
                if next_after:
                    content += f'<p><a href="?after={next_after}">Next page</a></p>'
                return HTMLResponse(_page("Saved reports", content, nonce), headers=headers)
            return JSONResponse(
                {"reports": [_metadata(item) for item in values], "next_after": next_after}, headers=headers
            )
        except BrowserAuthenticationError:
            status, code = 401, "authentication_required"
        except (RequestIntegrityError, CorsDenied):
            status, code = 403, "request_denied"
        except (SavedReportError, SavedAnalysisError, ActiveAnalysisError, ActivationError) as error:
            code = error.code
            status = _status(code)
        except _RequestError as error:
            status, code = error.status, error.code
        except TimeoutError:
            status, code = 408, "request_timeout"
        except (ValueError, TypeError, KeyError, UnicodeError):
            status, code = 400, "invalid_request"
        except Exception:
            status, code = 503, "service_unavailable"
        headers = {**security_headers(security, csp_nonce=nonce), **cors, "X-Request-ID": request_id}
        if native or request.url.path.endswith("/review"):
            content = (
                '<p role="alert">The report could not be confirmed. '
                "Keep the original request when retrying an uncertain save. "
                "If the selected version changed, return to analysis and review it first.</p>"
                '<p><a href="/auth/sign-in" target="_blank" rel="noopener">Sign in again in another tab</a></p>'
            )
            if native and fields and command_key and csrf:
                if recovery_actor is not None and recovery_actor.actor_id == original_actor:
                    # An object read may cross session expiry. Keep the original
                    # intent even when a fresh CSRF credential cannot be issued.
                    with suppress(BrowserAuthenticationError, ValueError):
                        csrf = sessions.issue(recovery_actor, now=clock()).csrf_token
                content += _form(base, fields, csrf, command_key, original_actor)
            return HTMLResponse(_page("Report unavailable", content, nonce), status_code=status, headers=headers)
        return JSONResponse(
            {
                "error": {
                    "code": code,
                    "request_id": request_id,
                    "message": "Saved report request could not be completed.",
                }
            },
            status,
            headers=headers,
        )

    methods = ["GET", "POST", "OPTIONS", "HEAD", "PUT", "PATCH", "DELETE"]
    return Starlette(
        debug=False,
        routes=[
            Route(path, handle, methods=methods)
            for path in (
                _BASE,
                _BASE + "/session",
                _BASE + "/review",
                _BASE + "/{report_id}/download",
                _WORKSPACE_BASE,
                _WORKSPACE_BASE + "/review",
            )
        ],
    )


def _status(code: str) -> int:
    if code == "session_inactive":
        return 401
    if code in {"permission_required", "membership_required", "mfa_required", "analysis_scope_conflict"}:
        return 403
    if code in {"report_not_found", "active_dataset_not_found", "activation_source_not_found"}:
        return 404
    if code in {"analysis_activation_changed", "analysis_lineage_changed", "report_request_conflict"}:
        return 409
    if code in {
        "report_size_limit",
        "report_source_mismatch",
        "capability_not_activated",
        "active_dataset_ineligible",
        "analysis_source_ineligible",
        "analysis_capability_unsupported",
        "analysis_privacy_restricted",
        "analysis_numeric_range",
    }:
        return 422
    return 503
