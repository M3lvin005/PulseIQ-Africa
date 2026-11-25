"""Protected exact-source saved-outcome commands; resources are host-owned."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import date, datetime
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

from .cases import CaseAction, CaseError, CaseScope, SavedCaseService
from .cases_postgres import PostgresCaseRepository
from .datasets.active_analysis import ActiveAnalysisError, ValidatedAnalysisReader
from .datasets.active_analysis_postgres import PostgresAnalysisContextReader
from .datasets.evidence import ValidationEvidenceService
from .datasets.evidence_postgres import PostgresValidationEvidenceRepository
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
from .saved_outcome_review import saved_outcome_review_html
from .saved_outcomes import OutcomeError, RecordSavedOutcome, SavedOutcomeService, outcome_cohorts
from .saved_outcomes_postgres import PostgresOutcomeSourceReader, PostgresSavedOutcomeRepository

_BASE = "/api/v1/organizations/{organization}/workspaces/{workspace}/cases/{case}/outcomes"


@dataclass(frozen=True, slots=True)
class OutcomeRequestServices:
    sessions: SessionStatusReader
    cases: SavedCaseService
    outcomes: SavedOutcomeService


def postgres_outcome_services(
    pool: ConnectionPool[Connection[TupleRow]], *, storage: DatasetValidationStorage, clock: Callable[[], datetime]
) -> Callable[[AuthenticatedActor, CaseScope], OutcomeRequestServices]:
    def create(actor: AuthenticatedActor, scope: CaseScope) -> OutcomeRequestServices:
        db_scope = DatabaseScope(actor.actor_id, scope.organization_id, scope.workspace_id)
        identity = PostgresIdentityRepository(pool, db_scope)
        authorization = AuthorizationService(identity, identity, clock=clock)
        repository = PostgresCaseRepository(pool, db_scope)
        cases = SavedCaseService(
            repository,
            authorization,
            identity,
            ValidationEvidenceService(PostgresValidationEvidenceRepository(pool, db_scope), authorization),
            clock=clock,
            directory=repository,
        )
        sources = PostgresOutcomeSourceReader(
            pool,
            db_scope,
            ValidatedAnalysisReader(PostgresAnalysisContextReader(pool, db_scope), storage, authorization, clock=clock),
            clock=clock,
        )
        return OutcomeRequestServices(
            identity,
            cases,
            SavedOutcomeService(
                PostgresSavedOutcomeRepository(pool, db_scope), cases, sources, authorization, clock=clock
            ),
        )

    return create


class _RequestError(ValueError):
    def __init__(self, status: int, code: str) -> None:
        self.status, self.code = status, code


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate field.")
        result[key] = value
    return result


def _uuid(value: str) -> str:
    if str(UUID(value)) != value:
        raise ValueError("Canonical UUID required.")
    return value


def _nonfinite(value: str) -> Any:
    raise ValueError("Non-finite JSON is invalid.")


def create_saved_outcome_application(
    *,
    services: Callable[[AuthenticatedActor, CaseScope], OutcomeRequestServices],
    sessions: BrowserSessionCodec,
    limits: RateLimitService,
    security: HttpSecurityPolicy,
    clock: Callable[[], datetime],
) -> Starlette:
    def header(request: Request[Any], key: str) -> str | None:
        values = request.headers.getlist(key)
        if len(values) > 1:
            raise _RequestError(400, "ambiguous_header")
        return values[0] if values else None

    def authenticate(cookie: str | None, scope: CaseScope) -> tuple[AuthenticatedActor, OutcomeRequestServices]:
        actor = sessions.authenticate(cookie, now=clock())
        bound = services(actor, scope)
        return BrowserRequestAuthenticator(sessions, bound.sessions).authenticate(cookie, now=clock()), bound

    def respond(value: object, status: int, request_id: str, cors: dict[str, str]) -> JSONResponse:
        headers = security_headers(security, csp_nonce=create_csp_nonce(), authenticated=True)
        headers.update(cors)
        headers["X-Request-ID"] = request_id

        def encode(value: Any) -> str:
            if isinstance(value, (date, datetime)):
                return value.isoformat()
            raise TypeError("Invalid response value.")

        return JSONResponse(
            json.loads(json.dumps(value, default=encode, allow_nan=False)), status_code=status, headers=headers
        )

    async def handle(request: Request[Any]) -> Response:
        request_id, cors = str(uuid4()), {}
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
            scope = CaseScope(_uuid(request.path_params["organization"]), _uuid(request.path_params["workspace"]))
            case_id = _uuid(request.path_params["case"])
            resource = request.path_params.get("resource")
            if resource not in (None, "session", "review"):
                raise _RequestError(404, "resource_not_found")
            if request.method == "OPTIONS":
                if origin is None:
                    raise _RequestError(403, "origin_required")
                return respond({}, 200, request_id, cors)
            if request.method not in ("GET", "POST") or (request.method == "POST" and resource is not None):
                raise _RequestError(405, "method_not_allowed")
            if request.url.query:
                raise _RequestError(400, "invalid_query")
            actor, bound = await run_in_threadpool(authenticate, header(request, "cookie"), scope)
            sessions.validate_request(
                actor,
                method=request.method,
                origin=origin,
                csrf_token=header(request, "x-csrf-token"),
                sec_fetch_site=header(request, "sec-fetch-site"),
            )
            allowance = await run_in_threadpool(
                limits.check,
                RateLimitScope.CASE_WRITE_ACTOR if request.method == "POST" else RateLimitScope.CASE_READ_ACTOR,
                subject=actor.actor_id,
                request_id=request_id,
            )
            if not allowance.allowed:
                result = respond({"error": {"code": "rate_limited"}}, 429, request_id, cors)
                result.headers["Retry-After"] = str(allowance.retry_after_seconds)
                return result
            case = await run_in_threadpool(bound.cases.get, actor, scope, case_id)
            if request.method == "GET":
                if resource == "session":
                    return respond(
                        {"actor_id": actor.actor_id, "csrf_token": sessions.issue(actor, now=clock()).csrf_token},
                        200,
                        request_id,
                        cors,
                    )
                if resource == "review":
                    nonce = create_csp_nonce()
                    headers = security_headers(security, csp_nonce=nonce, authenticated=True)
                    headers.update(cors)
                    headers["X-Request-ID"] = request_id
                    return HTMLResponse(
                        saved_outcome_review_html(
                            api_base=request.url.path.removesuffix("/review"),
                            actor_id=actor.actor_id,
                            csrf_token=sessions.issue(actor, now=clock()).csrf_token,
                            nonce=nonce,
                        ),
                        headers=headers,
                    )
                values = await run_in_threadpool(bound.outcomes.list, actor, scope, case_id)
                writable = await run_in_threadpool(bound.cases.can, actor, scope, Permission.CASE_ACT)
                analytical = await run_in_threadpool(bound.cases.can, actor, scope, Permission.PORTFOLIO_ANALYZE)
                participated = any(
                    e.actor_id == actor.actor_id and e.action in (CaseAction.NOTE, CaseAction.START, CaseAction.REOPEN)
                    for e in case.events
                )
                return respond(
                    {
                        "case_id": case.case_id,
                        "baseline_run_id": case.validation_run_id,
                        "can_record": writable and analytical and participated,
                        "actions": [
                            {"revision": e.revision, "action": e.action.value, "occurred_at": e.occurred_at}
                            for e in case.events
                            if e.action in (CaseAction.NOTE, CaseAction.START, CaseAction.RESOLVE)
                        ],
                        "observations": [asdict(value) for value in values],
                        "cohorts": outcome_cohorts(values),
                    },
                    200,
                    request_id,
                    cors,
                )
            if header(request, "content-type") != "application/json":
                raise _RequestError(415, "json_required")
            key = _uuid(header(request, "idempotency-key") or "")
            content_length = header(request, "content-length")
            if content_length is not None and (not content_length.isdecimal() or int(content_length) > 8192):
                raise _RequestError(413, "request_too_large")
            body = bytearray()
            async with asyncio.timeout(5):
                async for chunk in request.stream():
                    if len(body) + len(chunk) > 8192:
                        raise _RequestError(413, "request_too_large")
                    body.extend(chunk)
            payload = json.loads(body, object_pairs_hook=_unique_object, parse_constant=_nonfinite)
            fields = {
                "action_revision",
                "follow_up_run_id",
                "transaction_id",
                "observed_on",
                "minimum_follow_up_days",
                "definition",
                "reason",
                "comparability_confirmed",
            }
            if (
                not isinstance(payload, dict)
                or set(payload) != fields
                or any(
                    not isinstance(payload[k], str)
                    for k in ("follow_up_run_id", "transaction_id", "observed_on", "definition", "reason")
                )
                or type(payload["action_revision"]) is not int
                or type(payload["minimum_follow_up_days"]) is not int
                or type(payload["comparability_confirmed"]) is not bool
                or re.fullmatch(r"\d{4}-\d{2}-\d{2}", payload["observed_on"]) is None
            ):
                raise ValueError("Invalid outcome body.")
            command = RecordSavedOutcome(
                actor,
                scope,
                case_id,
                payload["action_revision"],
                _uuid(payload["follow_up_run_id"]),
                payload["transaction_id"],
                date.fromisoformat(payload["observed_on"]),
                payload["minimum_follow_up_days"],
                payload["definition"],
                payload["reason"],
                payload["comparability_confirmed"],
                key,
            )
            value = await run_in_threadpool(bound.outcomes.record, command)
            return respond(asdict(value), 200, request_id, cors)
        except BrowserAuthenticationError:
            status, code = 401, "authentication_required"
        except (RequestIntegrityError, CorsDenied):
            status, code = 403, "request_denied"
        except (OutcomeError, CaseError, ActiveAnalysisError) as exc:
            code = exc.code
            status = 403 if "denied" in code or "participation" in code else 409 if "conflict" in code else 422
        except _RequestError as exc:
            status, code = exc.status, exc.code
        except (ValueError, TypeError, UnicodeError):
            status, code = 400, "invalid_request"
        except TimeoutError:
            status, code = 408, "request_timeout"
        except Exception:
            status, code = 503, "service_unavailable"
        return respond(
            {
                "error": {
                    "code": code,
                    "message": "Outcome unavailable or request could not be completed.",
                    "recovery_action": "Verify source access, unique identifiers, target and follow-up window.",
                    "request_id": request_id,
                }
            },
            status,
            request_id,
            cors,
        )

    methods = ["GET", "POST", "OPTIONS", "PUT", "PATCH", "DELETE", "HEAD"]
    return Starlette(
        debug=False,
        routes=[Route(_BASE, handle, methods=methods), Route(_BASE + "/{resource}", handle, methods=methods)],
    )
