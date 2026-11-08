from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from pulseiq.activation_api import ActivationRequestServices, create_activation_application
from pulseiq.datasets.activation_service import ActivationError, ActivationScope
from pulseiq.http_security import HttpSecurityPolicy
from pulseiq.identity import AuthenticatedActor, InMemorySessionRepository, SessionRecord, SessionStatus
from pulseiq.identity.web import BrowserSessionCodec, BrowserSessionKey, BrowserSessionPolicy
from pulseiq.rate_limit import InMemoryRateLimitStore, RateLimitPolicy, RateLimitScope, RateLimitService

NOW = datetime(2026, 11, 3, tzinfo=UTC)
ORG, WORKSPACE, DATASET, RUN, VERSION, MAPPING, ACTOR, SESSION, KEY = (str(UUID(int=value)) for value in range(1, 10))
ORIGIN = "https://app.pulseiq.africa"
BASE = f"/api/v1/organizations/{ORG}/workspaces/{WORKSPACE}/datasets/{DATASET}/activation"
PREVIEW = f"/preview?run={RUN}&capability=customer_analytics"


@dataclass
class Result:
    replayed: bool = False
    value: str = "safe-test-result"

    @property
    def expected_revision(self):
        return 0


class DomainFixture:
    """HTTP contract fixture; domain authorization has separate service/DB tests."""

    def __init__(self):
        self.calls = []
        self.failure = None
        self.committed = None

    def _check(self, scope):
        if self.failure:
            raise self.failure
        if scope != ActivationScope(ORG, WORKSPACE, DATASET):
            raise ActivationError("activation_source_not_found")

    def preview(self, actor, scope, **kwargs):
        self._check(scope)
        self.calls.append(("preview", kwargs))
        return Result()

    def check_access(self, actor, scope):
        self._check(scope)
        self.calls.append(("access", {}))

    def active(self, actor, scope, **kwargs):
        self._check(scope)
        self.calls.append(("active", kwargs))
        return Result()

    def activate(self, command):
        self._check(command.scope)
        self.calls.append(("activate", command))
        replayed = self.committed is not None
        self.committed = command
        return Result(replayed=replayed)


async def asgi_request(app, path, *, method="GET", headers=(), body=b""):
    path, _, query = path.partition("?")
    sent = []
    delivered = False

    async def receive():
        nonlocal delivered
        if delivered:
            return {"type": "http.disconnect"}
        delivered = True
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message):
        sent.append(message)

    await app(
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
            "headers": [(key.encode(), value.encode()) for key, value in headers],
        },
        receive,
        send,
    )
    start = sent[0]
    headers = {key.decode(): value.decode() for key, value in start["headers"]}
    payload = b"".join(message.get("body", b"") for message in sent[1:])
    return (
        start["status"],
        headers,
        payload.decode() if headers.get("content-type", "").startswith("text/html") else json.loads(payload or b"null"),
    )


