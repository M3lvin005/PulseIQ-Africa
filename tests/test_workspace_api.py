from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from typing import Any
from urllib.parse import urlencode
from uuid import UUID

import pytest

from pulseiq.datasets import QualityWarningOverrideService, ValidationEvidenceService, ValidationQualityQueryService
from pulseiq.http_security import HttpSecurityPolicy
from pulseiq.identity import AuthorizationService, Membership, MembershipStatus, Role
from pulseiq.portal import create_portal_application
from pulseiq.quality_api import EvidenceCursorCodec, QualityRequestServices, create_quality_application
from pulseiq.rate_limit import InMemoryRateLimitStore, RateLimitService
from pulseiq.workspace_api import WorkspaceServices, create_workspace_application
from pulseiq.workspaces import (
    ValidationRunDirectoryService,
    ValidationRunEntry,
    ValidationRunPage,
    WorkspaceAccessError,
    WorkspaceDirectoryService,
    WorkspaceEntry,
    WorkspacePage,
)
from test_auth_api import ORIGIN
from test_auth_api import Harness as AuthHarness
from test_quality_api import ORG, RUN, WORKSPACE
from test_quality_api import Repository as QualityRepository


class Harness(AuthHarness):
    def __init__(
        self, *, activation_enabled: bool = False, analysis_enabled: bool = False, saved_enabled: bool = False
    ) -> None:
        super().__init__()
        self.active = True
        self.directory_reads = self.run_reads = 0
        self.entries = [
            WorkspaceEntry(
                Membership(
                    str(UUID(int=10)),
                    "00000000-0000-4000-8000-000000000001",
                    ORG,
                    WORKSPACE,
                    Role.ANALYST,
                    MembershipStatus.ACTIVE,
                ),
                "Pilot business",
                "Finance <script>alert(1)</script>",
            )
        ]
        self.quality_repository = QualityRepository()
        self.cursor = EvidenceCursorCodec(b"u" * 32, clock=lambda: self.now)
        limits = RateLimitService(InMemoryRateLimitStore(), subject_pepper=b"p" * 32, clock=lambda: self.now)
        security = HttpSecurityPolicy(ORIGIN, frozenset({ORIGIN}))

        def runs(actor: Any, organization: str, workspace: str) -> ValidationRunDirectoryService:
            return ValidationRunDirectoryService(
                self, self.authorization(), organization_id=organization, workspace_id=workspace
            )

        workspaces = create_workspace_application(
            services=WorkspaceServices(lambda actor: WorkspaceDirectoryService(self, clock=lambda: self.now), runs),
            sessions=self.codec,
            cursors=self.cursor,
            limits=limits,
            security=security,
            clock=lambda: self.now,
            activation_enabled=activation_enabled,
            analysis_enabled=analysis_enabled,
            logout_enabled=saved_enabled,
            intake_enabled=saved_enabled,
            reports_enabled=saved_enabled,
            connections_enabled=saved_enabled,
        )

        def quality_services(actor: Any, scope: Any) -> QualityRequestServices:
            authorization = self.authorization()
            return QualityRequestServices(
                self,
                ValidationQualityQueryService(self.quality_repository, authorization, clock=lambda: self.now),
                ValidationEvidenceService(self.quality_repository, authorization),
                QualityWarningOverrideService(
                    self.quality_repository,
                    authorization,
                    clock=lambda: self.now,
                    override_id_factory=lambda: str(UUID(int=81)),
                    audit_event_id_factory=lambda: str(UUID(int=82)),
                ),
            )

        quality = create_quality_application(
            services=quality_services,
            sessions=self.codec,
            cursors=self.cursor,
            limits=limits,
            security=security,
            clock=lambda: self.now,
        )
        self.app = create_portal_application(auth=self.app, workspaces=workspaces, quality=quality)

    def authorization(self) -> AuthorizationService:
        return AuthorizationService(self, self, clock=lambda: self.now)

    def find_active_session(self, **kwargs: Any) -> Any:
        return self.repository.find_active_session(**kwargs) if self.active else None

    def find_active(self, *, actor_id: str, organization_id: str, workspace_id: str) -> Membership | None:
        return next(
            (
                entry.membership
                for entry in self.entries
                if (entry.membership.actor_id, entry.membership.organization_id, entry.membership.workspace_id)
                == (actor_id, organization_id, workspace_id)
                and entry.membership.status is MembershipStatus.ACTIVE
            ),
            None,
        )

    def list_workspaces(self, *, actor_id: str, after: str | None, limit: int) -> WorkspacePage:
        self.directory_reads += 1
        entries = tuple(
            entry
            for entry in self.entries
            if entry.membership.status is MembershipStatus.ACTIVE
            and (after is None or UUID(entry.membership.membership_id) > UUID(after))
        )
        return WorkspacePage(
            entries[:limit], entries[limit - 1].membership.membership_id if len(entries) > limit else None
        )

    def list_runs(self, *, after: str | None, limit: int) -> ValidationRunPage:
        self.run_reads += 1
        return ValidationRunPage(
            "Pilot business",
            "Finance",
            (ValidationRunEntry(RUN, str(UUID(int=4)), self.now, 20, 91, 1, 2, str(UUID(int=5))),),
            None,
        )

    def sign_in(self) -> str:
        state, cookie = self.start()
        status, headers, _ = self.request(
            "/auth/callback?" + urlencode({"state": state, "code": "synthetic"}), headers=[("cookie", cookie)]
        )
        assert status == 303
        return next(
            value.split(";", 1)[0]
            for key, value in headers
            if key == "set-cookie" and value.startswith("__Host-pulseiq_session=")
        )


