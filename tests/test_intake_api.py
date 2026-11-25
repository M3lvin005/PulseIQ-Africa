"""Strict optional saved intake boundaries without object-store/network calls."""

import asyncio
import base64
import json
from datetime import timedelta

import pytest

from pulseiq.http_security import HttpSecurityPolicy
from pulseiq.identity import InMemorySessionRepository, SessionRecord, SessionStatus
from pulseiq.intake import IntakeError, IntakeScope
from pulseiq.intake_api import IntakeRequestServices, create_intake_application
from pulseiq.rate_limit import InMemoryRateLimitStore, RateLimitPolicy, RateLimitScope, RateLimitService
from test_activation_api import (
    ACTOR,
    DATASET,
    KEY,
    NOW,
    ORG,
    ORIGIN,
    SESSION,
    VERSION,
    WORKSPACE,
    asgi_request,
)
from test_activation_api import (
    Harness as SessionHarness,
)

BASE = f"/api/v1/organizations/{ORG}/workspaces/{WORKSPACE}/intake"
UPLOAD_ORIGIN = "https://private-quarantine.s3.eu-west-1.amazonaws.com"


class Operations:
    def __init__(self):
        self.calls = []
        self.failure = None
        self.upload_url = UPLOAD_ORIGIN + "/"

    def check_access(self, actor, scope):
        if self.failure:
            raise self.failure
        assert scope == IntakeScope(ORG, WORKSPACE)
        self.calls.append(("access", actor.actor_id))

    def begin(self, command):
        if self.failure:
            raise self.failure
        self.calls.append(("begin", command))
        return {
            "dataset_id": command.dataset_id,
            "dataset_version_id": VERSION,
            "status": "upload_pending",
            "upload": {
                "url": self.upload_url,
                "fields": {
                    "key": f"quarantine/{ORG}/{WORKSPACE}/{command.dataset_id}/{VERSION}/original.csv",
                    "x-amz-checksum-sha256": base64.b64encode(bytes.fromhex(command.checksum_sha256)).decode("ascii"),
                },
                "expires_at": NOW.isoformat(),
            },
        }

    def complete(self, command):
        self.calls.append(("complete", command))
        return {"dataset_version_id": command.dataset_version_id, "status": "uploaded"}

    def confirm(self, command):
        self.calls.append(("confirm", command))
        return {"dataset_version_id": command.dataset_version_id, "status": "validating"}

    def status(self, actor, scope, version):
        self.check_access(actor, scope)
        return {"versions": []} if version is None else {"dataset_version_id": version, "status": "scanning"}


class Harness(SessionHarness):
    def __init__(self, *, limit=100, active=True):
        super().__init__()
        self.operations = Operations()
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
        self.app = create_intake_application(
            services=lambda actor, scope: IntakeRequestServices(self.sessions, self.operations),
            sessions=self.codec,
            limits=RateLimitService(
                InMemoryRateLimitStore(),
                subject_pepper=b"d" * 32,
                clock=lambda: NOW,
                policies={scope: RateLimitPolicy(limit, timedelta(minutes=1)) for scope in RateLimitScope},
            ),
            security=HttpSecurityPolicy(ORIGIN, frozenset({ORIGIN})),
            clock=lambda: NOW,
            upload_origin=UPLOAD_ORIGIN,
        )

    def request(self, suffix="/status", *, method="GET", headers=(), body=b"", cookie=True):
        headers = ([("cookie", self.cookie)] if cookie else []) + list(headers)
        return asyncio.run(asgi_request(self.app, BASE + suffix, method=method, headers=headers, body=body))

    def post(self, resource="reserve", payload=None, headers=None, body=None):
        payload = (
            payload
            if payload is not None
            else {
                "dataset_id": DATASET,
                "source_filename": "business.csv",
                "content_length": 100,
                "checksum_sha256": "a" * 64,
                "save_confirmed": True,
            }
        )
        return self.request(
            "/" + resource,
            method="POST",
            headers=headers
            if headers is not None
            else [
                ("origin", ORIGIN),
                ("x-csrf-token", self.envelope.csrf_token),
                ("content-type", "application/json"),
                ("idempotency-key", KEY),
            ],
            body=body if body is not None else json.dumps(payload).encode(),
        )


def test_review_opt_in_and_exact_storage_csp_are_scoped_to_html():
    h = Harness()
    status, headers, html = h.request("/review")
    assert status == 200 and "Nothing has been uploaded" in html and "retention" in html
    assert "connect-src 'self' " + UPLOAD_ORIGIN in headers["content-security-policy"]
    assert "form-action 'self'" in headers["content-security-policy"]
    assert headers["cache-control"] == "no-store, private"
    assert "__CONFIG__" not in html and "__NONCE__" not in html
    status, headers, data = h.request("/session")
    assert status == 200 and data["actor_id"] == ACTOR and data["csrf"] == h.envelope.csrf_token
    assert UPLOAD_ORIGIN not in headers["content-security-policy"]
    assert h.request()[2] == {"versions": []}
    assert h.request("/status?version=" + VERSION)[2]["status"] == "scanning"


