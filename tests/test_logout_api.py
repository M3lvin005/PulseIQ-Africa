"""Native sign-out requires request integrity and committed audited revocation."""

import asyncio
import re
from dataclasses import replace
from datetime import timedelta
from urllib.parse import urlencode
from uuid import UUID, uuid4

import pytest

from pulseiq.http_security import HttpSecurityPolicy
from pulseiq.identity import Role, SessionAdministrationService
from pulseiq.identity.web import BrowserSessionCodec, BrowserSessionKey, BrowserSessionPolicy
from pulseiq.logout_api import LogoutRequestServices, create_logout_application
from pulseiq.rate_limit import InMemoryRateLimitStore, RateLimitPolicy, RateLimitScope, RateLimitService
from test_activation_api import asgi_request
from test_saved_cases import NOW, SCOPE
from test_saved_cases import Harness as IdentityHarness

ORIGIN = "https://app.pulseiq.africa"


class Harness:
    def __init__(self, *, limit=100, fail=False):
        self.identity = IdentityHarness()
        self.actor = replace(self.identity.actors[Role.ANALYST], expires_at=NOW + timedelta(minutes=20))
        self.codec = BrowserSessionCodec(
            BrowserSessionKey("one", b"a" * 32, b"b" * 32), policy=BrowserSessionPolicy(frozenset({ORIGIN}))
        )
        envelope = self.codec.issue(self.actor, now=NOW)
        self.cookie = envelope.set_cookie.split(";", 1)[0]
        self.csrf = envelope.csrf_token
        self.base = f"/api/v1/organizations/{SCOPE.organization_id}/workspaces/{SCOPE.workspace_id}/logout"
        administration = SessionAdministrationService(
            self.identity.sessions, clock=lambda: NOW, event_id_factory=lambda: str(uuid4())
        )
        if fail:

            def failure(command):
                raise RuntimeError("Private database failure details.")

            administration.logout = failure
        self.app = create_logout_application(
            services=lambda actor, scope: LogoutRequestServices(
                self.identity.sessions, self.identity.members, administration
            ),
            sessions=self.codec,
            clock=lambda: NOW,
            security=HttpSecurityPolicy(ORIGIN, frozenset({ORIGIN})),
            limits=RateLimitService(
                InMemoryRateLimitStore(),
                subject_pepper=b"c" * 32,
                clock=lambda: NOW,
                policies={scope: RateLimitPolicy(limit, timedelta(minutes=1)) for scope in RateLimitScope},
            ),
        )

    def request(self, *, method="GET", body=b"", headers=None, path=None):
        return asyncio.run(
            asgi_request(
                self.app,
                path or self.base,
                method=method,
                body=body,
                headers=headers if headers is not None else [("cookie", self.cookie)],
            )
        )

    def post(self, *, fields=None, headers=None, body=None):
        return self.request(
            method="POST",
            body=body
            if body is not None
            else urlencode(fields if fields is not None else {"csrf": self.csrf, "request_id": str(uuid4())}).encode(),
            headers=headers if headers is not None else self.write_headers(),
        )

    def write_headers(self):
        return [
            ("cookie", self.cookie),
            ("origin", ORIGIN),
            ("content-type", "application/x-www-form-urlencoded"),
            ("sec-fetch-site", "same-origin"),
        ]

    def current(self):
        return self.identity.sessions.find_active_session(
            session_id=self.actor.session_id, actor_id=self.actor.actor_id, active_at=NOW
        )


def test_get_is_confirmation_only_and_native_post_revokes_then_clears_cookie() -> None:
    harness = Harness()
    status, headers, markup = harness.request()
    assert status == 200 and harness.current() is not None and "set-cookie" not in headers
    assert "no-store" in headers["cache-control"] and "unsafe-inline" not in headers["content-security-policy"]
    assert '<form action="' + harness.base + '" method="post">' in markup
    csrf = re.search(r'name="csrf" value="([^"]+)"', markup).group(1)
    request_id = re.search(r'name="request_id" value="([^"]+)"', markup).group(1)
    status, headers, markup = harness.post(fields={"csrf": csrf, "request_id": request_id})
    assert status == 200 and "Signed out" in markup and harness.current() is None
    assert "Max-Age=0" in headers["set-cookie"] and "HttpOnly" in headers["set-cookie"]
    assert "Secure" in headers["set-cookie"] and "SameSite=Strict" in headers["set-cookie"]
    assert len(harness.identity.sessions._audit_events) == 1
    audit = harness.identity.sessions._audit_events[0]
    assert audit.target_id == harness.actor.session_id and audit.actor_id == harness.actor.actor_id
    assert audit.organization_id == SCOPE.organization_id and audit.workspace_id == SCOPE.workspace_id
    assert harness.post()[0] == 401


@pytest.mark.parametrize(
    "fields",
    [
        {"csrf": "wrong", "request_id": str(UUID(int=1))},
        {"csrf": "", "request_id": str(UUID(int=1))},
        {"csrf": "placeholder", "request_id": "bad"},
        {"csrf": "placeholder", "request_id": str(UUID(int=1)), "session_id": str(UUID(int=9))},
    ],
)
def test_invalid_form_never_revokes_or_clears_cookie(fields) -> None:
    harness = Harness()
    status, headers, _ = harness.post(fields=fields)
    assert status in (400, 403) and "set-cookie" not in headers and harness.current() is not None


def test_origin_csrf_fetch_site_and_duplicate_headers_fail_closed() -> None:
    harness = Harness()
    base = harness.write_headers()
    for headers in (
        [entry for entry in base if entry[0] != "origin"],
        [(key, "https://evil.example" if key == "origin" else value) for key, value in base],
        [(key, "cross-site" if key == "sec-fetch-site" else value) for key, value in base],
        [*base, ("cookie", harness.cookie)],
    ):
        status, headers, _ = harness.post(headers=headers)
        assert status in (400, 403) and "set-cookie" not in headers
    assert harness.current() is not None


@pytest.mark.parametrize("body", [b"csrf=a&csrf=b", b"csrf=%ZZ&request_id=a", b"csrf=%FF&request_id=a", b"x" * 2049])
def test_bounded_strict_form_parsing(body) -> None:
    harness = Harness()
    status, headers, _ = harness.post(body=body)
    assert status in (400, 413) and "set-cookie" not in headers and harness.current() is not None


def test_failed_commit_does_not_clear_cookie_or_claim_logout() -> None:
    harness = Harness(fail=True)
    status, headers, markup = harness.post()
    assert status == 503 and "set-cookie" not in headers and harness.current() is not None
    assert "Private database" not in markup and "could not be confirmed" in markup


def test_unauthenticated_wrong_workspace_queries_methods_and_limits() -> None:
    harness = Harness()
    assert harness.request(headers=[])[0] == 401
    wrong = harness.base.replace(SCOPE.workspace_id, str(UUID(int=999)))
    assert harness.request(path=wrong)[0] == 403
    assert harness.request(path=harness.base + "?session_id=someone-else")[0] == 400
    assert harness.request(method="DELETE")[0] == 405
    limited = Harness(limit=1)
    assert limited.request()[0] == 200
    status, headers, _ = limited.post()
    assert status == 429 and "retry-after" in headers and "set-cookie" not in headers