def test_portal_journey_signin_workspace_persisted_run_and_protected_review() -> None:
    h = Harness()
    cookie = h.sign_in()
    status, headers, body = h.request("/workspace", headers=[("cookie", cookie)])
    assert status == 200 and "Open validation evidence" in body
    assert "Finance &lt;script&gt;" in body and "<script>alert(1)</script>" not in body
    assert "no-store" in dict(headers)["cache-control"]
    path = f"/workspace/organizations/{ORG}/workspaces/{WORKSPACE}"
    status, _, body = h.request(path, headers=[("cookie", cookie)])
    assert status == 200 and "Original score" in body and "Blocking issues" in body
    review = f"/api/v1/organizations/{ORG}/workspaces/{WORKSPACE}/validation-runs/{RUN}/review"
    assert review in body
    status, _, body = h.request(review, headers=[("cookie", cookie)])
    assert status == 200 and "Review the evidence." in body


def test_revoked_session_is_denied_before_directory_lookup() -> None:
    h = Harness()
    assert h.request("/workspace")[0] == 401
    assert h.directory_reads == 0
    cookie = h.sign_in()
    h.active = False
    assert h.request("/workspace", headers=[("cookie", cookie)])[0] == 401
    assert h.directory_reads == 0


def test_revoked_membership_disappears_and_direct_link_cannot_query_runs() -> None:
    h = Harness()
    cookie = h.sign_in()
    h.entries[0] = replace(
        h.entries[0], membership=replace(h.entries[0].membership, status=MembershipStatus.REVOKED, revoked_at=h.now)
    )
    status, _, body = h.request("/workspace", headers=[("cookie", cookie)])
    assert status == 200 and "Pilot business" not in body
    assert h.request(f"/workspace/organizations/{ORG}/workspaces/{WORKSPACE}", headers=[("cookie", cookie)])[0] == 403
    assert h.run_reads == 0


def test_read_only_role_sees_membership_but_not_dataset_review() -> None:
    h = Harness()
    cookie = h.sign_in()
    h.entries[0] = replace(h.entries[0], membership=replace(h.entries[0].membership, role=Role.READ_ONLY))
    status, _, body = h.request("/workspace", headers=[("cookie", cookie)])
    assert status == 200 and "Pilot business" in body and "Open validation evidence" not in body
    assert h.request(f"/workspace/organizations/{ORG}/workspaces/{WORKSPACE}", headers=[("cookie", cookie)])[0] == 403
    assert h.run_reads == 0


