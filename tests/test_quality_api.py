from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode
from uuid import UUID

import pytest

from pulseiq.datasets import (
    AssessmentStatus,
    CapabilityAssessment,
    DatasetCapability,
    EffectiveQualityStatus,
    EffectiveValidationQuality,
    EvidenceScope,
    IssuePage,
    IssueSeverity,
    OverridePage,
    QualityDimension,
    QualityDimensionScore,
    QualityWarningContext,
    QualityWarningOverride,
    QualityWarningOverrideService,
    ValidationEvidenceService,
    ValidationIssue,
    ValidationIssueEvidence,
    ValidationQualityQueryService,
    ValidationRunEvidence,
)
from pulseiq.http_security import HttpSecurityPolicy
from pulseiq.identity import (
    AuthenticatedActor,
    AuthorizationService,
    BrowserSessionKey,
    BrowserSessionPolicy,
    InMemoryMembershipRepository,
    InMemorySessionRepository,
    Membership,
    MembershipStatus,
    Role,
    SessionRecord,
    SessionStatus,
)
from pulseiq.identity.web import BrowserSessionCodec
from pulseiq.quality_api import EvidenceCursorCodec, QualityRequestServices, create_quality_application
from pulseiq.rate_limit import InMemoryRateLimitStore, RateLimitPolicy, RateLimitScope, RateLimitService

NOW = datetime(2026, 11, 2, 12, tzinfo=UTC)
ORG, WORKSPACE, RUN, VERSION, ACTOR, SESSION, REQUEST = (str(UUID(int=i)) for i in range(1, 8))
ORIGIN = "https://app.pulseiq.africa"
BASE = f"/api/v1/organizations/{ORG}/workspaces/{WORKSPACE}/validation-runs/{RUN}"
SCOPE = EvidenceScope(ORG, WORKSPACE, RUN)


class Repository:
    def __init__(self) -> None:
        self.created: list[QualityWarningOverride] = []
        self.lookups = 0
        self.fail = False

    def get_run(self, scope: EvidenceScope) -> ValidationRunEvidence | None:
        self.lookups += 1
        if self.fail:
            raise RuntimeError("private database details")
        if scope != SCOPE:
            return None
        return ValidationRunEvidence(
            scope,
            VERSION,
            str(UUID(int=90)),
            "quality/1",
            "definitions/1",
            "a" * 64,
            "b" * 64,
            20,
            5,
            NOW,
            tuple(QualityDimensionScore(value, 91) for value in QualityDimension),
            tuple(CapabilityAssessment(value, AssessmentStatus.READY) for value in DatasetCapability),
        )

    def get_effective_quality(
        self, *, validation_run_id: str, organization_id: str, workspace_id: str, evaluated_at: datetime
    ) -> EffectiveValidationQuality | None:
        self.lookups += 1
        if self.fail:
            raise RuntimeError("private database details must not escape")
        if (organization_id, workspace_id, validation_run_id) != (ORG, WORKSPACE, RUN):
            return None
        active = sum(item.is_active_at(evaluated_at) for item in self.created)
        return EffectiveValidationQuality(
            RUN,
            VERSION,
            ORG,
            WORKSPACE,
            91,
            0,
            1,
            active,
            1 - active,
            0,
            EffectiveQualityStatus.WARN if not active else EffectiveQualityStatus.HEALTHY,
            evaluated_at,
        )

    def list_issues(self, scope: EvidenceScope, *, after: int, limit: int) -> IssuePage | None:
        self.lookups += 1
        if scope != SCOPE:
            return None
        items = tuple(
            ValidationIssueEvidence(
                i,
                "quality/1",
                ValidationIssue(
                    "duplicate_rows",
                    IssueSeverity.WARN,
                    QualityDimension.UNIQUENESS,
                    "Duplicate source rows.",
                    "Review the source.",
                    (),
                    override_allowed=True,
                ),
            )
            for i in (1, 2)
            if i > after
        )
        return IssuePage(scope, VERSION, items[:limit], items[limit - 1].issue_ordinal if len(items) > limit else None)

    def list_overrides(
        self, scope: EvidenceScope, *, issue_ordinal: int, after: str | None, limit: int
    ) -> OverridePage | None:
        self.lookups += 1
        if scope != SCOPE:
            return None
        items = tuple(
            item
            for item in self.created
            if item.issue_ordinal == issue_ordinal and (after is None or UUID(item.override_id) > UUID(after))
        )
        return OverridePage(scope, VERSION, issue_ordinal, items[:limit], None)

    def get_warning_context(self, **kwargs: Any) -> QualityWarningContext:
        self.lookups += 1
        return QualityWarningContext(
            RUN,
            ORG,
            WORKSPACE,
            VERSION,
            kwargs["issue_ordinal"],
            "duplicate_rows",
            "quality/1",
            IssueSeverity.WARN,
            True,
        )

    def find_by_request_id(self, **kwargs: Any) -> QualityWarningOverride | None:
        return next((item for item in self.created if item.request_id == kwargs["request_id"]), None)

    def create_override(self, override: QualityWarningOverride, audit_event: Any) -> QualityWarningOverride:
        if self.fail:
            raise RuntimeError("private audit storage failure")
        self.created.append(override)
        return override


