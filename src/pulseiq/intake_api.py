"""Bounded protected saved intake routes, independent from anonymous sessions."""

from __future__ import annotations

import asyncio
import base64
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from psycopg import Connection
from psycopg.rows import TupleRow
from psycopg_pool import ConnectionPool
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Route

from .datasets.mapping import (
    AmountDirection,
    ConfirmedFieldMapping,
    ConfirmSchemaMapping,
    CurrencyMode,
    MappingConfirmationError,
    PeriodSemantics,
    TargetType,
    TimeSemantics,
    UnitSemantics,
)
from .datasets.s3_storage import QuarantineObjectStoreError
from .datasets.upload_contracts import BeginDatasetUpload, CompleteDatasetUpload
from .datasets.upload_ports import QuarantineObjectStore
from .datasets.uploads import DatasetUploadError
from .http_security import CorsDenied, HttpSecurityPolicy, cors_headers, create_csp_nonce, security_headers
from .identity import AuthenticatedActor, PostgresIdentityRepository
from .identity.ports import SessionStatusReader
from .identity.web import (
    BrowserAuthenticationError,
    BrowserRequestAuthenticator,
    BrowserSessionCodec,
    RequestIntegrityError,
)
from .ingestion import GovernedConcept
from .intake import IntakeError, IntakeOperations, IntakeScope
from .intake_postgres import PostgresIntakeOperations
from .intake_review import intake_review_html
from .postgres import DatabaseScope
from .privacy import assess_tabular_privacy
from .rate_limit import RateLimitScope, RateLimitService

_BASE = "/api/v1/organizations/{organization}/workspaces/{workspace}/intake"
_PATH = re.compile(
    r"^/api/v1/organizations/([^/]+)/workspaces/([^/]+)/intake(?:/(review|session|reserve|complete|mapping|status))?$"
)


@dataclass(frozen=True, slots=True)
class IntakeRequestServices:
    sessions: SessionStatusReader
    intake: IntakeOperations


def postgres_intake_services(
    pool: ConnectionPool[Connection[TupleRow]],
    *,
    signer: QuarantineObjectStore,
    filename_binding_key: bytes,
    clock: Callable[[], datetime],
) -> Callable[[AuthenticatedActor, IntakeScope], IntakeRequestServices]:
    def create(actor: AuthenticatedActor, scope: IntakeScope) -> IntakeRequestServices:
        database_scope = DatabaseScope(actor.actor_id, scope.organization_id, scope.workspace_id)
        return IntakeRequestServices(
            PostgresIdentityRepository(pool, database_scope),
            PostgresIntakeOperations(
                pool, database_scope, signer=signer, filename_binding_key=filename_binding_key, clock=clock
            ),
        )

    return create


class _RequestError(ValueError):
    def __init__(self, status: int, code: str) -> None:
        self.status, self.code = status, code


def _uuid(value: str) -> str:
    if str(UUID(value)) != value:
        raise ValueError("Canonical UUID required.")
    return value


def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for name, item in pairs:
        if name in value:
            raise ValueError("Duplicate field.")
        value[name] = item
    return value


def _nonfinite(value: str) -> Any:
    raise ValueError("Non-finite value.")


def _text(value: Any, *, minimum: int = 1, maximum: int = 512) -> str:
    if (
        not isinstance(value, str)
        or not minimum <= len(value) <= maximum
        or value != value.strip()
        or any(ord(c) < 32 for c in value)
    ):
        raise ValueError("Invalid text.")
    return value


