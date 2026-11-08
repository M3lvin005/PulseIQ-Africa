"""Immutable investigation records for an anonymous, session-owned workspace.

These records describe user-entered actions, not verified identities or an
externally secured audit trail. Durable adapters must add authorization and
atomic persistence before offering shared/team use.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, replace
from datetime import UTC, date, datetime
from enum import StrEnum
from uuid import uuid4

import pandas as pd

from .privacy import assess_tabular_privacy, minimize_tabular_data


class InvestigationStatus(StrEnum):
    OPEN = "Open"
    IN_PROGRESS = "In progress"
    RESOLVED = "Resolved"


class Disposition(StrEnum):
    FOLLOW_UP_COMPLETED = "Follow-up completed"
    DATA_CORRECTION_REQUESTED = "Data correction requested"
    NO_ACTION_REQUIRED = "No action required"


@dataclass(frozen=True, slots=True)
class InvestigationEvent:
    occurred_at: datetime
    action: str
    reason: str
    status: InvestigationStatus
    owner: str
    due_date: date | None
    disposition: Disposition | None


@dataclass(frozen=True, slots=True)
class OutcomeObservation:
    captured_at: datetime
    action_ordinal: int
    observed_on: date
    minimum_follow_up_days: int
    definition: str
    reason: str
    source_sha256: str
    source_row: int
    original_flag: int
    observed_flag: int
    evidence_json: str
    evidence_sha256: str


@dataclass(frozen=True, slots=True)
class Investigation:
    investigation_id: str
    source_sha256: str
    source_label: str
    source_row: int
    ruleset_version: str
    evidence_json: str
    evidence_sha256: str
    history: tuple[InvestigationEvent, ...]
    transaction_key_unique: bool = False
    outcomes: tuple[OutcomeObservation, ...] = ()

    @property
    def current(self) -> InvestigationEvent:
        return self.history[-1]


def dataset_fingerprint(data: pd.DataFrame) -> str:
    """Bind case evidence to source values/order/schema without exporting source."""
    payload = data.reset_index(drop=True).to_json(orient="split", date_format="iso", double_precision=15)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _text(value: str, label: str, maximum: int, *, required: bool = True) -> str:
    cleaned = value.strip()
    if (required and not cleaned) or len(cleaned) > maximum or any(ord(char) < 32 for char in cleaned):
        raise ValueError(f"{label} must contain {'1' if required else '0'} to {maximum} characters on one line.")
    if assess_tabular_privacy(pd.DataFrame({"text": [cleaned]})).restricted:
        raise ValueError(f"{label} contains personal or account details. Use de-identified labels and notes.")
    return cleaned


def _time(now: datetime | None) -> datetime:
    value = now or datetime.now(UTC)
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Investigation timestamps must include a timezone.")
    return value.astimezone(UTC)


def _snapshot_json(snapshot: pd.DataFrame) -> str:
    payload = snapshot.to_json(orient="records", date_format="iso", double_precision=15)
    if len(payload.encode("utf-8")) > 65_536:
        raise ValueError("The selected evidence exceeds the 64 KiB temporary snapshot limit. Reduce large text fields.")
    return payload


def create_investigation(
    data: pd.DataFrame,
    evaluated: pd.DataFrame,
    *,
    row_position: int,
    source_label: str,
    ruleset_version: str,
    reason: str,
    owner: str = "",
    due_date: date | None = None,
    now: datetime | None = None,
) -> Investigation:
    """Capture one flagged row by position, including duplicate source identifiers."""
    if len(data) != len(evaluated) or not 0 <= row_position < len(data):
        raise ValueError("The selected evidence no longer matches the source. Select the record again.")
    if "is_suspicious" not in evaluated or not bool(evaluated.iloc[row_position]["is_suspicious"]):
        raise ValueError("Select a flagged record to start an investigation.")
    if not ruleset_version.strip():
        raise ValueError("Rule provenance is required.")
    snapshot, _ = minimize_tabular_data(evaluated.iloc[[row_position]].reset_index(drop=True))
    evidence_json = _snapshot_json(snapshot)
    event = InvestigationEvent(
        _time(now),
        "Created",
        _text(reason, "Investigation reason", 1000),
        InvestigationStatus.OPEN,
        _text(owner, "Responsible person", 120, required=False),
        due_date,
        None,
    )
    # Filenames may contain personal details, so minimize this label too.
    safe_label, _ = minimize_tabular_data(pd.DataFrame({"source": [source_label[:255]]}))
    unique_key = False
    if "transaction_id" in data and "transaction_id" in snapshot:
        selected_key = data.iloc[row_position]["transaction_id"]
        if pd.notna(selected_key) and str(selected_key).strip():
            keys = data["transaction_id"].astype("string")
            unique_key = int(keys.eq(str(selected_key)).sum()) == 1
    return Investigation(
        str(uuid4()),
        dataset_fingerprint(data),
        str(safe_label.iloc[0]["source"]),
        row_position + 1,
        ruleset_version,
        evidence_json,
        hashlib.sha256(evidence_json.encode("utf-8")).hexdigest(),
        (event,),
        unique_key,
    )


def update_investigation(
    investigation: Investigation,
    *,
    status: InvestigationStatus,
    owner: str,
    due_date: date | None,
    reason: str,
    disposition: Disposition | None = None,
    now: datetime | None = None,
) -> Investigation:
    """Append an action without changing captured evidence or earlier history."""
    current = investigation.current
    timestamp = _time(now)
    if timestamp < current.occurred_at or (
        investigation.outcomes and timestamp < investigation.outcomes[-1].captured_at
    ):
        raise ValueError("Action time cannot precede the last recorded action.")
    if current.status is InvestigationStatus.RESOLVED and status is InvestigationStatus.RESOLVED:
        raise ValueError("Reopen this investigation before recording further actions.")
    if status is InvestigationStatus.RESOLVED and disposition is None:
        raise ValueError("Choose a disposition before resolving this investigation.")
    if status is not InvestigationStatus.RESOLVED and disposition is not None:
        raise ValueError("A disposition applies only when resolving an investigation.")
    action = "Reopened" if current.status is InvestigationStatus.RESOLVED else "Action recorded"
    if status is InvestigationStatus.RESOLVED:
        action = "Resolved"
    event = InvestigationEvent(
        timestamp,
        action,
        _text(reason, "Action reason", 1000),
        status,
        _text(owner, "Responsible person", 120, required=False),
        due_date,
        disposition,
    )
    return replace(investigation, history=(*investigation.history, event))


def _binary_flag(value: object) -> int:
    numeric = pd.to_numeric(pd.Series([value]), errors="coerce").iloc[0]
    if pd.isna(numeric) or numeric not in (0, 1):
        raise ValueError("Both snapshots need a valid canonical defaulted flag of 0 or 1.")
    return int(numeric)


def record_outcome(
    investigation: Investigation,
    follow_up: pd.DataFrame,
    *,
    action_ordinal: int,
    observed_on: date,
    minimum_follow_up_days: int,
    definition: str,
    reason: str,
    comparability_confirmed: bool,
    now: datetime | None = None,
) -> Investigation:
    """Append a matched, attested observation; never infer causal impact."""
    timestamp = _time(now)
    if not comparability_confirmed:
        raise ValueError("Confirm that the transaction identity and outcome definition match in both sources.")
    if not 2 <= action_ordinal <= len(investigation.history):
        raise ValueError("Record a follow-up action first, then select that action for comparison.")
    action = investigation.history[action_ordinal - 1]
    if timestamp < investigation.current.occurred_at or (
        investigation.outcomes and timestamp < investigation.outcomes[-1].captured_at
    ):
        raise ValueError("Observation capture time cannot precede recorded history.")
    if not 0 <= minimum_follow_up_days <= 3650:
        raise ValueError("The minimum follow-up window must be between 0 and 3650 days.")
    if observed_on > timestamp.date():
        raise ValueError("The observation date cannot be in the future.")
    elapsed_days = (observed_on - action.occurred_at.date()).days
    if elapsed_days < minimum_follow_up_days:
        raise ValueError("The declared follow-up window has not elapsed after this action's recorded UTC date.")
    if not investigation.transaction_key_unique or "transaction_id" not in follow_up:
        raise ValueError("A unique transaction_id in the original and follow-up sources is required.")
    original = json.loads(investigation.evidence_json)[0]
    key = original.get("transaction_id")
    matches = follow_up["transaction_id"].astype("string").eq(str(key)).fillna(False)
    if int(matches.sum()) != 1:
        raise ValueError(
            "The follow-up source must contain exactly one matching transaction_id; no match was selected."
        )
    source_hash = dataset_fingerprint(follow_up)
    row_position = next(position for position, matched in enumerate(matches) if matched)
    original_flag = _binary_flag(original.get("defaulted"))
    observed_flag = _binary_flag(follow_up.iloc[row_position].get("defaulted"))
    normalized_definition = _text(definition, "Outcome definition", 500)
    normalized_reason = _text(reason, "Observation reason", 1000)
    for previous in investigation.outcomes:
        if (
            previous.source_sha256,
            previous.action_ordinal,
            previous.observed_on,
            previous.minimum_follow_up_days,
            previous.definition,
        ) == (source_hash, action_ordinal, observed_on, minimum_follow_up_days, normalized_definition):
            if previous.reason != normalized_reason:
                raise ValueError("This observation already exists with a different reason; keep its original record.")
            return investigation
    if len(investigation.outcomes) >= 100:
        raise ValueError(
            "This temporary investigation supports 100 observations. Download its history before clearing."
        )
    snapshot, _ = minimize_tabular_data(follow_up.iloc[[row_position]].reset_index(drop=True))
    evidence_json = _snapshot_json(snapshot)
    observation = OutcomeObservation(
        timestamp,
        action_ordinal,
        observed_on,
        minimum_follow_up_days,
        normalized_definition,
        normalized_reason,
        source_hash,
        row_position + 1,
        original_flag,
        observed_flag,
        evidence_json,
        hashlib.sha256(evidence_json.encode("utf-8")).hexdigest(),
    )
    return replace(investigation, outcomes=(*investigation.outcomes, observation))


def export_investigations(investigations: tuple[Investigation, ...]) -> bytes:
    """Export complete evidence/history, with an explicit anonymous provenance boundary."""
    payload = {
        "format": "pulseiq-temporary-investigations/2",
        "identity_assurance": "Anonymous session; names are user-entered labels, not verified identities.",
        "integrity": "Checksums identify snapshots; this download is not a signed or tamper-proof audit trail.",
        "investigations": [asdict(item) for item in investigations],
    }
    return json.dumps(payload, default=lambda value: value.isoformat(), indent=2, ensure_ascii=False).encode("utf-8")