class Harness:
    def __init__(self, *, role: Role = Role.DATA_STEWARD, active: bool = True, rate_limit: int = 100) -> None:
        self.base = BASE
        self.now = NOW
        self.repo = Repository()
        self.factory_calls = 0
        self.actor = AuthenticatedActor(
            ACTOR, SESSION, NOW - timedelta(minutes=1), NOW + timedelta(minutes=10), ("mfa",)
        )
        self.codec = BrowserSessionCodec(
            BrowserSessionKey("one", b"a" * 32, b"b" * 32), policy=BrowserSessionPolicy(frozenset({ORIGIN}))
        )
        self.envelope = self.codec.issue(self.actor, now=NOW)
        self.cookie = self.envelope.set_cookie.split(";", 1)[0]
        self.sessions = InMemorySessionRepository(
            [
                SessionRecord(
                    SESSION,
                    ACTOR,
                    self.actor.authenticated_at,
                    self.actor.expires_at,
                    SessionStatus.ACTIVE if active else SessionStatus.REVOKED,
                    revoked_at=None if active else NOW,
                )
            ]
        )
        memberships = InMemoryMembershipRepository(
            [Membership("membership", ACTOR, ORG, WORKSPACE, role, MembershipStatus.ACTIVE)]
        )
        authorization = AuthorizationService(memberships, self.sessions, clock=lambda: self.now)
        bound = QualityRequestServices(
            self.sessions,
            ValidationQualityQueryService(self.repo, authorization, clock=lambda: self.now),
            ValidationEvidenceService(self.repo, authorization),
            QualityWarningOverrideService(
                self.repo,
                authorization,
                clock=lambda: self.now,
                override_id_factory=lambda: str(UUID(int=8)),
                audit_event_id_factory=lambda: str(UUID(int=9)),
            ),
        )

        def factory(actor: AuthenticatedActor, scope: EvidenceScope) -> QualityRequestServices:
            self.factory_calls += 1
            assert actor == self.actor
            return bound

        self.app = create_quality_application(
            services=factory,
            sessions=self.codec,
            cursors=EvidenceCursorCodec(b"c" * 32, clock=lambda: self.now),
            limits=RateLimitService(
                InMemoryRateLimitStore(),
                subject_pepper=b"d" * 32,
                clock=lambda: self.now,
                policies={scope: RateLimitPolicy(rate_limit, timedelta(minutes=1)) for scope in RateLimitScope},
            ),
            security=HttpSecurityPolicy(ORIGIN, frozenset({ORIGIN})),
            clock=lambda: self.now,
        )

    def request(
        self,
        suffix: str,
        *,
        method: str = "GET",
        headers: list[tuple[str, str]] | None = None,
        body: bytes = b"",
        cookie: bool = True,
    ) -> tuple[int, dict[str, str], Any]:
        async def run() -> tuple[int, dict[str, str], Any]:
            path, _, query = (self.base + suffix).partition("?")
            request_headers = [("cookie", self.cookie)] if cookie else []
            request_headers.extend(headers or [])
            sent: list[dict[str, Any]] = []
            delivered = False

            async def receive() -> dict[str, Any]:
                nonlocal delivered
                if not delivered:
                    delivered = True
                    return {"type": "http.request", "body": body, "more_body": False}
                return {"type": "http.disconnect"}

            async def send(message: dict[str, Any]) -> None:
                sent.append(message)

            await self.app(
                {
                    "type": "http",
                    "asgi": {"version": "3.0"},
                    "http_version": "1.1",
                    "method": method,
                    "scheme": "https",
                    "server": ("app.pulseiq.africa", 443),
                    "client": ("127.0.0.1", 1234),
                    "path": path,
                    "raw_path": path.encode(),
                    "root_path": "",
                    "query_string": query.encode(),
                    "headers": [(k.encode(), v.encode()) for k, v in request_headers],
                },
                receive,
                send,
            )
            start = sent[0]
            response_headers = {k.decode(): v.decode() for k, v in start["headers"]}
            payload = b"".join(message.get("body", b"") for message in sent[1:])
            content = (
                payload.decode()
                if response_headers.get("content-type", "").startswith("text/html")
                else json.loads(payload)
                if payload
                else None
            )
            return start["status"], response_headers, content

        return asyncio.run(run())

    def post(self, **kwargs: Any) -> tuple[int, dict[str, str], Any]:
        headers = [
            ("origin", ORIGIN),
            ("x-csrf-token", self.envelope.csrf_token),
            ("content-type", "application/json"),
            ("idempotency-key", REQUEST),
        ]
        body = json.dumps(
            {"reason": "Source owner confirms duplicate rows.", "expires_at": (NOW + timedelta(days=1)).isoformat()}
        ).encode()
        return self.request(
            "/issues/1/overrides",
            method="POST",
            headers=kwargs.pop("headers", headers),
            body=kwargs.pop("body", body),
            **kwargs,
        )


