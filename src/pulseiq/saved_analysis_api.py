"""Protected aggregate-only saved analysis, review and exact-source downloads."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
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

from .datasets.activation_postgres import PostgresActivationRepository
from .datasets.activation_service import ActivationError, ActivationScope, DatasetActivationService
from .datasets.active_analysis import ActiveAnalysisError, ActiveAnalysisService
from .datasets.active_analysis_postgres import PostgresAnalysisContextReader
from .datasets.contracts import DatasetCapability
from .datasets.validation import DatasetValidationStorage
from .http_security import CorsDenied, HttpSecurityPolicy, cors_headers, create_csp_nonce, security_headers
from .identity import AuthenticatedActor, AuthorizationService, Permission, PostgresIdentityRepository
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
from .saved_analysis import SavedAnalysisError, SavedAnalysisService, snapshot_json
from .saved_analysis_view import saved_analysis_access_html, saved_analysis_html

_BASE = "/api/v1/organizations/{organization}/workspaces/{workspace}/datasets/{dataset}/analysis"
_PATH = re.compile(
    r"^/api/v1/organizations/([^/]+)/workspaces/([^/]+)/datasets/([^/]+)/analysis/(snapshot|review|report)$"
)


@dataclass(frozen=True, slots=True)
class SavedAnalysisRequestServices:
    sessions: SessionStatusReader
    analysis: SavedAnalysisService


def postgres_saved_analysis_services(
    pool: ConnectionPool[Connection[TupleRow]], storage: DatasetValidationStorage, *, clock: Callable[[], datetime]
) -> Callable[[AuthenticatedActor, ActivationScope], SavedAnalysisRequestServices]:
    """Storage must be supplied by the opted-in host, never inferred from environment."""

    def create(actor: AuthenticatedActor, scope: ActivationScope) -> SavedAnalysisRequestServices:
        database_scope = DatabaseScope(actor.actor_id, scope.organization_id, scope.workspace_id)
        identity = PostgresIdentityRepository(pool, database_scope)
        authorization = AuthorizationService(identity, identity, clock=clock)
        activation = DatasetActivationService(
            PostgresActivationRepository(pool, database_scope), authorization, clock=clock
        )
        sources = ActiveAnalysisService(
            activation, PostgresAnalysisContextReader(pool, database_scope), storage, authorization, clock=clock
        )
        return SavedAnalysisRequestServices(identity, SavedAnalysisService(sources, clock=clock))

    return create


class _RequestError(Exception):
    def __init__(self, status: int, code: str) -> None:
        self.status, self.code = status, code


def _uuid(value: str) -> str:
    if str(UUID(value)) != value:
        raise ValueError("Canonical UUID required.")
    return value


def create_saved_analysis_application(
    *,
    services: Callable[[AuthenticatedActor, ActivationScope], SavedAnalysisRequestServices],
    sessions: BrowserSessionCodec,
    limits: RateLimitService,
    security: HttpSecurityPolicy,
    clock: Callable[[], datetime],
    reports_enabled: bool = False,
) -> Starlette:
    def header(request: Request[Any], name: str) -> str | None:
        values = request.headers.getlist(name)
        if len(values) > 1:
            raise _RequestError(400, "ambiguous_header")
        return values[0] if values else None

    def authenticate(
        cookie: str | None, scope: ActivationScope
    ) -> tuple[AuthenticatedActor, SavedAnalysisRequestServices]:
        actor = sessions.authenticate(cookie, now=clock())
        bound = services(actor, scope)
        actor = BrowserRequestAuthenticator(sessions, bound.sessions).authenticate(cookie, now=clock())
        return actor, bound

    async def handle(request: Request[Any]) -> Response:
        request_id, nonce = str(uuid4()), create_csp_nonce()
        cors: dict[str, str] = {}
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
            match = _PATH.fullmatch(request.url.path)
            if match is None:
                raise _RequestError(404, "resource_not_found")
            organization, workspace, dataset, resource = match.groups()
            scope = ActivationScope(_uuid(organization), _uuid(workspace), _uuid(dataset))
            headers = {
                **security_headers(security, csp_nonce=nonce, authenticated=True),
                **cors,
                "X-Request-ID": request_id,
            }
            if request.method == "OPTIONS":
                if origin is None:
                    raise _RequestError(403, "origin_required")
                return JSONResponse({}, headers=headers)
            if request.method != "GET":
                raise _RequestError(405, "method_not_allowed")
            actor, bound = await run_in_threadpool(authenticate, header(request, "cookie"), scope)
            sessions.validate_request(
                actor,
                method="GET",
                origin=origin,
                csrf_token=header(request, "x-csrf-token"),
                sec_fetch_site=header(request, "sec-fetch-site"),
            )
            allowance = await run_in_threadpool(
                limits.check,
                RateLimitScope.REPORT_GENERATE_ACTOR if resource == "report" else RateLimitScope.WORKSPACE_READ_ACTOR,
                subject=actor.actor_id,
                request_id=request_id,
            )
            if not allowance.allowed:
                headers["Retry-After"] = str(allowance.retry_after_seconds)
                return JSONResponse(
                    {"error": {"code": "rate_limited", "request_id": request_id}}, status_code=429, headers=headers
                )
            expected = {"capability", "activation", "revision"} if resource == "report" else {"capability"}
            if resource == "report" and "format" in request.query_params:
                expected.add("format")
                if request.query_params["format"] not in {"json", "pdf"}:
                    raise ValueError("Select a supported report format.")
            if (
                len(request.url.query) > 512
                or set(request.query_params) != expected
                or any(len(request.query_params.getlist(key)) != 1 for key in expected)
            ):
                raise ValueError("Select an exact analysis request.")
            capability = DatasetCapability(request.query_params["capability"])
            activation_id: str | None = None
            revision: int | None = None
            if resource == "report":
                activation_id = _uuid(request.query_params["activation"])
                revision_value = request.query_params["revision"]
                if re.fullmatch(r"[1-9][0-9]{0,18}", revision_value) is None:
                    raise ValueError("Select an activation revision.")
                revision = int(revision_value)
            snapshot = await run_in_threadpool(
                bound.analysis.snapshot,
                actor,
                scope,
                capability=capability,
                permission=Permission.REPORT_GENERATE if resource == "report" else Permission.PORTFOLIO_ANALYZE,
                expected_activation=activation_id,
                expected_revision=revision,
            )
            if resource == "snapshot" or request.query_params.get("format") == "json":
                payload = json.loads(snapshot_json(snapshot))
                if resource == "report":
                    headers["Content-Disposition"] = (
                        f'attachment; filename="pulseiq-analysis-{snapshot.snapshot_sha256[:16]}.json"'
                    )
                return JSONResponse({**payload, "snapshot_sha256": snapshot.snapshot_sha256}, headers=headers)
            if resource == "report" and request.query_params.get("format") == "pdf":
                payload = json.loads(snapshot_json(snapshot))
                pdf = await run_in_threadpool(
                    build_saved_analysis_pdf, payload, snapshot_sha256=snapshot.snapshot_sha256
                )
                headers["Content-Disposition"] = (
                    f'attachment; filename="pulseiq-analysis-{snapshot.snapshot_sha256[:16]}.pdf"'
                )
                return Response(pdf, media_type="application/pdf", headers=headers)
            document = saved_analysis_html(
                snapshot,
                api_base=request.url.path.rsplit("/", 1)[0],
                nonce=nonce,
                report=resource == "report",
                reports_enabled=reports_enabled,
            )
            if resource == "report":
                headers["Content-Disposition"] = (
                    f'attachment; filename="pulseiq-analysis-{snapshot.snapshot_sha256[:16]}.html"'
                )
            return HTMLResponse(document, headers=headers)
        except BrowserAuthenticationError:
            status, code = 401, "authentication_required"
        except (RequestIntegrityError, CorsDenied):
            status, code = 403, "request_denied"
        except (ActivationError, ActiveAnalysisError, SavedAnalysisError) as error:
            status, code = _domain_error(error.code)
        except _RequestError as error:
            status, code = error.status, error.code
        except (ValueError, TypeError, UnicodeError):
            status, code = 400, "invalid_request"
        except Exception:
            status, code = 503, "service_unavailable"
        headers = {
            **security_headers(security, csp_nonce=nonce, authenticated=True),
            **cors,
            "X-Request-ID": request_id,
        }
        if request.url.path.endswith(("/review", "/report")):
            return HTMLResponse(
                saved_analysis_access_html(status=status, nonce=nonce), status_code=status, headers=headers
            )
        return JSONResponse(
            {
                "error": {
                    "code": code,
                    "message": "Saved portfolio analysis could not be opened.",
                    "recovery_action": "Refresh access and choose an eligible active source.",
                    "request_id": request_id,
                }
            },
            status_code=status,
            headers=headers,
        )

    return Starlette(
        debug=False,
        routes=[
            Route(_BASE + "/{resource}", handle, methods=["GET", "OPTIONS", "POST", "PUT", "PATCH", "DELETE", "HEAD"])
        ],
    )


def _domain_error(code: str) -> tuple[int, str]:
    if code == "session_inactive":
        return 401, "authentication_required"
    if code in {
        "membership_required",
        "permission_required",
        "mfa_required",
        "activation_access_denied",
        "analysis_scope_conflict",
    }:
        return 403, "permission_required"
    if code in {"active_dataset_not_found", "activation_source_not_found"}:
        return 404, "evidence_not_found"
    if code in {"analysis_activation_changed", "analysis_lineage_changed", "active_lineage_conflict"}:
        return 409, "analysis_source_changed"
    if code in {
        "capability_not_activated",
        "active_dataset_ineligible",
        "analysis_source_ineligible",
        "analysis_capability_unsupported",
        "analysis_privacy_restricted",
        "analysis_numeric_range",
    }:
        return 422, code
    return 503, "service_unavailable"