def test_foreign_workspace_and_cursor_binding_are_denied() -> None:
    h = Harness()
    cookie = h.sign_in()
    assert (
        h.request(f"/workspace/organizations/{ORG}/workspaces/{UUID(int=99)}", headers=[("cookie", cookie)])[0] == 403
    )
    cursor = h.cursor.encode(str(UUID(int=10)), binding="another-actor:workspaces::")
    assert h.request("/workspace?cursor=" + cursor, headers=[("cookie", cookie)])[0] == 400
    assert h.directory_reads == h.run_reads == 0


def test_empty_directory_and_malformed_selection_are_explicit() -> None:
    h = Harness()
    cookie = h.sign_in()
    h.entries = []
    status, _, body = h.request("/workspace", headers=[("cookie", cookie)])
    assert status == 200 and "No permitted workspaces" in body
    for suffix in ("?cursor=bad", "?limit=500", "?cursor=a&cursor=b"):
        assert h.request("/workspace" + suffix, headers=[("cookie", cookie)])[0] == 400
    assert h.request("/workspace", method="POST", headers=[("cookie", cookie)])[0] == 405


def test_directory_service_rejects_scope_leak_and_hides_privileged_roles_without_mfa() -> None:
    h = Harness()
    cookie = h.sign_in()
    actor = h.codec.authenticate(cookie, now=h.now)
    service = WorkspaceDirectoryService(h, clock=lambda: h.now)
    assert not service.list(replace(actor, authentication_methods=("pwd",))).entries
    h.entries[0] = replace(h.entries[0], membership=replace(h.entries[0].membership, actor_id=str(UUID(int=99))))
    with pytest.raises(WorkspaceAccessError):
        service.list(actor)

    with pytest.raises(ValueError):
        service.list(actor, limit=0)
    h.now += timedelta(hours=1)
    with pytest.raises(WorkspaceAccessError):
        service.list(actor)


def test_activation_navigation_requires_composition_and_current_steward_permission() -> None:
    h = Harness(activation_enabled=True)
    cookie = h.sign_in()
    path = f"/workspace/organizations/{ORG}/workspaces/{WORKSPACE}"
    assert "Choose analysis version" not in h.request(path, headers=[("cookie", cookie)])[2]
    h.entries[0] = replace(h.entries[0], membership=replace(h.entries[0].membership, role=Role.DATA_STEWARD))
    status, _, html = h.request(path, headers=[("cookie", cookie)])
    assert status == 200 and "Choose analysis version" in html
    assert f"datasets/{UUID(int=5)}/activation/review?run={RUN}" in html
    h.active = False
    assert h.request(path, headers=[("cookie", cookie)])[0] == 401


def test_active_analysis_navigation_requires_composition_and_current_analysis_permission() -> None:
    path = f"/workspace/organizations/{ORG}/workspaces/{WORKSPACE}"
    h = Harness(analysis_enabled=True)
    cookie = h.sign_in()
    status, _, body = h.request(path, headers=[("cookie", cookie)])
    assert status == 200 and "Open active analysis" in body
    assert f"datasets/{UUID(int=5)}/analysis/review" in body
    h.entries[0] = replace(h.entries[0], membership=replace(h.entries[0].membership, role=Role.DATA_STEWARD))
    assert "Open active analysis" not in h.request(path, headers=[("cookie", cookie)])[2]
    h = Harness()
    assert "Open active analysis" not in h.request(path, headers=[("cookie", h.sign_in())])[2]


@pytest.mark.parametrize(
    ("role", "can_upload", "can_report"),
    [(Role.ANALYST, False, True), (Role.DATA_STEWARD, True, False), (Role.AUDITOR, False, True)],
)
def test_saved_navigation_uses_current_role_without_granting_dataset_access(
    role: Role, can_upload: bool, can_report: bool
) -> None:
    h = Harness(saved_enabled=True)
    cookie = h.sign_in()
    h.entries[0] = replace(h.entries[0], membership=replace(h.entries[0].membership, role=role))
    status, _, body = h.request("/workspace", headers=[("cookie", cookie)])
    assert status == 200 and "Sign out of this session" in body
    assert ("Save or resume an upload" in body) is can_upload
    assert ("Saved report history" in body) is can_report
    assert ("Connections and refresh alerts" in body) is (role is not Role.AUDITOR)
    if role is Role.AUDITOR:
        assert "Open validation evidence" not in body