def test_summary_is_authenticated_and_uncached_with_safe_security_headers() -> None:
    harness = Harness()
    status, headers, body = harness.request("/quality")
    assert status == 200 and body["warning_issue_count"] == 1
    assert body["evaluated_at"] == NOW.isoformat()
    assert headers["cache-control"] == "no-store, private"
    assert headers["x-content-type-options"] == "nosniff"
    assert "nonce-" in headers["content-security-policy"]


@pytest.mark.parametrize("active,cookie", [(True, False), (False, True)])
def test_invalid_sessions_never_read_evidence(active: bool, cookie: bool) -> None:
    harness = Harness(active=active)
    assert harness.request("/quality", cookie=cookie)[0] == 401
    assert harness.repo.lookups == 0


def test_current_permission_and_cross_workspace_references_are_enforced() -> None:
    harness = Harness(role=Role.READ_ONLY)
    assert harness.request("/quality")[0] == 403
    assert harness.repo.lookups == 0
    harness = Harness()
    assert harness.request("/quality?actor=admin")[0] == 400
    status, _, _ = harness.request("/issues", headers=[("origin", "https://evil.example")])
    assert status == 403 and harness.repo.lookups == 0


def test_cross_workspace_scope_and_foreign_run_are_not_disclosed() -> None:
    harness = Harness()
    harness.base = BASE.replace(f"workspaces/{WORKSPACE}", f"workspaces/{UUID(int=99)}")
    assert harness.request("/quality")[0] == 403
    assert harness.repo.lookups == 0
    harness = Harness()
    harness.base = BASE.replace(f"validation-runs/{RUN}", f"validation-runs/{UUID(int=99)}")
    assert harness.request("/quality")[0] == 404


