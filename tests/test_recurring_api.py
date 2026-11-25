"""Session, origin, CSRF, bounded recovery bodies and no-store source status."""

import asyncio
import json
from types import SimpleNamespace
from uuid import UUID

from pulseiq.http_security import HttpSecurityPolicy
from pulseiq.identity.web import BrowserSessionCodec, BrowserSessionKey, BrowserSessionPolicy
from pulseiq.rate_limit import InMemoryRateLimitStore, RateLimitService
from pulseiq.recurring_api import create_recurring_application
from test_activation_api import asgi_request
from test_saved_analysis import NOW, SCOPE
from test_saved_reports import setup

ORIGIN = "https://app.pulseiq.africa"


def harness(monkeypatch):
    domain = setup()
    codec = BrowserSessionCodec(
        BrowserSessionKey("one", b"a" * 32, b"b" * 32), policy=BrowserSessionPolicy(frozenset({ORIGIN}))
    )
    envelope = codec.issue(domain.f.actor, now=NOW)
    calls = []
    repository = SimpleNamespace(
        status=lambda now: {"sources": [], "history": [], "observed_at": now}, control=lambda *args: calls.append(args)
    )
    monkeypatch.setattr("pulseiq.recurring_api.PostgresIdentityRepository", lambda *args: domain.sessions)
    monkeypatch.setattr("pulseiq.recurring_api.PostgresRecurringRepository", lambda *args: repository)
    application = create_recurring_application(
        pool=None,
        sessions=codec,
        limits=RateLimitService(InMemoryRateLimitStore(), subject_pepper=b"c" * 32, clock=lambda: NOW),
        security=HttpSecurityPolicy(ORIGIN, frozenset({ORIGIN})),
        clock=lambda: NOW,
    )
    base = f"/api/v1/organizations/{SCOPE.organization_id}/workspaces/{SCOPE.workspace_id}/connections"
    headers = [
        ("cookie", envelope.set_cookie.split(";", 1)[0]),
        ("origin", ORIGIN),
        ("x-csrf-token", envelope.csrf_token),
        ("content-type", "application/json"),
    ]

    def request(resource="status", method="GET", body=b"", custom_headers=None):
        return asyncio.run(
            asgi_request(
                application,
                base + "/" + resource,
                method=method,
                body=body,
                headers=headers if custom_headers is None else custom_headers,
            )
        )

    return request, calls, headers, domain


def test_recurring_review_and_status_are_readonly_authenticated_and_private(monkeypatch):
    request, calls, _, _ = harness(monkeypatch)
    status, headers, payload = request()
    assert status == 200 and "no-store" in headers["cache-control"] and payload["sources"] == []
    status, headers, page = request("review")
    assert status == 200 and 'nonce="' in page and "nonce-" in headers["content-security-policy"]
    assert "Recurring connections" in page and not calls
    assert request(custom_headers=[])[0] in {401, 403}
    assert request("unknown")[0] == 404


def test_recurring_control_requires_csrf_origin_and_valid_bounded_schema(monkeypatch):
    request, calls, headers, _ = harness(monkeypatch)
    body = json.dumps({"connection_id": str(UUID(int=100)), "action": "retry"}).encode()
    assert request("control", "POST", body)[0] == 200 and len(calls) == 1
    assert request("control", "POST", body, [entry for entry in headers if entry[0] != "x-csrf-token"])[0] == 403
    assert (
        request(
            "control",
            "POST",
            body,
            [(name, "https://evil.invalid" if name == "origin" else value) for name, value in headers],
        )[0]
        == 403
    )
    assert request("control", "POST", b"x" * 1025)[0] == 413
    assert request("control", "POST", b'{"url":"https://evil.invalid"}')[0] == 400
    assert request("control")[0] == 405
    assert len(calls) == 1


def test_revoked_session_is_rejected_before_repository_access(monkeypatch):
    request, calls, _, domain = harness(monkeypatch)
    domain.sessions._sessions.clear()
    assert request()[0] in {401, 403}
    assert not calls
