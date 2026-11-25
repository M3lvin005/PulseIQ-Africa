"""Protected retained reports with real service rules and native form recovery."""

import asyncio
import json
import re
from dataclasses import replace
from datetime import timedelta
from urllib.parse import urlencode
from uuid import UUID

import pytest

from pulseiq.http_security import HttpSecurityPolicy
from pulseiq.identity import MembershipStatus, Role
from pulseiq.identity.web import BrowserSessionCodec, BrowserSessionKey, BrowserSessionPolicy
from pulseiq.rate_limit import InMemoryRateLimitStore, RateLimitPolicy, RateLimitScope, RateLimitService
from pulseiq.saved_report_api import SavedReportRequestServices, create_saved_report_application
from test_activation_api import asgi_request
from test_saved_analysis import ACTIVATION, CAPABILITY, NOW, SCOPE
from test_saved_reports import KEY, setup

ORIGIN = "https://app.pulseiq.africa"


class Harness:
    def __init__(self, limit=100):
        self.domain = setup()
        self.base = (
            f"/api/v1/organizations/{SCOPE.organization_id}/workspaces/{SCOPE.workspace_id}"
            f"/datasets/{SCOPE.dataset_id}/reports"
        )
        self.workspace_base = f"/api/v1/organizations/{SCOPE.organization_id}/workspaces/{SCOPE.workspace_id}/reports"
        self.codec = BrowserSessionCodec(
            BrowserSessionKey("one", b"a" * 32, b"b" * 32), policy=BrowserSessionPolicy(frozenset({ORIGIN}))
        )
        self.envelope = self.codec.issue(self.domain.f.actor, now=NOW)
        self.cookie = self.envelope.set_cookie.split(";", 1)[0]
        self.app = create_saved_report_application(
            services=lambda actor, scope: SavedReportRequestServices(self.domain.sessions, self.domain.service),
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

    def request(self, suffix="", *, method="GET", body=b"", headers=None, workspace=False):
        return asyncio.run(
            asgi_request(
                self.app,
                (self.workspace_base if workspace else self.base) + suffix,
                method=method,
                body=body,
                headers=headers if headers is not None else [("cookie", self.cookie)],
            )
        )

    def fields(self):
        return {"capability": CAPABILITY.value, "activation": ACTIVATION, "revision": 1}

    def headers(self):
        return [
            ("cookie", self.cookie),
            ("origin", ORIGIN),
            ("content-type", "application/json"),
            ("x-csrf-token", self.envelope.csrf_token),
            ("idempotency-key", KEY),
        ]

    def post(self, fields=None, headers=None, body=None):
        return self.request(
            method="POST",
            body=json.dumps(fields if fields is not None else self.fields()).encode() if body is None else body,
            headers=headers if headers is not None else self.headers(),
        )


def _raw_get(app, path: str, cookie: str):
    async def run():
        sent = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            sent.append(message)

        route_path, _, query = path.partition("?")
        await app(
            {
                "type": "http",
                "method": "GET",
                "path": route_path,
                "query_string": query.encode(),
                "headers": [(b"cookie", cookie.encode())],
            },
            receive,
            send,
        )
        start = sent[0]
        headers = {k.decode(): v.decode() for k, v in start["headers"]}
        payload = b"".join(m.get("body", b"") for m in sent[1:])
        return start["status"], headers, payload

    return asyncio.run(run())


def test_exact_report_saved_replayed_listed_and_downloaded_with_original_nonce():
    h = Harness()
    status, headers, result = h.post()
    assert status == 200 and "no-store" in headers["cache-control"]
    identifier = result["report_id"]
    assert h.post()[2] == result and len(h.domain.store.values) == 1
    stored = h.domain.store.values[identifier]
    h.domain.f.loaded.active.decision.revision = 2
    status, headers, html = h.request(f"/{identifier}/download")
    assert status == 200 and html == stored.document_html
    assert "nonce-" + stored.document_nonce in headers["content-security-policy"]
    assert "attachment" in headers["content-disposition"]
    pdf_status, pdf_headers, pdf_body = _raw_get(h.app, f"{h.base}/{identifier}/download?format=pdf", h.cookie)
    assert pdf_status == 200 and pdf_headers["content-type"] == "application/pdf"
    assert pdf_headers["content-disposition"].endswith('.pdf"')
    assert pdf_body.startswith(b"%PDF-")
    json_status, json_headers, json_body = h.request(f"/{identifier}/download?format=json")
    assert json_status == 200 and json_headers["content-disposition"].endswith('.json"')
    assert json_body["lineage"]["activation_id"] == ACTIVATION
    assert h.request(f"/{identifier}/download?format=xml")[0] == 400
    assert h.request(f"/{identifier}/download?unexpected=1")[0] == 400
    assert h.request()[2]["reports"][0]["snapshot_sha256"] == stored.snapshot_sha256
    assert "document_html" not in h.request()[2]["reports"][0]


def test_native_review_confirms_then_saves_without_get_mutation():
    h = Harness()
    query = urlencode(h.fields())
    status, _, markup = h.request("/review?" + query)
    assert status == 200 and not h.domain.store.values
    fields = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]+)">', markup))
    assert set(fields) == {"capability", "activation", "revision", "csrf", "request_id", "actor_id"}
    headers = [("cookie", h.cookie), ("origin", ORIGIN), ("content-type", "application/x-www-form-urlencoded")]
    status, _, markup = h.post(headers=headers, body=urlencode(fields).encode())
    assert status == 200 and "Report saved" in markup and len(h.domain.store.values) == 1
    assert h.post(headers=headers, body=urlencode(fields).encode())[0] == 200
    assert len(h.domain.store.values) == 1