@pytest.mark.parametrize(
    "suffix,method,status",
    [
        ("/unknown", "GET", 404),
        ("/quality", "DELETE", 405),
        ("/quality", "POST", 405),
        ("/issues/1001/overrides", "POST", 400),
        ("/issues?limit=101", "GET", 400),
        ("/issues?limit=none", "GET", 400),
        ("/issues?untrusted=1", "GET", 400),
    ],
)
def test_invalid_routes_methods_and_queries_are_safe(suffix: str, method: str, status: int) -> None:
    harness = Harness()
    result, headers, body = harness.request(suffix, method=method)
    assert result == status and body["error"]["request_id"] == headers["x-request-id"]
    assert headers["cache-control"] == "no-store, private"


def test_analyst_cannot_create_acknowledgements_and_policy_expiry_is_enforced() -> None:
    assert Harness(role=Role.ANALYST).post()[0] == 403
    harness = Harness()
    payload = {"reason": "A valid reason for this acknowledgement.", "expires_at": NOW.isoformat()}
    assert harness.post(body=json.dumps(payload).encode())[0] == 422
    assert harness.repo.created == []


def test_signed_pagination_is_bound_to_resource_and_expiry() -> None:
    harness = Harness()
    status, _, first = harness.request("/issues?limit=1")
    assert status == 200 and first["items"][0]["issue_ordinal"] == 1
    cursor = first["next_cursor"]
    status, _, second = harness.request("/issues?" + urlencode({"cursor": cursor, "limit": 1}))
    assert status == 200 and second["items"][0]["issue_ordinal"] == 2 and second["next_cursor"] is None
    assert harness.request("/issues/1/overrides?" + urlencode({"cursor": cursor}))[0] == 400
    assert harness.request("/issues?" + urlencode({"cursor": cursor + "x"}))[0] == 400
    harness.now += timedelta(minutes=16)
    codec = EvidenceCursorCodec(b"c" * 32, clock=lambda: harness.now)
    with pytest.raises(ValueError):
        codec.decode(cursor, binding=f"{ACTOR}:{ORG}:{WORKSPACE}:{RUN}:issues")


def test_override_commits_once_and_exact_retry_returns_original() -> None:
    harness = Harness()
    assert harness.post()[0] == 201
    status, _, replay = harness.post()
    assert status == 200 and replay["replayed"]
    assert len(harness.repo.created) == 1
    assert harness.request("/quality")[2]["effective_warning_count"] == 0
    assert len(harness.request("/issues/1/overrides")[2]["items"]) == 1
    different = json.dumps(
        {"reason": "A different intended acknowledgement.", "expires_at": (NOW + timedelta(days=1)).isoformat()}
    ).encode()
    assert harness.post(body=different)[0] == 409


@pytest.mark.parametrize(
    "headers",
    [
        [("content-type", "application/json"), ("idempotency-key", REQUEST)],
        [
            ("origin", ORIGIN),
            ("x-csrf-token", "wrong"),
            ("content-type", "application/json"),
            ("idempotency-key", REQUEST),
        ],
    ],
)
def test_integrity_failure_never_mutates(headers: list[tuple[str, str]]) -> None:
    harness = Harness()
    assert harness.post(headers=headers)[0] == 403
    assert harness.repo.created == []


@pytest.mark.parametrize(
    "body",
    [
        b"x" * 8193,
        b'{"reason":"first","reason":"second","expires_at":"2026-11-03"}',
        b'{"reason":true,"expires_at":"2026-11-03"}',
        b'{"actor":"admin"}',
    ],
)
def test_bad_or_oversized_bodies_do_not_mutate(body: bytes) -> None:
    harness = Harness()
    assert harness.post(body=body)[0] in {400, 413}
    assert harness.repo.created == []