def test_reservation_completion_and_explicit_mapping_use_exact_scoped_commands():
    h = Harness()
    status, _, data = h.post()
    assert status == 200 and data["dataset_version_id"] == VERSION
    command = h.operations.calls[-1][1]
    assert command.request_id == KEY and command.actor.actor_id == ACTOR and command.dataset_id == DATASET
    assert command.content_type == "text/csv"
    assert h.post("complete", {"dataset_version_id": VERSION})[2]["status"] == "uploaded"
    fields = [
        {
            "source_column": "Transaction",
            "normalized_column": "transaction",
            "concept": "transaction_id",
            "target_type": "string",
            "nullable": False,
            "unit": "identifier",
            "currency_mode": "not_applicable",
            "currency_code": None,
            "period": "not_applicable",
            "amount_direction": "not_applicable",
            "time_semantics": "not_applicable",
        }
    ]
    payload = {
        "dataset_version_id": VERSION,
        "schema_fingerprint": "b" * 64,
        "fields": fields,
        "reason": "Reviewed identifiers and their business meaning.",
        "semantics_confirmed": True,
    }
    assert h.post("mapping", payload)[2]["status"] == "validating"
    assert h.operations.calls[-1][1].fields[0].concept.value == "transaction_id"
    fields[0]["nullable"] = "false"
    assert h.post("mapping", payload)[0] == 400
    fields[0]["nullable"] = False
    fields[0]["target_type"] = "decimal"
    assert h.post("mapping", payload)[0] == 400


@pytest.mark.parametrize(
    "change",
    [
        {"save_confirmed": False},
        {"save_confirmed": 1},
        {"source_filename": "../file.csv"},
        {"source_filename": "business.xlsx"},
        {"content_length": True},
        {"content_length": 10485761},
        {"checksum_sha256": "A" * 64},
        {"dataset_id": "not-a-uuid"},
        {"unknown": "field"},
    ],
)
def test_invalid_or_unconfirmed_saved_file_never_reaches_service(change):
    h = Harness()
    payload = {
        "dataset_id": DATASET,
        "source_filename": "file.csv",
        "content_length": 10,
        "checksum_sha256": "a" * 64,
        "save_confirmed": True,
        **change,
    }
    assert h.post(payload=payload)[0] == 400
    assert not h.operations.calls


def test_missing_revoked_ambiguous_and_cross_origin_access_denied():
    h = Harness()
    assert h.request(cookie=False)[0] == 401
    assert h.request(headers=[("cookie", h.cookie)])[0] == 400
    assert Harness(active=False).request()[0] == 401
    assert h.post(headers=[("origin", "https://attacker.example")])[0] == 403
    assert (
        h.post(headers=[("origin", ORIGIN), ("content-type", "application/json"), ("idempotency-key", KEY)])[0] == 403
    )
    assert not h.operations.calls
    h.operations.failure = IntakeError("intake_access_denied")
    assert h.request("/review")[0] == 403


def test_unknown_queries_duplicate_nonfinite_oversize_and_methods_rejected():
    h = Harness()
    for suffix in (
        "/review?x=y",
        "/session?version=" + VERSION,
        "/status?version=x",
        "/status?version=" + VERSION + "&version=" + VERSION,
    ):
        assert h.request(suffix)[0] == 400
    assert h.request("/reserve")[0] == 405
    assert h.request("/status", method="POST")[0] == 405
    assert h.post(body=b'{"x":1,"x":2}')[0] == 400
    assert h.post(body=b'{"save_confirmed":NaN}')[0] == 400
    assert h.post(body=b" " * 131073)[0] == 413
    assert (
        h.post(headers=[("origin", ORIGIN), ("x-csrf-token", h.envelope.csrf_token), ("content-type", "text/plain")])[0]
        == 415
    )
    assert not h.operations.calls


def test_untrusted_storage_endpoint_and_internal_errors_are_not_exposed():
    h = Harness()
    h.operations.upload_url = "https://attacker.example/upload"
    assert h.post()[0] == 503
    h.operations.failure = RuntimeError("private-connection-secret")
    status, _, body = h.post()
    assert status == 503 and "private" not in str(body)
    h.operations.failure = IntakeError("intake_request_conflict")
    assert h.post()[0] == 409


def test_rate_limit_and_preflight_are_bounded():
    h = Harness(limit=1)
    assert h.request()[0] == 200
    assert h.request()[0] == 429
    assert h.request(method="OPTIONS", headers=[("origin", ORIGIN)])[0] == 200
    assert h.request(method="OPTIONS")[0] == 403


@pytest.mark.parametrize(
    "origin",
    [
        "http://storage.example",
        "https://storage.example/path",
        "https://user@storage.example",
        "https://storage.example:443",
        "https://storage.example?x=1",
        "https://storage.example;script-src *",
    ],
)
def test_upload_origin_must_be_exact_trusted_origin(origin):
    h = Harness()
    with pytest.raises(ValueError):
        create_intake_application(
            services=lambda actor, scope: None,
            sessions=h.codec,
            limits=None,
            security=HttpSecurityPolicy(ORIGIN, frozenset({ORIGIN})),
            clock=lambda: NOW,
            upload_origin=origin,
        )
