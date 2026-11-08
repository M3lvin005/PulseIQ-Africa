"""Saved outcome HTTP security and strict command boundary using real services."""

import asyncio
import json
from dataclasses import replace
from datetime import timedelta
from uuid import UUID

import pytest

from pulseiq.http_security import HttpSecurityPolicy
from pulseiq.identity.web import BrowserSessionCodec, BrowserSessionKey, BrowserSessionPolicy
from pulseiq.rate_limit import InMemoryRateLimitStore, RateLimitPolicy, RateLimitScope, RateLimitService
from pulseiq.saved_outcome_api import OutcomeRequestServices, create_saved_outcome_application
from test_activation_api import asgi_request
from test_saved_cases import NOW, SCOPE
from test_saved_outcomes import setup

ORIGIN = "https://app.pulseiq.africa"


class Harness:
    def __init__(self, limit: int = 100) -> None:
        self.domain, self.store, self.sources, self.service, self.command = setup()
        self.base = (
            f"/api/v1/organizations/{SCOPE.organization_id}/workspaces/{SCOPE.workspace_id}"
            f"/cases/{self.command.case_id}/outcomes"
        )
        self.codec = BrowserSessionCodec(
            BrowserSessionKey("one", b"a" * 32, b"b" * 32),
            policy=BrowserSessionPolicy(frozenset({ORIGIN}), maximum_session_age=timedelta(hours=1)),
        )
        envelope = self.codec.issue(replace(self.command.actor, expires_at=NOW + timedelta(minutes=50)), now=NOW)
        self.cookie = envelope.set_cookie.split(";", 1)[0]
        self.csrf = envelope.csrf_token
        self.app = create_saved_outcome_application(
            services=lambda actor, scope: OutcomeRequestServices(
                self.domain.sessions, self.domain.service, self.service
            ),
            sessions=self.codec,
            security=HttpSecurityPolicy(ORIGIN, frozenset({ORIGIN})),
            clock=lambda: NOW,
            limits=RateLimitService(
                InMemoryRateLimitStore(),
                subject_pepper=b"c" * 32,
                clock=lambda: NOW,
                policies={scope: RateLimitPolicy(limit, timedelta(minutes=1)) for scope in RateLimitScope},
            ),
        )

    def request(self, suffix: str = "", *, method: str = "GET", body: bytes = b"", headers=None):
        return asyncio.run(
            asgi_request(
                self.app,
                self.base + suffix,
                method=method,
                headers=headers if headers is not None else [("cookie", self.cookie)],
                body=body,
            )
        )

    def payload(self):
        command = self.command
        return {
            "action_revision": command.action_revision,
            "follow_up_run_id": command.follow_up_run_id,
            "transaction_id": command.transaction_id,
            "observed_on": command.observed_on.isoformat(),
            "minimum_follow_up_days": command.minimum_follow_up_days,
            "definition": command.definition,
            "reason": command.reason,
            "comparability_confirmed": True,
        }

    def post(self, payload=None, *, headers=None):
        return self.request(
            method="POST",
            body=json.dumps(payload if payload is not None else self.payload()).encode(),
            headers=headers if headers is not None else self.write_headers(),
        )

    def write_headers(self):
        return [
            ("cookie", self.cookie),
            ("origin", ORIGIN),
            ("x-csrf-token", self.csrf),
            ("content-type", "application/json"),
            ("idempotency-key", self.command.request_id),
        ]


def test_outcome_api_reads_writes_replays_and_safe_review() -> None:
    harness = Harness()
    status, headers, data = harness.request()
    assert status == 200 and data["can_record"] and data["observations"] == []
    assert "no-store" in headers["cache-control"]
    status, _, first = harness.post()
    assert status == 200 and first["baseline_value"] == 1 and first["follow_up_value"] == 0
    assert harness.post()[2] == first and len(harness.store.items) == 1
    status, headers, html = harness.request("/review")
    assert status == 200 and "canonical defaulted" in html and "causal impact" in html
    assert "unsafe-inline" not in headers["content-security-policy"]
    assert "<script nonce=" in html and "innerHTML" not in html
    status, _, session = harness.request("/session")
    assert status == 200 and session["actor_id"] == harness.command.actor.actor_id and session["csrf_token"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("snapshot", {}),
        ("baseline_run_id", str(UUID(int=99))),
        ("minimum_follow_up_days", True),
        ("action_revision", True),
        ("observed_on", "20261103"),
        ("comparability_confirmed", "yes"),
        ("transaction_id", 1),
    ],
)
def test_outcome_api_rejects_asserted_snapshots_unknown_fields_and_invalid_types(field, value) -> None:
    harness = Harness()
    payload = harness.payload()
    payload[field] = value
    assert harness.post(payload)[0] == 400
    assert not harness.store.items


def test_outcome_api_denies_missing_session_csrf_origin_and_ambiguous_headers() -> None:
    harness = Harness()
    assert harness.request(headers=[])[0] == 401
    headers = harness.write_headers()
    assert harness.post(headers=[entry for entry in headers if entry[0] != "x-csrf-token"])[0] == 403
    assert harness.post(headers=[(k, "https://evil.example" if k == "origin" else v) for k, v in headers])[0] == 403
    assert harness.post(headers=[*headers, ("idempotency-key", harness.command.request_id)])[0] == 400
    assert not harness.store.items


def test_outcome_api_source_unavailable_and_conflicting_retry_are_explicit() -> None:
    harness = Harness()
    assert harness.post()[0] == 200
    payload = harness.payload()
    payload["reason"] = "A changed observation reason that must conflict."
    assert harness.post(payload)[0] == 409
    other = Harness()
    other.sources.follow_up.frame["defaulted"] = None
    status, _, data = other.post()
    assert status == 422 and data["error"]["code"] == "outcome_target_unavailable"


def test_outcome_api_duplicate_json_body_limit_queries_and_rate_limits() -> None:
    harness = Harness(limit=1)
    assert harness.request()[0] == 200
    assert harness.request()[0] == 429
    harness = Harness()
    assert harness.request("?unexpected=yes")[0] == 400
    assert (
        harness.request(method="POST", body=b'{"reason":"a","reason":"b"}', headers=harness.write_headers())[0] == 400
    )
    assert harness.request(method="POST", body=b" " * 8193, headers=harness.write_headers())[0] == 413
    assert harness.request(method="DELETE")[0] == 405
