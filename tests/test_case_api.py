"""Authenticated saved-case route and recovery acceptance without provider bypasses."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest

from pulseiq.case_api import CaseRequestServices, create_case_application
from pulseiq.cases import CaseAssignee, CaseListEntry, CaseScope, SavedCaseService
from pulseiq.datasets import ValidationEvidenceService
from pulseiq.http_security import HttpSecurityPolicy
from pulseiq.identity import Permission, Role, SessionStatus
from pulseiq.identity.authorization import ROLE_PERMISSIONS
from pulseiq.identity.web import BrowserSessionCodec, BrowserSessionKey, BrowserSessionPolicy
from pulseiq.quality_api import EvidenceCursorCodec
from pulseiq.rate_limit import InMemoryRateLimitStore, RateLimitPolicy, RateLimitScope, RateLimitService
from test_quality_api import ORIGIN
from test_quality_api import Harness as HttpHarness
from test_saved_cases import NOW, RUN, SCOPE, Evidence, Store
from test_saved_cases import Harness as DomainHarness

BASE = f"/api/v1/organizations/{SCOPE.organization_id}/workspaces/{SCOPE.workspace_id}/cases"


class Directory(Store):
    def __init__(self, harness: DomainHarness) -> None:
        super().__init__()
        self.harness = harness

    def list_cases(self, scope: CaseScope, *, after: str | None, limit: int) -> tuple[CaseListEntry, ...]:
        items = sorted(
            (item for item in self.cases.values() if item.scope == scope),
            key=lambda item: (item.created_at, item.case_id),
            reverse=True,
        )
        if after:
            moment, identifier = after.split("|", 1)
            items = [
                item for item in items if (item.created_at, item.case_id) < (datetime.fromisoformat(moment), identifier)
            ]
        return tuple(
            CaseListEntry(
                scope,
                item.case_id,
                item.created_at,
                item.validation_run_id,
                item.issue_ordinal,
                item.current.revision,
                item.current.status,
                item.current.owner_actor_id,
                "Source reviewer <script>unsafe()</script>",
                item.current.due_date,
            )
            for item in items[:limit]
        )

    def assignees(self, scope: CaseScope, *, after: str | None, limit: int) -> tuple[CaseAssignee, ...]:
        return tuple(
            sorted(
                (
                    CaseAssignee(scope, actor.actor_id, role.value, role.value)
                    for role, actor in self.harness.actors.items()
                    if Permission.CASE_ACT in ROLE_PERMISSIONS[role] and (after is None or actor.actor_id > after)
                ),
                key=lambda item: item.actor_id,
            )[:limit]
        )

    def labels(self, scope: CaseScope, actor_ids: tuple[str, ...]) -> dict[str, str]:
        return {actor_id: "Source reviewer" for actor_id in actor_ids}


class Harness(HttpHarness):
    def __init__(self, *, rate_limit: int = 100, outcomes_enabled: bool = False) -> None:
        self.base = BASE
        self.now = NOW
        self.domain = DomainHarness()
        self.store = Directory(self.domain)
        self.service = SavedCaseService(
            self.store,
            self.domain.auth,
            self.domain.members,
            ValidationEvidenceService(Evidence(), self.domain.auth),
            clock=lambda: self.now,
            directory=self.store,
        )
        self.codec = BrowserSessionCodec(
            BrowserSessionKey("one", b"a" * 32, b"b" * 32), policy=BrowserSessionPolicy(frozenset({ORIGIN}))
        )
        self.cursors = EvidenceCursorCodec(b"c" * 32, clock=lambda: self.now)
        self.app = create_case_application(
            services=lambda actor, scope: CaseRequestServices(self.domain.sessions, self.service),
            sessions=self.codec,
            cursors=self.cursors,
            limits=RateLimitService(
                InMemoryRateLimitStore(),
                subject_pepper=b"d" * 32,
                clock=lambda: self.now,
                policies={scope: RateLimitPolicy(rate_limit, timedelta(minutes=1)) for scope in RateLimitScope},
            ),
            security=HttpSecurityPolicy(ORIGIN, frozenset({ORIGIN})),
            clock=lambda: self.now,
            outcomes_enabled=outcomes_enabled,
        )
        self.as_role(Role.ANALYST)

    def as_role(self, role: Role) -> None:
        self.actor = replace(self.domain.actors[role], expires_at=self.now + timedelta(minutes=10))
        self.envelope = self.codec.issue(self.actor, now=self.now)
        self.cookie = self.envelope.set_cookie.split(";", 1)[0]

    def post(
        self,
        suffix: str = "",
        *,
        payload: dict[str, Any] | None = None,
        key: str | None = None,
        body: bytes | None = None,
        headers: list[tuple[str, str]] | None = None,
    ) -> tuple[int, dict[str, str], Any]:
        fields = payload or {
            "validation_run_id": RUN,
            "issue_ordinal": 1,
            "reason": "Investigate the immutable source evidence.",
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
                ("idempotency-key", key or str(uuid4())),
            ],
            body=body if body is not None else json.dumps(fields).encode(),
        )


def test_create_read_start_and_replay_preserves_original_response_after_later_actions() -> None:
    harness = Harness()
    status, headers, created = harness.post()
    assert status == 200 and created["revision"] == 1
    assert headers["cache-control"] == "no-store, private"
    assert headers["x-content-type-options"] == "nosniff"
    identifier = created["case_id"]
    status, _, metadata = harness.request("/" + identifier)
    assert status == 200 and set(metadata["actions"]) == {"note", "start"}
    assert metadata["case"]["current"]["actor_id"] == harness.actor.actor_id
    assert "events" not in metadata["case"]
    key = str(uuid4())
    start = {"expected_revision": 1, "action": "start", "reason": "Started reviewing the source finding."}
    assert harness.post("/" + identifier + "/events", payload=start, key=key)[2]["revision"] == 2
    note = {"expected_revision": 2, "action": "note", "reason": "Compared source records and recorded the follow-up."}
    assert harness.post("/" + identifier + "/events", payload=note)[2]["revision"] == 3
    assert harness.post("/" + identifier + "/events", payload=start, key=key)[2]["revision"] == 2
    conflict = harness.post(
        "/" + identifier + "/events", payload={**start, "reason": "Another reason for this same request key."}, key=key
    )
    assert conflict[0] == 409 and conflict[2]["error"]["code"] == "case_request_conflict"
    assert len(harness.store.audit) == 3


def test_outcome_navigation_is_enabled_only_for_composed_component() -> None:
    for enabled in (False, True):
        harness = Harness(outcomes_enabled=enabled)
        identifier = harness.post()[2]["case_id"]
        status, _, html = harness.request("/" + identifier + "/review")
        assert status == 200
        assert ("Compare saved outcomes" in html) is enabled
        assert "__OUTCOME_LINK__" not in html


def test_independent_resolution_member_selection_and_paged_history() -> None:
    harness = Harness()
    identifier = harness.post()[2]["case_id"]
    harness.post(
        "/" + identifier + "/events",
        payload={"expected_revision": 1, "action": "start", "reason": "Started source follow-up work."},
    )
    harness.as_role(Role.RISK_REVIEWER)
    status, _, page = harness.request("/assignees?limit=1")
    assert status == 200 and len(page["items"]) == 1 and page["next_cursor"]
    assert harness.request("?cursor=" + page["next_cursor"])[0] == 400
    assert harness.request("/assignees?cursor=" + page["next_cursor"])[0] == 200
    harness.as_role(Role.APPROVER)
    assert harness.request("/assignees")[0] == 403
    status, _, metadata = harness.request("/" + identifier)
    assert status == 200 and metadata["actions"] == ["resolve"]
    result = harness.post(
        "/" + identifier + "/events",
        payload={
            "expected_revision": 2,
            "action": "resolve",
            "reason": "Independent review confirms the recorded follow-up.",
            "disposition": "data_correction_requested",
        },
    )
    assert result[0] == 200 and result[2]["revision"] == 3
    status, _, page = harness.request("/" + identifier + "/events?limit=1")
    assert status == 200 and page["items"][0]["revision"] == 1 and page["next_cursor"]
    status, _, next_page = harness.request("/" + identifier + "/events?limit=1&cursor=" + page["next_cursor"])
    assert status == 200 and next_page["items"][0]["revision"] == 2
    harness.as_role(Role.AUDITOR)
    assert harness.request("/" + identifier + "/events?cursor=" + page["next_cursor"])[0] == 400
    assert harness.post()[0] == 403


def test_directory_cursor_is_actor_bound_and_html_pages_are_protected() -> None:
    harness = Harness()
    for _ in range(3):
        assert harness.post()[0] == 200
    status, _, page = harness.request("?limit=1")
    assert status == 200 and len(page["items"]) == 1 and page["next_cursor"]
    assert harness.request("?limit=1&cursor=" + page["next_cursor"])[0] == 200
    status, headers, html = harness.request("/review")
    assert status == 200 and "Saved investigations" in html and "nonce-" in headers["content-security-policy"]
    assert "Retry the same request" in html and "innerHTML" not in html
    assert harness.request("/review?run=" + RUN + "&issue=1")[0] == 200
    assert harness.request("/review?run=" + RUN + "&issue=2")[0] == 404
    harness.as_role(Role.AUDITOR)
    assert harness.request("?cursor=" + page["next_cursor"])[0] == 400
    assert harness.request("/review?run=" + RUN + "&issue=1")[0] == 403
    assert harness.request("/review", cookie=False)[0] == 401


def test_session_refresh_is_authenticated_scoped_and_returns_fresh_csrf_for_the_current_actor() -> None:
    harness = Harness()
    status, headers, session = harness.request("/session")
    assert status == 200 and session["actor_id"] == harness.actor.actor_id
    assert session["csrf_token"] == harness.envelope.csrf_token
    assert headers["cache-control"] == "no-store, private"
    assert harness.request("/session", cookie=False)[0] == 401
    assert harness.request("/session?extra=1")[0] == 400
    assert harness.post("/session")[0] == 405


@pytest.mark.parametrize(
    "suffix,method,status",
    [
        ("?limit=0", "GET", 400),
        ("?limit=1&limit=2", "GET", 400),
        ("?unknown=1", "GET", 400),
        ("/not-a-uuid", "GET", 400),
        ("", "DELETE", 405),
        ("", "HEAD", 405),
        ("/review", "POST", 405),
        ("/assignees/events", "GET", 404),
    ],
)
def test_request_shapes_and_methods_are_strict(suffix: str, method: str, status: int) -> None:
    assert Harness().request(suffix, method=method)[0] == status


@pytest.mark.parametrize(
    "body",
    [
        b'{"reason":"Inspect the source","reason":"Changed reason"}',
        b"[]",
        b'{"validation_run_id":"x","issue_ordinal":NaN,"reason":"Inspect the source"}',
        b'{"validation_run_id":"x","issue_ordinal":true,"reason":"Inspect the source"}',
    ],
)
def test_invalid_or_ambiguous_json_does_not_create_cases(body: bytes) -> None:
    harness = Harness()
    assert harness.post(body=body)[0] == 400
    assert not harness.store.cases


def test_integrity_rate_limit_storage_failures_and_revocation_fail_closed() -> None:
    harness = Harness()
    assert harness.post(headers=[("origin", ORIGIN), ("content-type", "application/json")])[0] == 403
    assert (
        harness.post(headers=[("origin", "https://evil.example"), ("x-csrf-token", harness.envelope.csrf_token)])[0]
        == 403
    )
    assert harness.request("", headers=[("cookie", harness.cookie)])[0] == 400
    assert harness.post(body=b"x" * 8193)[0] == 413
    harness.store.fail_audit = True
    failure = harness.post()
    assert failure[0] == 503 and "Audit sink" not in str(failure[2]) and not harness.store.cases
    limited = Harness(rate_limit=1)
    assert limited.request("")[0] == 200
    assert limited.request("")[0] == 429
    actor = harness.actor
    session = harness.domain.sessions.find_active_session(
        session_id=actor.session_id, actor_id=actor.actor_id, active_at=NOW
    )
    assert session is not None
    harness.store.fail_audit = False
    harness.post()
    harness.domain.sessions.save_session_revocation(
        replace(session, status=SessionStatus.REVOKED, revision=2, revoked_at=NOW),
        replace(harness.store.audit[0], target_id=actor.session_id),
        expected_revision=1,
    )
    assert harness.request("")[0] == 401