def test_rate_limiting_uses_server_request_ids_and_storage_errors_are_safe() -> None:
    harness = Harness(rate_limit=1)
    assert harness.request("/quality")[0] == 200
    status, headers, _ = harness.request("/quality")
    assert status == 429 and int(headers["retry-after"]) > 0
    harness = Harness()
    harness.repo.fail = True
    status, _, body = harness.request("/quality")
    assert status == 503 and "private" not in json.dumps(body)
    assert harness.post()[0] == 503 and harness.repo.created == []


def test_duplicate_security_headers_and_pagination_parameters_are_rejected() -> None:
    harness = Harness()
    assert harness.request("/quality", headers=[("cookie", harness.cookie)])[0] == 400
    assert harness.factory_calls == 0
    assert harness.request("/issues?limit=1&limit=2")[0] == 400


def test_preflight_allows_idempotency_header_without_accessing_data() -> None:
    harness = Harness()
    status, headers, _ = harness.request(
        "/issues/1/overrides",
        method="OPTIONS",
        cookie=False,
        headers=[("origin", ORIGIN), ("access-control-request-method", "POST")],
    )
    assert status == 200 and "Idempotency-Key" in headers["access-control-allow-headers"]
    assert harness.factory_calls == 0 and harness.repo.lookups == 0


def test_metadata_returns_original_provenance_and_current_permission() -> None:
    h = Harness()
    status, headers, data = h.request("/metadata")
    assert status == 200
    assert data["run"]["scope"]["validation_run_id"] == RUN
    assert data["run"]["artifact_sha256"] == "a" * 64
    assert len(data["run"]["dimensions"]) == len(data["run"]["capabilities"]) == 6
    assert data["can_acknowledge"] is True
    assert "no-store" in headers["cache-control"]
    analyst = Harness(role=Role.ANALYST)
    assert analyst.request("/metadata")[2]["can_acknowledge"] is False


@pytest.mark.parametrize(
    "active,cookie,role,expected",
    [
        (False, True, Role.DATA_STEWARD, 401),
        (True, False, Role.DATA_STEWARD, 401),
        (True, True, Role.READ_ONLY, 403),
    ],
)
def test_metadata_access_denied_before_evidence(active: bool, cookie: bool, role: Role, expected: int) -> None:
    h = Harness(active=active, role=role)
    assert h.request("/metadata", cookie=cookie)[0] == expected
    assert h.repo.lookups == 0


def test_metadata_rejects_query_parameters_and_foreign_runs() -> None:
    h = Harness()
    assert h.request("/metadata?limit=1")[0] == 400
    h.base = BASE.replace(RUN, str(UUID(int=99)))
    assert h.request("/metadata")[0] == 404
    h.base = BASE
    h.repo.fail = True
    status, _, data = h.request("/metadata")
    assert status == 503
    assert "private" not in json.dumps(data)


def test_review_requires_access_and_uses_response_bound_csp_nonce() -> None:
    import re

    h = Harness()
    status, headers, html = h.request("/review")
    assert status == 200
    assert headers["content-type"].startswith("text/html")
    nonce = re.search(r'<script nonce="([^"]+)"', html).group(1)
    assert f"'nonce-{nonce}'" in headers["content-security-policy"]
    assert f'<style nonce="{nonce}">' in html
    assert h.envelope.csrf_token in html
    assert h.cookie not in html
    assert "__CONFIG__" not in html and "__SCRIPT__" not in html
    assert 'id="acknowledge" hidden' in html
    assert "innerHTML" not in html
    assert h.request("/review")[2] != html  # Every document gets its own nonce.
    assert h.request("/review?run=another")[0] == 400
    assert h.request("/review", method="POST")[0] == 405
    denied = Harness(role=Role.READ_ONLY)
    assert denied.request("/review")[0] == 403
    assert denied.repo.lookups == 0
    assert h.request("/review", cookie=False)[0] == 401
