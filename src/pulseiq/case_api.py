"""Protected saved-case HTTP boundary; production resources are host-owned."""

from __future__ import annotations

import asyncio
import hashlib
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

from .cases import (
    CaseAction,
    CaseDisposition,
    CaseError,
    CaseFilters,
    CaseScope,
    ChangeSavedCase,
    CreateSavedCase,
    SavedCase,
    SavedCaseService,
    case_json,
)
from .cases_postgres import PostgresCaseRepository
from .datasets import PostgresValidationEvidenceRepository, ValidationEvidenceError, ValidationEvidenceService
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
from .quality_api import EvidenceCursorCodec
from .rate_limit import RateLimitScope, RateLimitService

_PATH = re.compile(
    r"^/api/v1/organizations/([^/]+)/workspaces/([^/]+)/cases"
    r"(?:/(assignees|session|review|[^/]+)(?:/(events|review))?)?$"
)


@dataclass(frozen=True, slots=True)
class CaseRequestServices:
    sessions: SessionStatusReader
    cases: SavedCaseService


def postgres_case_services(
    pool: ConnectionPool[Connection[TupleRow]], *, clock: Callable[[], datetime]
) -> Callable[[AuthenticatedActor, CaseScope], CaseRequestServices]:
    def create(actor: AuthenticatedActor, scope: CaseScope) -> CaseRequestServices:
        database_scope = DatabaseScope(actor.actor_id, scope.organization_id, scope.workspace_id)
        identity = PostgresIdentityRepository(pool, database_scope)
        authorization = AuthorizationService(identity, identity, clock=clock)
        repository = PostgresCaseRepository(pool, database_scope)
        return CaseRequestServices(
            identity,
            SavedCaseService(
                repository,
                authorization,
                identity,
                ValidationEvidenceService(PostgresValidationEvidenceRepository(pool, database_scope), authorization),
                clock=clock,
                directory=repository,
                search_directory=repository,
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


def _uuid(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("Identifier must be text.")
    return str(UUID(value))


def _day(value: Any) -> date | None:
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("Date must be YYYY-MM-DD.")
    return date.fromisoformat(value)


def create_case_application(
    *,
    services: Callable[[AuthenticatedActor, CaseScope], CaseRequestServices],
    sessions: BrowserSessionCodec,
    cursors: EvidenceCursorCodec,
    limits: RateLimitService,
    security: HttpSecurityPolicy,
    clock: Callable[[], datetime],
    outcomes_enabled: bool = False,
) -> Starlette:
    def header(request: Request[Any], name: str) -> str | None:
        values = request.headers.getlist(name)
        if len(values) > 1:
            raise _RequestError(400, "ambiguous_header")
        return values[0] if values else None

    def authenticate(cookie: str | None, scope: CaseScope) -> tuple[AuthenticatedActor, CaseRequestServices]:
        actor = sessions.authenticate(cookie, now=clock())
        bound = services(actor, scope)
        return BrowserRequestAuthenticator(sessions, bound.sessions).authenticate(cookie, now=clock()), bound

    def respond(content: Any, status: int, request_id: str, cors: dict[str, str]) -> JSONResponse:
        headers = security_headers(security, csp_nonce=create_csp_nonce(), authenticated=True)
        headers.update(cors)
        headers["X-Request-ID"] = request_id
        return JSONResponse(json.loads(case_json(content)), status_code=status, headers=headers)

    async def detail(
        bound: CaseRequestServices, actor: AuthenticatedActor, scope: CaseScope, identifier: str
    ) -> tuple[SavedCase, dict[str, Any]]:
        case = await run_in_threadpool(bound.cases.get, actor, scope, identifier)
        actions = await run_in_threadpool(bound.cases.actions, actor, case)
        labels = await run_in_threadpool(bound.cases.labels, actor, case)
        content = asdict(case)
        content.pop("events")
        content["current"] = asdict(case.current)
        view_source = await run_in_threadpool(bound.cases.can, actor, scope, Permission.DATASET_VIEW)
        return case, {
            "case": content,
            "actions": [action.value for action in actions],
            "member_labels": labels,
            "can_view_source": view_source,
        }

    async def handle(request: Request[Any]) -> Response:
        request_id = str(uuid4())
        cors: dict[str, str] = {}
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
            org, workspace, selection, resource = match.groups()
            scope = CaseScope(_uuid(org), _uuid(workspace))
            if selection in {"assignees", "session", "review"} and resource is not None:
                raise _RequestError(404, "resource_not_found")
            identifier = _uuid(selection) if selection not in {None, "assignees", "session", "review"} else None
            if request.method == "OPTIONS":
                if origin is None:
                    raise _RequestError(403, "origin_required")
                return respond({}, 200, request_id, cors)
            mutation = request.method == "POST"
            if request.method not in {"GET", "POST"} or (
                mutation and not (selection is None or (identifier is not None and resource == "events"))
            ):
                raise _RequestError(405, "method_not_allowed")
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
                RateLimitScope.CASE_WRITE_ACTOR if mutation else RateLimitScope.CASE_READ_ACTOR,
                subject=actor.actor_id,
                request_id=request_id,
            )
            if not allowance.allowed:
                response = respond({"error": {"code": "rate_limited", "request_id": request_id}}, 429, request_id, cors)
                response.headers["Retry-After"] = str(allowance.retry_after_seconds)
                return response
            if not await run_in_threadpool(bound.cases.can, actor, scope, Permission.CASE_VIEW):
                raise CaseError("case_access_denied")
            if selection == "session":
                if request.query_params:
                    raise ValueError("Session query is unsupported.")
                return respond(
                    {"actor_id": actor.actor_id, "csrf_token": sessions.issue(actor, now=clock()).csrf_token},
                    200,
                    request_id,
                    cors,
                )
            if mutation:
                if request.query_params:
                    raise ValueError("Mutation query not supported.")
                if (header(request, "content-type") or "").split(";", 1)[0].strip().lower() != "application/json":
                    raise _RequestError(415, "json_required")
                key = _uuid(header(request, "idempotency-key"))
                length = header(request, "content-length")
                if length is not None and (not length.isascii() or not length.isdigit()):
                    raise ValueError("Invalid length.")
                if length is not None and int(length) > 8192:
                    raise _RequestError(413, "request_too_large")
                body = bytearray()
                async with asyncio.timeout(5):
                    async for chunk in request.stream():
                        if len(body) + len(chunk) > 8192:
                            raise _RequestError(413, "request_too_large")
                        body.extend(chunk)
                payload = json.loads(
                    body.decode("utf-8"),
                    object_pairs_hook=_object,
                    parse_constant=lambda value: (_ for _ in ()).throw(ValueError("Invalid number.")),
                )
                if not isinstance(payload, dict) or not isinstance(payload.get("reason"), str):
                    raise ValueError("Invalid case body.")
                owner = _uuid(payload["owner_actor_id"]) if payload.get("owner_actor_id") is not None else None
                due = _day(payload.get("due_date"))
                if identifier is None:
                    if (
                        not {"validation_run_id", "issue_ordinal", "reason"}.issubset(payload)
                        or set(payload) - {"validation_run_id", "issue_ordinal", "reason", "owner_actor_id", "due_date"}
                        or type(payload["issue_ordinal"]) is not int
                    ):
                        raise ValueError("Invalid creation fields.")
                    case = await run_in_threadpool(
                        bound.cases.create,
                        CreateSavedCase(
                            actor,
                            scope,
                            _uuid(payload["validation_run_id"]),
                            payload["issue_ordinal"],
                            payload["reason"],
                            key,
                            owner,
                            due,
                        ),
                    )
                else:
                    if (
                        not {"expected_revision", "action", "reason"}.issubset(payload)
                        or set(payload)
                        - {"expected_revision", "action", "reason", "owner_actor_id", "due_date", "disposition"}
                        or type(payload["expected_revision"]) is not int
                    ):
                        raise ValueError("Invalid action fields.")
                    disposition = (
                        CaseDisposition(payload["disposition"]) if payload.get("disposition") is not None else None
                    )
                    case = await run_in_threadpool(
                        bound.cases.change,
                        ChangeSavedCase(
                            actor,
                            scope,
                            identifier,
                            payload["expected_revision"],
                            CaseAction(payload["action"]),
                            payload["reason"],
                            key,
                            owner,
                            due,
                            disposition,
                        ),
                    )
                # The returned revision is the original committed response on replay.
                return respond({"case_id": case.case_id, "revision": case.current.revision}, 200, request_id, cors)
            if selection == "review" or resource == "review":
                from .case_review import case_review_html

                source = None
                if identifier is None and request.query_params:
                    if set(request.query_params) != {"run", "issue"} or any(
                        len(request.query_params.getlist(k)) != 1 for k in request.query_params
                    ):
                        raise ValueError("Invalid source query.")
                    if not await run_in_threadpool(bound.cases.can, actor, scope, Permission.CASE_CREATE):
                        raise CaseError("case_access_denied")
                    ordinal = int(request.query_params["issue"])
                    if not 1 <= ordinal <= 1000:
                        raise ValueError("Invalid issue.")
                    source = await run_in_threadpool(
                        bound.cases.source_summary, actor, scope, _uuid(request.query_params["run"]), ordinal
                    )
                elif request.query_params:
                    raise ValueError("Unexpected query.")
                if identifier is not None:
                    await run_in_threadpool(bound.cases.get, actor, scope, identifier)
                nonce = create_csp_nonce()
                headers = security_headers(security, csp_nonce=nonce, authenticated=True)
                headers.update(cors)
                headers["X-Request-ID"] = request_id
                return HTMLResponse(
                    case_review_html(
                        api_base=f"/api/v1/organizations/{scope.organization_id}/workspaces/{scope.workspace_id}/cases",
                        case_id=identifier,
                        source=source,
                        csrf=sessions.issue(actor, now=clock()).csrf_token,
                        actor_id=actor.actor_id,
                        nonce=nonce,
                        outcomes_enabled=outcomes_enabled,
                    ),
                    headers=headers,
                )
            filter_keys = {"q", "owner", "status", "due"} if selection is None else set()
            if any(
                key not in {"cursor", "limit"} | filter_keys or len(request.query_params.getlist(key)) != 1
                for key in request.query_params
            ):
                raise ValueError("Invalid page query.")
            limit = int(request.query_params.get("limit", "25"))
            if not 1 <= limit <= 50:
                raise ValueError("Invalid page limit.")
            binding = f"{actor.actor_id}:{scope.organization_id}:{scope.workspace_id}:cases:{selection}:{resource}"
            filters = CaseFilters(
                request.query_params.get("q", "").strip(),
                request.query_params.get("owner", "all"),
                request.query_params.get("status", "all"),
                request.query_params.get("due", "all"),
            )
            filtered = bool(filter_keys.intersection(request.query_params))
            if filtered:
                binding += ":" + hashlib.sha256(case_json(asdict(filters)).encode()).hexdigest()
            cursor = request.query_params.get("cursor")
            position = cursors.decode(cursor, binding=binding) if cursor else None
            if identifier is not None:
                case, content = await detail(bound, actor, scope, identifier)
                if resource is None:
                    if request.query_params:
                        raise ValueError("Case metadata is not paginated.")
                    return respond(content, 200, request_id, cors)
                if position is not None and (not isinstance(position, int) or not 0 <= position <= 2000):
                    raise ValueError("Invalid history cursor.")
                history_after = position if isinstance(position, int) else 0
                events = case.events[history_after : history_after + limit]
                continuation = events[-1].revision if events and events[-1].revision < case.current.revision else None
                return respond(
                    {
                        "items": [asdict(event) for event in events],
                        "next_cursor": cursors.encode(continuation, binding=binding)
                        if continuation is not None
                        else None,
                    },
                    200,
                    request_id,
                    cors,
                )
            if position is not None and not isinstance(position, str):
                raise ValueError("Invalid directory cursor.")
            if selection == "assignees":
                assignees = await run_in_threadpool(bound.cases.assignees, actor, scope, after=position, limit=limit)
                next_position = assignees[-1].actor_id if len(assignees) == limit else None
                items = [asdict(entry) for entry in assignees]
            else:
                if filtered:
                    case_entries = await run_in_threadpool(
                        bound.cases.search_cases, actor, scope, filters=filters, after=position, limit=limit
                    )
                else:
                    case_entries = await run_in_threadpool(
                        bound.cases.list_cases, actor, scope, after=position, limit=limit
                    )
                next_position = (
                    f"{case_entries[-1].created_at.isoformat()}|{case_entries[-1].case_id}"
                    if len(case_entries) == limit
                    else None
                )
                items = [asdict(entry) for entry in case_entries]
            return respond(
                {
                    "items": items,
                    "next_cursor": cursors.encode(next_position, binding=binding) if next_position else None,
                },
                200,
                request_id,
                cors,
            )
        except _RequestError as error:
            status, code = error.status, error.code
        except BrowserAuthenticationError:
            status, code = 401, "authentication_required"
        except (RequestIntegrityError, CorsDenied):
            status, code = 403, "request_denied"
        except CaseError as error:
            code = error.code
            status = (
                403
                if code == "case_access_denied"
                else 404
                if code in {"case_not_found", "case_issue_not_found"}
                else (
                    409
                    if code in {"case_request_conflict", "case_revision_conflict"}
                    else 503
                    if code in {"case_service_unavailable", "invalid_case_page", "invalid_case_history"}
                    else 422
                )
            )
        except ValidationEvidenceError:
            status, code = 404, "case_issue_not_found"
        except TimeoutError:
            status, code = 408, "request_timeout"
        except (ValueError, TypeError, UnicodeError):
            status, code = 400, "invalid_request"
        except Exception:
            status, code = 503, "service_unavailable"
        if request.method == "GET" and request.url.path.endswith("/review"):
            from .case_review import case_access_html

            nonce = create_csp_nonce()
            headers = security_headers(security, csp_nonce=nonce, authenticated=True)
            headers.update(cors)
            headers["X-Request-ID"] = request_id
            return HTMLResponse(case_access_html(status=status, nonce=nonce), status_code=status, headers=headers)
        return respond(
            {
                "error": {
                    "code": code,
                    "message": "Saved case request could not be completed.",
                    "recovery_action": "Review access and fields. Retry uncertain writes with the same key.",
                    "request_id": request_id,
                }
            },
            status,
            request_id,
            cors,
        )

    return Starlette(
        debug=False,
        routes=[
            Route(
                "/api/v1/organizations/{org}/workspaces/{workspace}/cases",
                handle,
                methods=["GET", "POST", "HEAD", "OPTIONS", "PUT", "PATCH", "DELETE"],
            ),
            Route(
                "/api/v1/organizations/{org}/workspaces/{workspace}/cases/{rest:path}",
                handle,
                methods=["GET", "POST", "HEAD", "OPTIONS", "PUT", "PATCH", "DELETE"],
            ),
        ],
    )