def _fields(value: Any) -> tuple[ConfirmedFieldMapping, ...]:
    required = {
        "source_column",
        "normalized_column",
        "concept",
        "target_type",
        "nullable",
        "unit",
        "currency_mode",
        "currency_code",
        "period",
        "amount_direction",
        "time_semantics",
    }
    if not isinstance(value, list) or not 1 <= len(value) <= 200:
        raise ValueError("Choose mapped fields.")
    output: list[ConfirmedFieldMapping] = []
    for item in value:
        if not isinstance(item, dict) or set(item) != required or type(item["nullable"]) is not bool:
            raise ValueError("Invalid mapping field.")
        for key in required - {"nullable", "currency_code"}:
            _text(item[key])
        if item["currency_code"] is not None:
            _text(item["currency_code"], minimum=3, maximum=3)
        fixed_semantics = {
            "defaulted": ("boolean", "outcome"),
            "repayment_status": ("string", "category"),
            "repayment_history_score": ("decimal", "score"),
            "category": ("string", "category"),
            "item": ("string", "category"),
            "location": ("string", "category"),
            "units": ("decimal", "quantity"),
            "on_hand": ("decimal", "quantity"),
            "reorder_point": ("decimal", "quantity"),
            "planned": ("decimal", "quantity"),
            "completed": ("decimal", "quantity"),
            "hours": ("decimal", "quantity"),
        }
        if item["concept"] in fixed_semantics and (
            (item["target_type"], item["unit"]) != fixed_semantics[item["concept"]]
            or item["currency_mode"] != "not_applicable"
            or item["period"] != "not_applicable"
            or item["amount_direction"] != "not_applicable"
            or item["time_semantics"] != "not_applicable"
        ):
            raise ValueError("Canonical outcome, status and score semantics are required.")
        output.append(
            ConfirmedFieldMapping(
                item["source_column"],
                item["normalized_column"],
                GovernedConcept(item["concept"]),
                TargetType(item["target_type"]),
                item["nullable"],
                UnitSemantics(item["unit"]),
                CurrencyMode(item["currency_mode"]),
                item["currency_code"],
                PeriodSemantics(item["period"]),
                AmountDirection(item["amount_direction"]),
                TimeSemantics(item["time_semantics"]),
            )
        )
    return tuple(output)


