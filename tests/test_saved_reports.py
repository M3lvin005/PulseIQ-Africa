"""Report snapshots remain immutable and independent of later source selection."""

from dataclasses import replace
from types import SimpleNamespace
from uuid import UUID

import pytest

from pulseiq.identity import (
    AuthorizationService,
    InMemoryMembershipRepository,
    InMemorySessionRepository,
    Membership,
    MembershipStatus,
    Permission,
    Role,
    SessionRecord,
    SessionStatus,
)
from pulseiq.saved_analysis import SavedAnalysisError
from pulseiq.saved_reports import SavedReportError, SavedReportService
from test_saved_analysis import ACTIVATION, CAPABILITY, NOW, SCOPE, fixture

KEY = str(UUID(int=100))


class Store:
    def __init__(self):
        self.values = {}
        self.audit = []
        self.fail = False

    def replay(self, scope, actor_id, request_id, digest):
        found = next((v for v in self.values.values() if v.scope == scope and v.request_id == request_id), None)
        if found and (found.actor_id != actor_id or found.command_sha256 != digest):
            raise SavedReportError("report_request_conflict")
        return found

    def get(self, scope, report_id):
        value = self.values.get(report_id)
        return value if value and value.scope == scope else None

    def list(self, scope, *, after, limit):
        values = sorted((v for v in self.values.values() if v.scope == scope), key=lambda v: v.report_id, reverse=True)
        if after:
            values = [v for v in values if v.report_id < after]
        return tuple(values[:limit])

    def commit(self, report, audit, *, actor):
        if self.fail:
            raise RuntimeError("Audit failed")
        self.values[report.report_id] = report
        self.audit.append(audit)
        return report

    def list_workspace(self, scope, *, after, limit):
        return tuple(
            v
            for v in self.values.values()
            if (v.scope.organization_id, v.scope.workspace_id) == (scope.organization_id, scope.workspace_id)
        )[:limit]


def setup(role=Role.ANALYST):
    f = fixture()
    member = Membership(
        str(UUID(int=99)), f.actor.actor_id, SCOPE.organization_id, SCOPE.workspace_id, role, MembershipStatus.ACTIVE
    )
    members = InMemoryMembershipRepository([member])
    sessions = InMemorySessionRepository(
        [
            SessionRecord(
                f.actor.session_id, f.actor.actor_id, f.actor.authenticated_at, f.actor.expires_at, SessionStatus.ACTIVE
            )
        ]
    )
    auth = AuthorizationService(members, sessions, clock=lambda: NOW)
    store = Store()
    service = SavedReportService(store, f.service, auth, clock=lambda: NOW)
    return SimpleNamespace(**locals())


def save(h, **kwargs):
    return h.service.save(
        h.f.actor,
        SCOPE,
        capability=CAPABILITY,
        activation_id=ACTIVATION,
        activation_revision=1,
        request_id=kwargs.pop("request_id", KEY),
        **kwargs,
    )


def test_save_loads_once_and_retains_original_bytes_after_source_changes():
    h = setup()
    report = save(h)
    assert h.f.sources.loads == 1 and h.f.sources.permission is Permission.REPORT_GENERATE
    assert report.snapshot_sha256 in report.document_html
    assert len(h.store.audit) == 1 and h.store.audit[0].target_id == report.report_id
    h.f.loaded.active.decision.revision = 2
    assert h.service.get(h.f.actor, SCOPE, report.report_id) == report
    assert save(h) == report and h.f.sources.loads == 1
    assert h.service.list(h.f.actor, SCOPE) == (report,)
    with pytest.raises(SavedAnalysisError, match="could not be prepared"):
        save(h, request_id=str(UUID(int=101)))
    assert len(h.store.values) == 1


def test_auditor_and_read_only_can_download_but_cannot_generate():
    h = setup()
    report = save(h)
    for role in (Role.AUDITOR, Role.READ_ONLY, Role.APPROVER):
        h.members._memberships[h.member.membership_id] = replace(h.member, role=role)
        assert h.service.get(h.f.actor, SCOPE, report.report_id).document_html == report.document_html
        with pytest.raises(SavedReportError) as failure:
            save(h)
        assert failure.value.code == "permission_required"
    h.members._memberships[h.member.membership_id] = replace(h.member, role=Role.DATA_STEWARD)
    with pytest.raises(SavedReportError):
        h.service.list(h.f.actor, SCOPE)


def test_revocation_denies_even_replay_and_history():
    h = setup()
    report = save(h)
    h.members._memberships[h.member.membership_id] = replace(h.member, status=MembershipStatus.REVOKED, revoked_at=NOW)
    for operation in (
        lambda: save(h),
        lambda: h.service.list(h.f.actor, SCOPE),
        lambda: h.service.get(h.f.actor, SCOPE, report.report_id),
    ):
        with pytest.raises(SavedReportError):
            operation()


def test_changed_intent_same_key_conflicts_and_failed_audit_adds_nothing():
    h = setup()
    save(h)
    with pytest.raises(SavedReportError) as failure:
        h.service.save(
            h.f.actor, SCOPE, capability=CAPABILITY, activation_id=ACTIVATION, activation_revision=2, request_id=KEY
        )
    assert failure.value.code == "report_request_conflict"
    h.store.fail = True
    with pytest.raises(RuntimeError):
        save(h, request_id=str(UUID(int=101)))
    assert len(h.store.values) == len(h.store.audit) == 1


def test_digest_tampering_missing_report_and_bad_inputs_are_rejected():
    h = setup()
    report = save(h)
    h.store.values[report.report_id] = replace(report, document_html="changed")
    with pytest.raises(SavedReportError) as failure:
        h.service.get(h.f.actor, SCOPE, report.report_id)
    assert failure.value.code == "report_integrity_failed"
    with pytest.raises(SavedReportError):
        h.service.get(h.f.actor, SCOPE, str(UUID(int=444)))
    with pytest.raises(ValueError):
        h.service.list(h.f.actor, SCOPE, limit=0)
    with pytest.raises(ValueError):
        h.service.list(h.f.actor, SCOPE, after="bad")
    with pytest.raises(ValueError):
        save(h, request_id="bad")
    with pytest.raises(ValueError):
        h.service.save(
            h.f.actor, SCOPE, capability=CAPABILITY, activation_id=ACTIVATION, activation_revision=True, request_id=KEY
        )
