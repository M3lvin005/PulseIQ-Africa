"""Protected optional-workspace activation preview, command and current reads."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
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

from .activation_review import activation_access_html, activation_review_html
from .datasets.activation_postgres import PostgresActivationRepository
from .datasets.activation_service import ActivateDataset, ActivationError, ActivationScope, DatasetActivationService
from .datasets.contracts import DatasetCapability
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

_BASE = "/api/v1/organizations/{organization}/workspaces/{workspace}/datasets/{dataset}/activation"
_PATH = re.compile(
    r"^/api/v1/organizations/([^/]+)/workspaces/([^/]+)/datasets/([^/]+)/activation(?:/(preview|current|review|session))?$"
)


@dataclass(frozen=True, slots=True)
class ActivationRequestServices:
    sessions: SessionStatusReader
    activation: DatasetActivationService


def postgres_activation_services(
    pool: ConnectionPool[Connection[TupleRow]], *, clock: Callable[[], datetime]
) -> Callable[[AuthenticatedActor, ActivationScope], ActivationRequestServices]:
    def create(actor: AuthenticatedActor, scope: ActivationScope) -> ActivationRequestServices:
        database_scope = DatabaseScope(actor.actor_id, scope.organization_id, scope.workspace_id)
        identity = PostgresIdentityRepository(pool, database_scope)
        return ActivationRequestServices(
            identity,
            DatasetActivationService(
                PostgresActivationRepository(pool, database_scope),
                AuthorizationService(identity, identity, clock=clock),
                clock=clock,
            ),
        )

    return create


class _RequestError(Exception):
    def __init__(self, status: int, code: str) -> None:
        self.status, self.code = status, code


def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate field.")
        result[key] = value
    return result


def _reject_constant(value: str) -> Any:
    raise ValueError("Non-finite JSON is invalid.")


def _uuid(value: str) -> str:
    if str(UUID(value)) != value:
        raise ValueError("Canonical UUID required.")
    return value


def create_activation_application(
    *,
    services: Callable[[AuthenticatedActor, ActivationScope], ActivationRequestServices],
    sessions: BrowserSessionCodec,
    limits: RateLimitService,
    security: HttpSecurityPolicy,
    clock: Callable[[], datetime],
) -> Starlette:
    """No pool ownership, default credentials or automatic storage consent."""

    def header(request: Request[Any], name: str) -> str | None:
        values = request.headers.getlist(name)
        if len(values) > 1:
            raise _RequestError(400, "ambiguous_header")
        return values[0] if values else None

    def authenticate(
        cookie: str | None, scope: ActivationScope
    ) -> tuple[AuthenticatedActor, ActivationRequestServices]:
        actor = sessions.authenticate(cookie, now=clock())
        bound = services(actor, scope)
        actor = BrowserRequestAuthenticator(sessions, bound.sessions).authenticate(cookie, now=clock())
        return actor, bound

    def respond(content: Any, status: int, request_id: str, cors: dict[str, str]) -> JSONResponse:
        headers = security_headers(security, csp_nonce=create_csp_nonce(), authenticated=True)
        headers.update(cors)
        headers["X-Request-ID"] = request_id

        def encode(value: Any) -> str:
            if isinstance(value, datetime):
                return value.astimezone(UTC).isoformat()
            raise TypeError("Unsupported response value.")

        return JSONResponse(
            json.loads(json.dumps(content, default=encode, allow_nan=False)), status_code=status, headers=headers
        )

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
            org, workspace, dataset, resource = match.groups()
            scope = ActivationScope(_uuid(org), _uuid(workspace), _uuid(dataset))
            if request.method == "OPTIONS":
                if origin is None:
                    raise _RequestError(403, "origin_required")
                return respond({}, 200, request_id, cors)
            if (
                (request.method == "GET" and resource not in {"preview", "current", "review", "session"})
                or (request.method == "POST" and resource is not None)
                or request.method not in {"GET", "POST"}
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
            limit_scope = (
                RateLimitScope.ACTIVATION_WRITE_ACTOR
                if request.method == "POST"
                else RateLimitScope.ACTIVATION_READ_ACTOR
            )
            allowance = await run_in_threadpool(
                limits.check, limit_scope, subject=actor.actor_id, request_id=request_id
            )
            if not allowance.allowed:
                response = respond({"error": {"code": "rate_limited", "request_id": request_id}}, 429, request_id, cors)
                response.headers["Retry-After"] = str(allowance.retry_after_seconds)
                return response
            if request.method == "GET":
                if len(request.url.query) > 2048:
                    raise ValueError("Query is too large.")
                if resource == "session":
                    if request.query_params:
                        raise ValueError("Session refresh takes no query parameters.")
                    await run_in_threadpool(bound.activation.check_access, actor, scope)
                    return respond(
                        {"actor_id": actor.actor_id, "csrf": sessions.issue(actor, now=clock()).csrf_token},
                        200,
                        request_id,
                        cors,
                    )
                if resource == "review":
                    if set(request.query_params) != {"run"} or len(request.query_params.getlist("run")) != 1:
                        raise ValueError("Select exactly one validation run.")
                    run_id = _uuid(request.query_params["run"])
                    await run_in_threadpool(
                        bound.activation.preview,
                        actor,
                        scope,
                        validation_run_id=run_id,
                        capabilities=(DatasetCapability.TRANSACTION_ANALYTICS,),
                    )
                    nonce = create_csp_nonce()
                    headers = security_headers(security, csp_nonce=nonce, authenticated=True)
                    headers.update(cors)
                    headers["X-Request-ID"] = request_id
                    return HTMLResponse(
                        activation_review_html(
                            api_base=request.url.path.removesuffix("/review"),
                            run_id=run_id,
                            actor_id=actor.actor_id,
                            nonce=nonce,
                        ),
                        headers=headers,
                    )
                allowed = {"run", "capability"} if resource == "preview" else {"capability"}
                if set(request.query_params) != allowed or len(request.query_params.getlist("run")) > 1:
                    raise ValueError("Invalid query.")
                values = request.query_params.getlist("capability")
                if not 1 <= len(values) <= 5 or len(values) != len(set(values)):
                    raise ValueError("Invalid capabilities.")
                capabilities = tuple(DatasetCapability(value) for value in values)
                if resource == "preview":
                    preview = await run_in_threadpool(
                        bound.activation.preview,
                        actor,
                        scope,
                        validation_run_id=_uuid(request.query_params["run"]),
                        capabilities=capabilities,
                    )
                    return respond(
                        {**asdict(preview), "expected_revision": preview.expected_revision}, 200, request_id, cors
                    )
                else:
                    if len(capabilities) != 1 or capabilities[0] is DatasetCapability.QUALITY_REVIEW:
                        raise ValueError("Select one analytical capability.")
                    active = await run_in_threadpool(bound.activation.active, actor, scope, capability=capabilities[0])
                return respond(asdict(active), 200, request_id, cors)
            if request.query_params:
                raise ValueError("Mutation query parameters are invalid.")
            if (header(request, "content-type") or "").split(";", 1)[0].strip().lower() != "application/json":
                raise _RequestError(415, "json_required")
            key = _uuid(header(request, "idempotency-key") or "")
            body = bytearray()
            async with asyncio.timeout(5):
                async for chunk in request.stream():
                    if len(body) + len(chunk) > 8192:
                        raise _RequestError(413, "request_too_large")
                    body.extend(chunk)
            payload = json.loads(body, object_pairs_hook=_object, parse_constant=_reject_constant)
            fields = {
                "validation_run_id",
                "dataset_version_id",
                "mapping_version_id",
                "artifact_sha256",
                "schema_fingerprint",
                "capabilities",
                "expected_revision",
                "reason",
            }
            if (
                not isinstance(payload, dict)
                or set(payload) != fields
                or any(not isinstance(payload[key], str) for key in fields - {"capabilities", "expected_revision"})
                or not isinstance(payload["capabilities"], list)
                or not 1 <= len(payload["capabilities"]) <= 5
                or any(not isinstance(value, str) for value in payload["capabilities"])
            ):
                raise ValueError("Invalid activation body.")
            command = ActivateDataset(
                actor=actor,
                scope=scope,
                validation_run_id=payload["validation_run_id"],
                dataset_version_id=payload["dataset_version_id"],
                mapping_version_id=payload["mapping_version_id"],
                artifact_sha256=payload["artifact_sha256"],
                schema_fingerprint=payload["schema_fingerprint"],
                capabilities=tuple(DatasetCapability(value) for value in payload["capabilities"]),
                expected_revision=payload["expected_revision"],
                request_id=key,
                reason=payload["reason"],
            )
            result = await run_in_threadpool(bound.activation.activate, command)
            return respond(asdict(result), 200 if result.replayed else 201, request_id, cors)
        except BrowserAuthenticationError:
            status, code = 401, "authentication_required"
        except (RequestIntegrityError, CorsDenied):
            status, code = 403, "request_denied"
        except ActivationError as exc:
            status, code = _domain_error(exc.code)
        except _RequestError as exc:
            status, code = exc.status, exc.code
        except (ValueError, TypeError, UnicodeError):
            status, code = 400, "invalid_request"
        except TimeoutError:
            status, code = 408, "request_timeout"
        except Exception:
            status, code = 503, "service_unavailable"
        if request.url.path.endswith("/review"):
            nonce = create_csp_nonce()
            headers = security_headers(security, csp_nonce=nonce, authenticated=True)
            headers.update(cors)
            headers["X-Request-ID"] = request_id
            return HTMLResponse(activation_access_html(status=status, nonce=nonce), status_code=status, headers=headers)
        return respond(
            {
                "error": {
                    "code": code,
                    "message": "Dataset activation request could not be completed.",
                    "recovery_action": "Refresh access and preview, or retry the original request safely.",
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


def _domain_error(code: str) -> tuple[int, str]:
    if code == "session_inactive":
        return 401, "authentication_required"
    if code in {"activation_access_denied", "membership_required", "permission_required", "mfa_required"}:
        return 403, "permission_required"
    if code in {"activation_source_not_found", "active_dataset_not_found"}:
        return 404, "evidence_not_found"
    if code in {"activation_revision_conflict", "activation_request_conflict", "activation_lineage_conflict"}:
        return 409, code
    if code in {"activation_source_ineligible", "active_dataset_ineligible", "capability_not_activated"}:
        return 422, code
    return 503, "service_unavailable"