def create_intake_application(
    *,
    services: Callable[[AuthenticatedActor, IntakeScope], IntakeRequestServices],
    sessions: BrowserSessionCodec,
    limits: RateLimitService,
    security: HttpSecurityPolicy,
    clock: Callable[[], datetime],
    upload_origin: str,
) -> Starlette:
    """The configured exact regional S3 origin is allowed on intake HTML only."""
    origin_parts = urlsplit(upload_origin)
    if (
        origin_parts.scheme != "https"
        or not origin_parts.hostname
        or not all(
            re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in origin_parts.hostname.split(".")
        )
        or origin_parts.netloc != origin_parts.hostname
        or origin_parts.path
        or origin_parts.query
        or origin_parts.fragment
        or origin_parts.username
    ):
        raise ValueError("Exact trusted HTTPS object upload origin required.")

    def header(request: Request[Any], name: str) -> str | None:
        values = request.headers.getlist(name)
        if len(values) > 1:
            raise _RequestError(400, "ambiguous_header")
        return values[0] if values else None

    def authenticate(cookie: str | None, scope: IntakeScope) -> tuple[AuthenticatedActor, IntakeRequestServices]:
        actor = sessions.authenticate(cookie, now=clock())
        bound = services(actor, scope)
        actor = BrowserRequestAuthenticator(sessions, bound.sessions).authenticate(cookie, now=clock())
        return actor, bound

    def respond(content: Any, status: int, reference: str, cors: dict[str, str]) -> JSONResponse:
        headers = security_headers(security, csp_nonce=create_csp_nonce(), authenticated=True)
        headers.update(cors)
        headers["X-Request-ID"] = reference
        return JSONResponse(content, status, headers=headers)

    async def handle(request: Request[Any]) -> Response:
        reference, cors = str(uuid4()), {}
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
            org, workspace, resource = match.groups()
            scope = IntakeScope(_uuid(org), _uuid(workspace))
            if request.method == "OPTIONS":
                if origin is None:
                    raise _RequestError(403, "origin_required")
                return respond({}, 200, reference, cors)
            if (
                (request.method == "GET" and resource not in {"review", "session", "status"})
                or (request.method == "POST" and resource not in {"reserve", "complete", "mapping"})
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
            allowance = await run_in_threadpool(
                limits.check,
                RateLimitScope.UPLOAD_RESERVATION_ACTOR
                if request.method == "POST"
                else RateLimitScope.WORKSPACE_READ_ACTOR,
                subject=actor.actor_id,
                request_id=reference,
            )
            if not allowance.allowed:
                response = respond({"error": {"code": "rate_limited"}}, 429, reference, cors)
                response.headers["Retry-After"] = str(allowance.retry_after_seconds)
                return response
            if request.method == "GET":
                if resource in {"review", "session"}:
                    if request.query_params:
                        raise ValueError("No query required.")
                    await run_in_threadpool(bound.intake.check_access, actor, scope)
                    if resource == "session":
                        return respond(
                            {"actor_id": actor.actor_id, "csrf": sessions.issue(actor, now=clock()).csrf_token},
                            200,
                            reference,
                            cors,
                        )
                    nonce = create_csp_nonce()
                    headers = security_headers(security, csp_nonce=nonce, authenticated=True)
                    headers["Content-Security-Policy"] = headers["Content-Security-Policy"].replace(
                        "connect-src 'self'", f"connect-src 'self' {upload_origin}"
                    )
                    headers.update(cors)
                    headers["X-Request-ID"] = reference
                    return HTMLResponse(
                        intake_review_html(
                            api_base=request.url.path.removesuffix("/review"),
                            actor_id=actor.actor_id,
                            nonce=nonce,
                            upload_origin=upload_origin,
                        ),
                        headers=headers,
                    )
                if (
                    set(request.query_params) - {"version"}
                    or len(request.query_params.getlist("version")) > 1
                    or len(request.url.query) > 100
                ):
                    raise ValueError("Invalid version query.")
                version = _uuid(request.query_params["version"]) if "version" in request.query_params else None
                return respond(
                    await run_in_threadpool(bound.intake.status, actor, scope, version), 200, reference, cors
                )
            if request.query_params:
                raise ValueError("Mutation query is invalid.")
            if (header(request, "content-type") or "").split(";", 1)[0].strip().lower() != "application/json":
                raise _RequestError(415, "json_required")
            key = _uuid(header(request, "idempotency-key") or "")
            body = bytearray()
            async with asyncio.timeout(5):
                async for chunk in request.stream():
                    if len(body) + len(chunk) > 131072:
                        raise _RequestError(413, "request_too_large")
                    body.extend(chunk)
            payload = json.loads(body, object_pairs_hook=_object, parse_constant=_nonfinite)
            if not isinstance(payload, dict):
                raise ValueError("Object required.")
            if resource == "reserve":
                if (
                    set(payload)
                    != {"dataset_id", "source_filename", "content_length", "checksum_sha256", "save_confirmed"}
                    or payload["save_confirmed"] is not True
                    or type(payload["content_length"]) is not int
                    or not 1 <= payload["content_length"] <= 10485760
                ):
                    raise ValueError("Confirm the exact saved file.")
                filename = _text(payload["source_filename"], maximum=255)
                if (
                    not filename.lower().endswith(".csv")
                    or any(c in filename for c in ("/", "\\"))
                    or not re.fullmatch(r"[0-9a-f]{64}", _text(payload["checksum_sha256"], maximum=64))
                ):
                    raise ValueError("Bounded CSV filename and checksum required.")
                result = await run_in_threadpool(
                    bound.intake.begin,
                    BeginDatasetUpload(
                        actor,
                        scope.organization_id,
                        scope.workspace_id,
                        _uuid(payload["dataset_id"]),
                        filename,
                        "text/csv",
                        payload["content_length"],
                        payload["checksum_sha256"],
                        key,
                    ),
                )
                upload = result.get("upload")
                if upload is not None and (
                    not isinstance(upload, dict)
                    or upload.get("url") not in {upload_origin, upload_origin + "/"}
                    or not isinstance(upload.get("fields"), dict)
                    or upload["fields"].get("key")
                    != (
                        f"quarantine/{scope.organization_id}/{scope.workspace_id}/"
                        f"{payload['dataset_id']}/{_uuid(result['dataset_version_id'])}/original.csv"
                    )
                    or upload["fields"].get("x-amz-checksum-sha256")
                    != base64.b64encode(bytes.fromhex(payload["checksum_sha256"])).decode("ascii")
                ):
                    raise _RequestError(503, "upload_endpoint_unavailable")
                return respond(result, 200, reference, cors)
            if resource == "complete":
                if set(payload) != {"dataset_version_id"}:
                    raise ValueError("Select one upload.")
                result = await run_in_threadpool(
                    bound.intake.complete,
                    CompleteDatasetUpload(
                        actor, scope.organization_id, scope.workspace_id, _uuid(payload["dataset_version_id"]), key
                    ),
                )
                return respond(result, 200, reference, cors)
            if (
                set(payload) != {"dataset_version_id", "schema_fingerprint", "fields", "reason", "semantics_confirmed"}
                or payload["semantics_confirmed"] is not True
            ):
                raise ValueError("Review and confirm semantics.")
            reason = _text(payload["reason"], minimum=10, maximum=1000)
            import pandas as pd

            if assess_tabular_privacy(pd.DataFrame({"reason": [reason]})).restricted:
                raise ValueError("Leave personal details out of reasons.")
            fingerprint = _text(payload["schema_fingerprint"], minimum=64, maximum=64)
            if re.fullmatch(r"[0-9a-f]{64}", fingerprint) is None:
                raise ValueError("Invalid schema identity.")
            result = await run_in_threadpool(
                bound.intake.confirm,
                ConfirmSchemaMapping(
                    actor,
                    scope.organization_id,
                    scope.workspace_id,
                    _uuid(payload["dataset_version_id"]),
                    fingerprint,
                    _fields(payload["fields"]),
                    key,
                    reason,
                ),
            )
            return respond(result, 200, reference, cors)
        except BrowserAuthenticationError:
            status, code = 401, "authentication_required"
        except (RequestIntegrityError, CorsDenied):
            status, code = 403, "request_denied"
        except (IntakeError, DatasetUploadError, MappingConfirmationError) as error:
            code = error.code
            status = (
                403
                if code
                in {
                    "intake_access_denied",
                    "permission_required",
                    "membership_required",
                    "mfa_required",
                    "session_inactive",
                }
                else 409
                if code in {"intake_request_conflict", "upload_reservation_expired", "dataset_not_mapping_required"}
                else 404
                if code in {"intake_version_unavailable", "dataset_version_unavailable"}
                else 422
            )
        except QuarantineObjectStoreError:
            status, code = 503, "storage_unavailable"
        except _RequestError as error:
            status, code = error.status, error.code
        except TimeoutError:
            status, code = 408, "request_timeout"
        except (ValueError, TypeError, UnicodeError, KeyError):
            status, code = 400, "invalid_request"
        except Exception:
            status, code = 503, "service_unavailable"
        return respond(
            {
                "error": {
                    "code": code,
                    "message": "Saved intake could not be completed.",
                    "request_id": reference,
                    "recovery_action": "Review access and fields; retry unknown saves with the original account.",
                }
            },
            status,
            reference,
            cors,
        )

    return Starlette(
        debug=False,
        routes=[
            Route(_BASE, handle, methods=["GET", "POST", "OPTIONS", "PUT", "PATCH", "DELETE", "HEAD"]),
            Route(_BASE + "/{resource}", handle, methods=["GET", "POST", "OPTIONS", "PUT", "PATCH", "DELETE", "HEAD"]),
        ],
    )
