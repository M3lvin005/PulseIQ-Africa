"""Authenticated quality-review HTTP composition; deployment and login are separate."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any, cast
from uuid import UUID, uuid4

from psycopg import Connection
from psycopg.rows import TupleRow
from psycopg_pool import ConnectionPool
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Route

from pulseiq.datasets import (
    EvidenceScope,
    GetEffectiveValidationQuality,
    OverrideQualityWarning,
    PostgresQualityWarningOverrideRepository,
    PostgresValidationEvidenceRepository,
    QualityWarningOverrideError,
    QualityWarningOverrideService,
    ValidationEvidenceError,
    ValidationEvidenceService,
    ValidationQualityQueryError,
    ValidationQualityQueryService,
)
from pulseiq.http_security import CorsDenied, HttpSecurityPolicy, cors_headers, create_csp_nonce, security_headers
from pulseiq.identity import AuthenticatedActor, AuthorizationService, PostgresIdentityRepository
from pulseiq.identity.ports import SessionStatusReader
from pulseiq.identity.web import (
    BrowserAuthenticationError,
    BrowserRequestAuthenticator,
    BrowserSessionCodec,
    RequestIntegrityError,
)
from pulseiq.postgres import DatabaseScope
from pulseiq.quality_review import quality_review_html
from pulseiq.rate_limit import RateLimitScope, RateLimitService

_PATH = re.compile(
    r"^/api/v1/organizations/([^/]+)/workspaces/([^/]+)/validation-runs/([^/]+)/"
    r"(quality|metadata|review|issues|issues/([0-9]+)/overrides)$"
)


@dataclass(frozen=True, slots=True)
class QualityRequestServices:
    sessions: SessionStatusReader
    quality: ValidationQualityQueryService
    evidence: ValidationEvidenceService
    overrides: QualityWarningOverrideService


def postgres_quality_services(
    pool: ConnectionPool[Connection[TupleRow]], *, clock: Callable[[], datetime]
) -> Callable[[AuthenticatedActor, EvidenceScope], QualityRequestServices]:
    """Bind every repository to the signed actor and exact request tenant."""

    def create(actor: AuthenticatedActor, scope: EvidenceScope) -> QualityRequestServices:
        database_scope = DatabaseScope(actor.actor_id, scope.organization_id, scope.workspace_id)
        identity = PostgresIdentityRepository(pool, database_scope)
        authorization = AuthorizationService(identity, identity, clock=clock)
        repository = PostgresQualityWarningOverrideRepository(pool, database_scope)
        return QualityRequestServices(
            identity,
            ValidationQualityQueryService(repository, authorization, clock=clock),
            ValidationEvidenceService(PostgresValidationEvidenceRepository(pool, database_scope), authorization),
            QualityWarningOverrideService(
                repository,
                authorization,
                clock=clock,
                override_id_factory=lambda: str(uuid4()),
                audit_event_id_factory=lambda: str(uuid4()),
            ),
        )

    return create


class EvidenceCursorCodec:
    """Signed, short-lived continuation state bound to tenant/run/issue and actor.

    Contents are encoded, not encrypted; cursors carry references, never records
    or credentials. Authorization is repeated for every page.
    """

    def __init__(self, key: bytes, *, clock: Callable[[], datetime]) -> None:
        if len(key) < 32:
            raise ValueError("Cursor key needs at least 256 bits.")
        self._key = key
        self._clock = clock

    def encode(self, position: int | str, *, binding: str) -> str:
        payload = json.dumps(
            {"p": position, "b": binding, "e": int(self._clock().timestamp()) + 900},
            separators=(",", ":"),
            sort_keys=True,
        ).encode()
        encoded = base64.urlsafe_b64encode(payload).rstrip(b"=").decode()
        signature = hmac.new(self._key, encoded.encode(), hashlib.sha256).hexdigest()
        return f"{encoded}.{signature}"

    def decode(self, cursor: str, *, binding: str) -> int | str:
        try:
            if len(cursor) > 2048:
                raise ValueError
            encoded, signature = cursor.split(".")
            expected = hmac.new(self._key, encoded.encode(), hashlib.sha256).hexdigest()
            if not hmac.compare_digest(expected, signature):
                raise ValueError
            payload = json.loads(base64.b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True))
            now = int(self._clock().timestamp())
            if (
                not isinstance(payload, dict)
                or set(payload) != {"p", "b", "e"}
                or payload["b"] != binding
                or type(payload["e"]) is not int
                or not now < payload["e"] <= now + 900
                or type(payload["p"]) not in {int, str}
            ):
                raise ValueError
            return cast(int | str, payload["p"])
        except (ValueError, TypeError, UnicodeError, KeyError) as exc:
            raise ValueError("Invalid or expired continuation cursor.") from exc


class _RequestError(Exception):
    def __init__(self, status: int, code: str) -> None:
        self.status, self.code = status, code


def _json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON field.")
        result[key] = value
    return result


def create_quality_application(
    *,
    services: Callable[[AuthenticatedActor, EvidenceScope], QualityRequestServices],
    sessions: BrowserSessionCodec,
    cursors: EvidenceCursorCodec,
    limits: RateLimitService,
    security: HttpSecurityPolicy,
    clock: Callable[[], datetime],
    cases_enabled: bool = False,
) -> Starlette:
    """Compose real domain services without creating providers, pools or secrets.

    The host owns pool lifetime and must enforce the production startup gate.
    No demo sessions, login bypass, fallback repository or default key exists.
    """

    def header(request: Request[Any], name: str) -> str | None:
        values = request.headers.getlist(name)
        if len(values) > 1:
            raise _RequestError(400, "ambiguous_header")
        return values[0] if values else None

    def authenticate(cookie: str | None, scope: EvidenceScope) -> tuple[AuthenticatedActor, QualityRequestServices]:
        actor = sessions.authenticate(cookie, now=clock())
        bound = services(actor, scope)
        actor = BrowserRequestAuthenticator(sessions, bound.sessions).authenticate(cookie, now=clock())
        return actor, bound

    def respond(content: Any, status: int, request_id: str, cors: dict[str, str]) -> JSONResponse:
        headers = security_headers(security, csp_nonce=create_csp_nonce(), authenticated=True)
        headers.update(cors)
        headers["X-Request-ID"] = request_id
        # Dataclass enums are string-valued; dates use a single explicit encoding.
        encoded = json.loads(
            json.dumps(
                content,
                default=lambda value: value.isoformat() if isinstance(value, datetime) else _unsupported_json(value),
                allow_nan=False,
            )
        )
        return JSONResponse(encoded, status_code=status, headers=headers)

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
            if request.method == "OPTIONS":
                if origin is None:
                    raise _RequestError(403, "origin_required")
                return respond({}, 200, request_id, cors)
            org, workspace, run, resource, ordinal_text = match.groups()
            scope = EvidenceScope(str(UUID(org)), str(UUID(workspace)), str(UUID(run)))
            ordinal = int(ordinal_text) if ordinal_text is not None else None
            if ordinal is not None and not 1 <= ordinal <= 1000:
                raise ValueError("Invalid issue ordinal.")
            if request.method not in {"GET", "POST"} or (request.method == "POST" and ordinal is None):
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
                RateLimitScope.QUALITY_OVERRIDE_ACTOR if request.method == "POST" else RateLimitScope.QUALITY_READ_ACTOR
            )
            allowance = await run_in_threadpool(
                limits.check, limit_scope, subject=actor.actor_id, request_id=request_id
            )
            if not allowance.allowed:
                response = respond(_error("rate_limited", request_id, "Wait before retrying."), 429, request_id, cors)
                response.headers["Retry-After"] = str(allowance.retry_after_seconds)
                return response
            binding = (
                f"{actor.actor_id}:{scope.organization_id}:{scope.workspace_id}:{scope.validation_run_id}:{resource}"
            )
            if request.method == "POST":
                if request.query_params:
                    raise ValueError("Mutation query parameters are not accepted.")
                if (header(request, "content-type") or "").split(";", 1)[0].strip().lower() != "application/json":
                    raise _RequestError(415, "json_required")
                key = str(UUID(header(request, "idempotency-key") or ""))
                body = bytearray()
                async with asyncio.timeout(5):
                    async for chunk in request.stream():
                        if len(body) + len(chunk) > 8192:
                            raise _RequestError(413, "request_too_large")
                        body.extend(chunk)
                payload = json.loads(body, object_pairs_hook=_json_object)
                if not isinstance(payload, dict) or set(payload) != {"reason", "expires_at"}:
                    raise ValueError("Invalid override body.")
                if not isinstance(payload["reason"], str) or not isinstance(payload["expires_at"], str):
                    raise ValueError("Invalid override fields.")
                assert ordinal is not None
                command = OverrideQualityWarning(
                    actor,
                    scope.organization_id,
                    scope.workspace_id,
                    scope.validation_run_id,
                    ordinal,
                    datetime.fromisoformat(payload["expires_at"]),
                    key,
                    payload["reason"],
                )
                result = await run_in_threadpool(bound.overrides.override, command)
                replayed = result.audit_event is None
                return respond(
                    {"override": asdict(result.override), "replayed": replayed},
                    200 if replayed else 201,
                    request_id,
                    cors,
                )
            if resource == "review":
                if request.query_params:
                    raise ValueError("Review selection is fixed by its scoped URL.")
                await run_in_threadpool(bound.evidence.details, actor, scope)
                nonce = create_csp_nonce()
                headers = security_headers(security, csp_nonce=nonce, authenticated=True)
                headers.update(cors)
                headers["X-Request-ID"] = request_id
                return HTMLResponse(
                    quality_review_html(
                        api_base=request.url.path.removesuffix("/review"),
                        csrf_token=sessions.issue(actor, now=clock()).csrf_token,
                        nonce=nonce,
                        case_api=f"/api/v1/organizations/{scope.organization_id}/workspaces/{scope.workspace_id}/cases"
                        if cases_enabled
                        else None,
                    ),
                    headers=headers,
                )
            if resource == "metadata":
                if request.query_params:
                    raise ValueError("Run metadata takes no query parameters.")
                details = await run_in_threadpool(bound.evidence.details, actor, scope)
                permitted = await run_in_threadpool(bound.evidence.can_acknowledge, actor, scope)
                investigate = cases_enabled and await run_in_threadpool(bound.evidence.can_investigate, actor, scope)
                return respond(
                    {"run": asdict(details), "can_acknowledge": permitted, "can_investigate": investigate},
                    200,
                    request_id,
                    cors,
                )
            if resource == "quality":
                if request.query_params:
                    raise ValueError("Quality summary takes no query parameters.")
                quality = await run_in_threadpool(
                    bound.quality.get,
                    GetEffectiveValidationQuality(
                        actor, scope.organization_id, scope.workspace_id, scope.validation_run_id
                    ),
                )
                return respond(asdict(quality), 200, request_id, cors)
            if any(
                key not in {"cursor", "limit"} or len(request.query_params.getlist(key)) != 1
                for key in request.query_params
            ):
                raise ValueError("Invalid pagination query.")
            limit = int(request.query_params.get("limit", "50"))
            if not 1 <= limit <= 100:
                raise ValueError("Invalid page limit.")
            cursor = request.query_params.get("cursor")
            after = cursors.decode(cursor, binding=binding) if cursor else None
            if ordinal is None:
                if after is not None and type(after) is not int:
                    raise ValueError("Invalid issue cursor.")
                issue_page = await run_in_threadpool(
                    bound.evidence.issues, actor, scope, after=0 if after is None else after, limit=limit
                )
                content = asdict(issue_page)
                next_after: int | str | None = issue_page.next_after
            else:
                if after is not None and not isinstance(after, str):
                    raise ValueError("Invalid history cursor.")
                override_page = await run_in_threadpool(
                    bound.evidence.overrides, actor, scope, issue_ordinal=ordinal, after=after, limit=limit
                )
                content = asdict(override_page)
                next_after = override_page.next_after
            content.pop("next_after")
            content["next_cursor"] = cursors.encode(next_after, binding=binding) if next_after is not None else None
            return respond(content, 200, request_id, cors)
        except (BrowserAuthenticationError, RequestIntegrityError, CorsDenied) as exc:
            status = 401 if isinstance(exc, BrowserAuthenticationError) else 403
            code = "authentication_required" if status == 401 else "request_denied"
        except (ValidationEvidenceError, ValidationQualityQueryError, QualityWarningOverrideError) as exc:
            status, code = _domain_error(exc.code)
        except _RequestError as exc:
            status, code = exc.status, exc.code
        except (ValueError, TypeError, UnicodeError):
            status, code = 400, "invalid_request"
        except TimeoutError:
            status, code = 408, "request_timeout"
        except Exception:
            # No exception detail is logged or returned; storage/audit failures cannot claim success.
            status, code = 503, "service_unavailable"
        return respond(
            _error(code, request_id, "Refresh access or correct the request, then retry safely."),
            status,
            request_id,
            cors,
        )

    return Starlette(
        debug=False,
        routes=[Route("/{path:path}", handle, methods=["GET", "POST", "HEAD", "OPTIONS", "PUT", "PATCH", "DELETE"])],
    )


def _unsupported_json(value: Any) -> Any:
    raise TypeError("Unsupported response value.")


def _error(code: str, request_id: str, recovery: str) -> dict[str, Any]:
    return {
        "error": {
            "code": code,
            "message": "Quality review request could not be completed.",
            "recovery_action": recovery,
            "request_id": request_id,
        }
    }


def _domain_error(code: str) -> tuple[int, str]:
    if code == "session_inactive":
        return 401, "authentication_required"
    if code in {"membership_required", "permission_required", "mfa_required"}:
        return 403, "permission_required"
    if code in {"validation_run_not_found", "validation_warning_not_found"}:
        return 404, "evidence_not_found"
    if code in {"request_conflict", "active_override_exists"}:
        return 409, code
    if code in {"warning_override_not_allowed", "invalid_override_expiry"}:
        return 422, code
    return 503, "service_unavailable"
