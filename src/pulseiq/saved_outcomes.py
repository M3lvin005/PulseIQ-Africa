"""Audited observations from exact validated sources; never causal estimates."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from typing import Protocol
from uuid import UUID, uuid4

import pandas as pd

from .audit import AuditEvent
from .cases import CaseAction, CaseScope, SavedCaseService, case_json
from .identity import AuthenticatedActor, AuthorizationRequest, AuthorizationService, Permission, ResourceScope
from .privacy import assess_tabular_privacy

OUTCOME_DEFINITION = "canonical-defaulted/1"


class OutcomeError(ValueError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__("Saved outcome observation could not be completed.")


@dataclass(frozen=True, slots=True)
class OutcomeSource:
    """Internal reader output, never accepted from HTTP input or client snapshots."""

    scope: CaseScope
    validation_run_id: str
    dataset_version_id: str
    mapping_version_id: str
    artifact_sha256: str
    completed_at: datetime
    frame: pd.DataFrame


class OutcomeSourceReader(Protocol):
    def read(self, actor: AuthenticatedActor, scope: CaseScope, validation_run_id: str) -> OutcomeSource: ...


@dataclass(frozen=True, slots=True)
class RecordSavedOutcome:
    actor: AuthenticatedActor
    scope: CaseScope
    case_id: str
    action_revision: int
    follow_up_run_id: str
    transaction_id: str
    observed_on: date
    minimum_follow_up_days: int
    definition: str
    reason: str
    comparability_confirmed: bool
    request_id: str


@dataclass(frozen=True, slots=True)
class SavedOutcome:
    observation_id: str
    scope: CaseScope
    case_id: str
    action_revision: int
    actor_id: str
    captured_at: datetime
    observed_on: date
    minimum_follow_up_days: int
    definition: str
    reason: str
    baseline_run_id: str
    follow_up_run_id: str
    baseline_value: int
    follow_up_value: int
    evidence_json: str
    evidence_sha256: str
    request_id: str
    command_sha256: str
    audit_event_id: str


class SavedOutcomeRepository(Protocol):
    def replay(self, scope: CaseScope, request_id: str, actor_id: str, digest: str) -> SavedOutcome | None: ...
    def list(self, scope: CaseScope, case_id: str) -> tuple[SavedOutcome, ...]: ...
    def commit(self, value: SavedOutcome, audit: AuditEvent, *, actor: AuthenticatedActor) -> SavedOutcome: ...


def outcome_digest(value: object) -> str:
    return hashlib.sha256(case_json(value).encode()).hexdigest()


def outcome_cohorts(values: tuple[SavedOutcome, ...]) -> tuple[dict[str, object], ...]:
    """Summarize comparable exact-source cohorts, counting each matched key once.

    A reviewer can observe a record repeatedly. Only its latest captured
    observation within the exact action/run/date/definition/window cohort is
    counted; observations from different cohorts are never pooled into a rate.
    """
    groups: dict[tuple[str, str, str, int, str, str, int], dict[str, SavedOutcome]] = {}
    counts: dict[tuple[str, str, str, int, str, str, int], int] = {}
    for value in values:
        evidence = json.loads(value.evidence_json)
        key = (
            value.case_id,
            value.baseline_run_id,
            value.follow_up_run_id,
            value.action_revision,
            value.observed_on.isoformat(),
            value.definition,
            value.minimum_follow_up_days,
        )
        linkage = evidence.get("transaction_key_sha256")
        if not isinstance(linkage, str) or len(linkage) != 64 or any(c not in "0123456789abcdef" for c in linkage):
            raise OutcomeError("invalid_outcome_history")
        if value.baseline_value not in (0, 1) or value.follow_up_value not in (0, 1):
            raise OutcomeError("invalid_outcome_history")
        counts[key] = counts.get(key, 0) + 1
        group = groups.setdefault(key, {})
        previous = group.get(linkage)
        if previous is None or (value.captured_at, value.observation_id) > (
            previous.captured_at,
            previous.observation_id,
        ):
            group[linkage] = value
    result: list[dict[str, object]] = []
    for key, group in sorted(groups.items(), key=lambda item: str(item[0])):
        transitions = {"0→0": 0, "0→1": 0, "1→0": 0, "1→1": 0}
        for value in group.values():
            transitions[f"{value.baseline_value}→{value.follow_up_value}"] += 1
        result.append(
            {
                "cohort_id": outcome_digest(key),
                "case_id": key[0],
                "baseline_run_id": key[1],
                "follow_up_run_id": key[2],
                "action_revision": key[3],
                "observed_on": key[4],
                "definition": key[5],
                "minimum_follow_up_days": key[6],
                "observations": counts[key],
                "matched_records": len(group),
                "transitions": transitions,
                "causal_claim": False,
                "deduplication": "latest_capture_per_matched_record_in_exact_cohort",
            }
        )
    return tuple(result)


class SavedOutcomeService:
    def __init__(
        self,
        repository: SavedOutcomeRepository,
        cases: SavedCaseService,
        sources: OutcomeSourceReader,
        authorization: AuthorizationService,
        *,
        clock: Callable[[], datetime],
    ) -> None:
        self._repository, self._cases, self._sources = repository, cases, sources
        self._authorization, self._clock = authorization, clock

    def _authorize(self, actor: AuthenticatedActor, scope: CaseScope, permission: Permission) -> None:
        if not self._authorization.authorize(
            AuthorizationRequest(
                actor,
                permission,
                ResourceScope(scope.organization_id, scope.workspace_id, "saved_outcome", "workspace"),
            )
        ).allowed:
            raise OutcomeError("outcome_access_denied")

    def list(self, actor: AuthenticatedActor, scope: CaseScope, case_id: str) -> tuple[SavedOutcome, ...]:
        self._authorize(actor, scope, Permission.CASE_VIEW)
        self._cases.get(actor, scope, case_id)
        values = self._repository.list(scope, case_id)
        if len(values) > 100 or any(v.scope != scope or v.case_id != case_id for v in values):
            raise OutcomeError("invalid_outcome_history")
        return values

    def record(self, command: RecordSavedOutcome) -> SavedOutcome:
        self._authorize(command.actor, command.scope, Permission.CASE_ACT)
        self._authorize(command.actor, command.scope, Permission.PORTFOLIO_ANALYZE)
        for identifier in (command.case_id, command.follow_up_run_id, command.request_id):
            UUID(identifier)
        for text in (command.definition, command.reason):
            if (
                not isinstance(text, str)
                or text != text.strip()
                or not 10 <= len(text) <= 1000
                or any(ord(c) < 32 for c in text)
                or assess_tabular_privacy(pd.DataFrame({"note": [text]})).restricted
            ):
                raise OutcomeError("invalid_outcome_text")
        if (
            command.comparability_confirmed is not True
            or type(command.minimum_follow_up_days) is not int
            or not 0 <= command.minimum_follow_up_days <= 3650
            or type(command.observed_on) is not date
            or not isinstance(command.transaction_id, str)
            or not command.transaction_id.strip()
            or len(command.transaction_id) > 200
        ):
            raise OutcomeError("invalid_outcome_comparison")
        payload = {
            **asdict(command),
            "actor": command.actor.actor_id,
            "transaction_id": outcome_digest(command.transaction_id),
        }
        digest = outcome_digest(payload)
        previous = self._repository.replay(command.scope, command.request_id, command.actor.actor_id, digest)
        if previous is not None:
            if (
                previous.scope != command.scope
                or previous.actor_id != command.actor.actor_id
                or previous.command_sha256 != digest
                or previous.request_id != command.request_id
            ):
                raise OutcomeError("invalid_outcome_history")
            return previous
        case = self._cases.get(command.actor, command.scope, command.case_id)
        # Observation authors participate in the investigation. Require an
        # existing action which already excludes them from independent resolution.
        if not any(
            event.actor_id == command.actor.actor_id
            and event.action in (CaseAction.NOTE, CaseAction.START, CaseAction.REOPEN)
            for event in case.events
        ):
            raise OutcomeError("outcome_participation_required")
        if type(command.action_revision) is not int or not 2 <= command.action_revision <= len(case.events):
            raise OutcomeError("outcome_action_missing")
        action = case.events[command.action_revision - 1]
        if action.action not in (CaseAction.START, CaseAction.NOTE, CaseAction.RESOLVE):
            raise OutcomeError("outcome_action_missing")
        now = self._clock()
        if now.tzinfo is None or now.utcoffset() is None:
            raise OutcomeError("invalid_outcome_time")
        now = now.astimezone(UTC)
        if (
            now.tzinfo is None
            or now.utcoffset() is None
            or now < case.current.occurred_at
            or command.observed_on > now.date()
            or (command.observed_on - action.occurred_at.astimezone(UTC).date()).days < command.minimum_follow_up_days
        ):
            raise OutcomeError("invalid_outcome_time")
        existing = self.list(command.actor, command.scope, case.case_id)
        if len(existing) >= 100 or any(value.captured_at > now for value in existing):
            raise OutcomeError("outcome_history_limit_or_time")
        baseline = self._sources.read(command.actor, command.scope, case.validation_run_id)
        follow_up = self._sources.read(command.actor, command.scope, command.follow_up_run_id)
        evidence: dict[str, object] = {
            "definition_version": OUTCOME_DEFINITION,
            "comparability_confirmed": True,
            "transaction_key_sha256": outcome_digest(command.transaction_id),
            "causal_claim": False,
            "observation_date_source": "reviewer_attestation",
        }
        flags: list[int] = []
        for label, source, run in (
            ("baseline", baseline, case.validation_run_id),
            ("follow_up", follow_up, command.follow_up_run_id),
        ):
            if (
                source.scope != command.scope
                or source.validation_run_id != run
                or source.completed_at.tzinfo is None
                or source.completed_at > now
                or len(source.artifact_sha256) != 64
                or any(c not in "0123456789abcdef" for c in source.artifact_sha256)
            ):
                raise OutcomeError("outcome_source_mismatch")
            for identifier in (source.dataset_version_id, source.mapping_version_id):
                UUID(identifier)
            if label == "baseline":
                original = json.loads(case.evidence_json)["run"]
                if any(
                    original[key] != getattr(source, key)
                    for key in ("dataset_version_id", "mapping_version_id", "artifact_sha256")
                ):
                    raise OutcomeError("outcome_source_mismatch")
            if not {"transaction_id", "defaulted"}.issubset(source.frame.columns):
                raise OutcomeError("outcome_fields_unavailable")
            matches = source.frame.loc[source.frame["transaction_id"].astype("string").eq(command.transaction_id)]
            if len(matches) != 1:
                raise OutcomeError("outcome_identity_not_unique")
            value = matches.iloc[0]["defaulted"]
            if pd.isna(value) or isinstance(value, str) or value not in (0, 1):
                raise OutcomeError("outcome_target_unavailable")
            flags.append(int(value))
            evidence[label] = {
                "validation_run_id": run,
                "dataset_version_id": source.dataset_version_id,
                "mapping_version_id": source.mapping_version_id,
                "artifact_sha256": source.artifact_sha256,
                "defaulted": int(value),
            }
        snapshot = case_json(evidence)
        value = SavedOutcome(
            str(uuid4()),
            command.scope,
            case.case_id,
            command.action_revision,
            command.actor.actor_id,
            now,
            command.observed_on,
            command.minimum_follow_up_days,
            command.definition,
            command.reason,
            baseline.validation_run_id,
            follow_up.validation_run_id,
            flags[0],
            flags[1],
            snapshot,
            hashlib.sha256(snapshot.encode()).hexdigest(),
            command.request_id,
            digest,
            str(uuid4()),
        )
        audit = AuditEvent(
            value.audit_event_id,
            now,
            command.scope.organization_id,
            command.scope.workspace_id,
            command.actor.actor_id,
            "case.outcome_observed",
            "saved_outcome",
            value.observation_id,
            command.request_id,
            "Matched canonical outcome observation; no causal inference.",
            "sha256:" + case.evidence_sha256,
            "sha256:" + outcome_digest(asdict(value)),
        )
        return self._repository.commit(value, audit, actor=command.actor)