def test_unknown_native_commit_result_preserves_same_key_and_author_for_retry():
    h = Harness()
    fields = {**h.fields(), "csrf": h.envelope.csrf_token, "request_id": KEY, "actor_id": h.domain.f.actor.actor_id}
    headers = [("cookie", h.cookie), ("origin", ORIGIN), ("content-type", "application/x-www-form-urlencoded")]
    h.domain.store.fail = True
    status, _, markup = h.post(headers=headers, body=urlencode(fields).encode())
    assert status == 503 and f'value="{KEY}"' in markup and f'value="{fields["actor_id"]}"' in markup
    assert not h.domain.store.values
    h.domain.store.fail = False
    assert h.post(headers=headers, body=urlencode(fields).encode())[0] == 200
    assert len(h.domain.store.values) == 1
    fields["actor_id"] = str(UUID(int=777))
    assert h.post(headers=headers, body=urlencode(fields).encode())[0] == 403


def test_auditor_discovers_workspace_history_without_dataset_analysis_access():
    h = Harness()
    result = h.post()[2]
    h.domain.members._memberships[h.domain.member.membership_id] = replace(h.domain.member, role=Role.AUDITOR)
    status, _, html = h.request("/review", workspace=True)
    assert status == 200 and f"/{result['report_id']}/download" in html
    assert h.request(workspace=True)[2]["reports"][0]["report_id"] == result["report_id"]
    assert h.post()[0] == 403
    assert h.request(f"/{result['report_id']}/download")[0] == 200
    h.domain.members._memberships[h.domain.member.membership_id] = replace(
        h.domain.member, status=MembershipStatus.REVOKED, revoked_at=NOW
    )
    assert h.request("/review", workspace=True)[0] == 403


@pytest.mark.parametrize("body", [b"[]", b"null", b'{"revision":NaN}', b'{"revision":1,"revision":2}', b"x" * 8193])
def test_invalid_json_and_body_bounds_are_rejected(body):
    h = Harness()
    assert h.post(body=body)[0] in (400, 413)
    assert not h.domain.store.values


def test_schema_csrf_origin_session_and_selection_are_strict():
    h = Harness()
    assert h.request(headers=[])[0] == 401
    assert (
        h.post(headers=[("cookie", h.cookie), ("content-type", "application/json"), ("idempotency-key", KEY)])[0] == 403
    )
    assert h.post(headers=[*h.headers(), ("origin", ORIGIN)])[0] == 400
    assert h.post(headers=[(k, "https://evil.invalid" if k == "origin" else v) for k, v in h.headers()])[0] == 403
    assert h.post({**h.fields(), "dataframe": []})[0] == 400
    assert h.post({**h.fields(), "revision": True})[0] == 400
    assert h.post({**h.fields(), "revision": 2})[0] == 409
    assert h.request("?limit=0")[0] == 400
    assert h.request("?after=bad")[0] == 400
    assert h.request("?limit=1&limit=2")[0] == 400
    assert h.request("/review?capability=transaction_analytics")[0] == 400
    assert h.request("/session")[2]["actor_id"] == h.domain.f.actor.actor_id
    assert h.request("/session?x=1")[0] == 400
    assert h.request(method="DELETE")[0] == 405
    assert h.request(method="POST", workspace=True)[0] == 405


def test_rate_limits_and_not_found_do_not_create_reports():
    h = Harness(limit=1)
    assert h.request()[0] == 200
    assert h.request()[0] == 429
    h = Harness()
    assert h.request(f"/{UUID(int=333)!s}/download")[0] == 404
    assert not h.domain.store.values