class Harness:
    def __init__(self, *, active=True, limit=100):
        self.actor = AuthenticatedActor(
            ACTOR, SESSION, NOW - timedelta(minutes=1), NOW + timedelta(minutes=10), ("mfa",)
        )
        self.codec = BrowserSessionCodec(
            BrowserSessionKey("one", b"a" * 32, b"b" * 32), policy=BrowserSessionPolicy(frozenset({ORIGIN}))
        )
        self.envelope = self.codec.issue(self.actor, now=NOW)
        self.cookie = self.envelope.set_cookie.split(";", 1)[0]
        self.domain = DomainFixture()
        self.factory_calls = 0
        session_store = InMemorySessionRepository(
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

        def services(actor, scope):
            self.factory_calls += 1
            return ActivationRequestServices(session_store, self.domain)

        self.app = create_activation_application(
            services=services,
            sessions=self.codec,
            limits=RateLimitService(
                InMemoryRateLimitStore(),
                subject_pepper=b"c" * 32,
                clock=lambda: NOW,
                policies={scope: RateLimitPolicy(limit, timedelta(minutes=1)) for scope in RateLimitScope},
            ),
            security=HttpSecurityPolicy(ORIGIN, frozenset({ORIGIN})),
            clock=lambda: NOW,
        )

    def request(self, suffix=PREVIEW, *, method="GET", headers=(), body=b"", cookie=True):
        request_headers = ([("cookie", self.cookie)] if cookie else []) + list(headers)
        return asyncio.run(asgi_request(self.app, BASE + suffix, method=method, headers=request_headers, body=body))

    def post(self, body=None, headers=None, suffix=""):
        values = {
            "validation_run_id": RUN,
            "dataset_version_id": VERSION,
            "mapping_version_id": MAPPING,
            "artifact_sha256": "a" * 64,
            "schema_fingerprint": "b" * 64,
            "capabilities": ["customer_analytics"],
            "expected_revision": 0,
            "reason": "Reviewed source evidence and original warnings.",
        }
        return self.request(
            suffix,
            method="POST",
            headers=headers
            if headers is not None
            else [
                ("origin", ORIGIN),
                ("x-csrf-token", self.envelope.csrf_token),
                ("content-type", "application/json"),
                ("idempotency-key", KEY),
            ],
            body=json.dumps(values).encode() if body is None else body,
        )


def test_preview_current_and_command_requests_are_hardened_and_scoped():
    harness = Harness()
    status, headers, content = harness.request()
    assert status == 200 and content["value"] == "safe-test-result"
    assert headers["cache-control"] == "no-store, private"
    assert "default-src 'none'" in headers["content-security-policy"]
    assert UUID(headers["x-request-id"])
    assert harness.request("/current?capability=customer_analytics")[0] == 200
    assert harness.post()[0] == 201
    assert harness.post()[0] == 200
    command = harness.domain.committed
    assert command.actor == harness.actor and command.scope == ActivationScope(ORG, WORKSPACE, DATASET)
    assert command.request_id == KEY and command.expected_revision == 0


def test_authentication_revocation_and_csrf_precede_domain_access():
    harness = Harness()
    assert harness.request(cookie=False)[0] == 401 and harness.factory_calls == 0
    assert Harness(active=False).request()[0] == 401
    assert harness.post(headers=[("content-type", "application/json"), ("idempotency-key", KEY)])[0] == 403
    assert harness.request(headers=[("origin", "https://evil.invalid")])[0] == 403
    assert not harness.domain.calls


@pytest.mark.parametrize(
    "suffix",
    [
        "/preview",
        PREVIEW + "&run=" + RUN,
        PREVIEW + "&unknown=1",
        PREVIEW + "&capability=customer_analytics",
        "/preview?run=invalid&capability=customer_analytics",
        "/current?capability=unknown",
        "/current?capability=customer_analytics&capability=model_exploration",
        "/current?capability=quality_review",
        "/preview?run=" + RUN + "&capability=" + "x" * 2100,
    ],
)
def test_ambiguous_or_unsupported_queries_are_rejected(suffix):
    harness = Harness()
    assert harness.request(suffix)[0] == 400 and not harness.domain.calls


@pytest.mark.parametrize(
    "body",
    [
        b"[]",
        b"null",
        b'{"reason":"a","reason":"b"}',
        b'{"x":NaN}',
        b"not json",
        b"x" * 8193,
    ],
)
def test_strict_bounded_json_rejects_invalid_commands(body):
    harness = Harness()
    assert harness.post(body=body)[0] in {400, 413} and harness.domain.committed is None


@pytest.mark.parametrize(
    "changes",
    [
        {"expected_revision": True},
        {"expected_revision": -1},
        {"capabilities": []},
        {"capabilities": ["quality_review"]},
        {"capabilities": ["customer_analytics"] * 2},
        {"capabilities": [1]},
        {"reason": None},
        {"extra": 1},
    ],
)
def test_command_field_shapes_are_validated(changes):
    harness = Harness()
    # Capture a valid wire body from the separately verified command fixture.
    harness.post()
    command = harness.domain.committed
    values = {
        key: getattr(command, key)
        for key in (
            "validation_run_id",
            "dataset_version_id",
            "mapping_version_id",
            "artifact_sha256",
            "schema_fingerprint",
            "expected_revision",
            "reason",
        )
    }
    values["capabilities"] = ["customer_analytics"]
    values.update(changes)
    harness.domain.committed = None
    assert harness.post(body=json.dumps(values).encode())[0] == 400
    assert harness.domain.committed is None


@pytest.mark.parametrize(
    "code,status",
    [
        ("session_inactive", 401),
        ("permission_required", 403),
        ("activation_access_denied", 403),
        ("activation_source_not_found", 404),
        ("activation_revision_conflict", 409),
        ("activation_lineage_conflict", 409),
        ("activation_source_ineligible", 422),
        ("active_dataset_ineligible", 422),
        ("unknown_internal_condition", 503),
    ],
)
def test_domain_failures_are_safe_and_actionable(code, status):
    harness = Harness()
    harness.domain.failure = ActivationError(code)
    response = harness.request()
    assert response[0] == status
    assert "Dataset activation request could not be completed" in response[2]["error"]["message"]
    harness.domain.failure = RuntimeError("private database credential detail")
    response = harness.request()
    assert response[0] == 503 and "private database" not in json.dumps(response)


def test_duplicate_headers_methods_and_rate_limits_fail_closed():
    harness = Harness(limit=1)
    assert harness.request(headers=[("cookie", harness.cookie)])[0] == 400
    assert harness.request()[0] == 200
    response = harness.request()
    assert response[0] == 429 and response[1]["retry-after"]
    assert harness.request("", method="GET")[0] == 405
    assert harness.request(method="DELETE")[0] == 405
    assert harness.post(suffix="/preview")[0] == 405
    assert harness.request("/unknown")[0] == 404
    assert Harness().post(suffix="?unexpected=1")[0] == 400
    assert harness.request(method="OPTIONS")[0] == 403
    assert (
        harness.request(method="OPTIONS", headers=[("origin", ORIGIN), ("access-control-request-method", "POST")])[0]
        == 200
    )


def test_portal_only_exposes_activation_when_explicitly_composed():
    from starlette.applications import Starlette
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    from pulseiq.portal import create_portal_application

    async def fallback(request):
        return JSONResponse({"unmatched": True}, status_code=404)

    harness = Harness()
    quality = Starlette(routes=[Route("/{path:path}", fallback)])
    disabled = create_portal_application(auth=Starlette(), workspaces=Starlette(), quality=quality)
    enabled = create_portal_application(
        auth=Starlette(), workspaces=Starlette(), quality=quality, activation=harness.app
    )
    headers = [("cookie", harness.cookie)]
    assert asyncio.run(asgi_request(disabled, BASE + PREVIEW, headers=headers))[0] == 404
    assert asyncio.run(asgi_request(enabled, BASE + PREVIEW, headers=headers))[0] == 200


def test_protected_review_screen_and_session_refresh():
    harness = Harness()
    status, headers, html = harness.request("/review?run=" + RUN)
    assert status == 200 and "Choose what feeds your analysis" in html
    assert 'id="confirm"' in html and 'id="pending"' in html
    assert "__CONFIG__" not in html and "__SCRIPT__" not in html
    assert "box-shadow:none" in html
    assert headers["cache-control"] == "no-store, private"
    status, _, session = harness.request("/session")
    assert status == 200 and session["actor_id"] == ACTOR
    assert session["csrf"] == harness.envelope.csrf_token
    assert harness.request("/session?unexpected=1")[0] == 400
    status, _, html = harness.request("/review?run=" + RUN, cookie=False)
    assert status == 401 and 'href="/auth/sign-in"' in html
    harness.domain.failure = ActivationError("permission_required")
    status, _, html = harness.request("/review?run=" + RUN)
    assert status == 403 and "Version review unavailable" in html
    assert harness.request("/session")[0] == 403
