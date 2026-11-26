"""Portable, no-login workspace export and restore (.json)."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

import pandas as pd

from .investigations import (
    Disposition,
    Investigation,
    InvestigationEvent,
    InvestigationStatus,
    OutcomeObservation,
)
from .privacy import DEMO_PRIVACY_POLICY, assess_tabular_privacy

WORKSPACE_BUNDLE_VERSION = "pulseiq-workspace/1"
MAX_BUNDLE_BYTES = 25 * 1024 * 1024


class WorkspaceBundleError(ValueError):
    """Raised when a portable workspace file is invalid, tampered, or unsafe."""


@dataclass(frozen=True, slots=True)
class WorkspaceBundle:
    data: pd.DataFrame | None
    data_source: str
    data_currency: str | None
    workspace_page: str
    investigations: tuple[Investigation, ...]
    business_datasets: dict[str, pd.DataFrame]
    ui_state: dict[str, Any]
    exported_at: str


def _json_safe_cell(val: object) -> Any:
    if val is None:
        return None
    if isinstance(val, (datetime, date, pd.Timestamp)):
        return val.isoformat()
    if isinstance(val, float):
        return None if not math.isfinite(val) else val
    try:
        if bool(pd.isna(val)):  # type: ignore[call-overload]
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(val, (bool, int, str)):
        return val
    return str(val)


def _serialize_frame(frame: pd.DataFrame) -> dict[str, Any]:
    columns = [str(col) for col in frame.columns]
    records = [{str(col): _json_safe_cell(val) for col, val in row.items()} for row in frame.to_dict(orient="records")]
    return {"columns": columns, "records": records}


def _deserialize_frame(raw: Any) -> pd.DataFrame:
    if not isinstance(raw, dict):
        raise WorkspaceBundleError("Invalid dataset object in workspace file.")
    columns = raw.get("columns")
    records = raw.get("records")
    if not isinstance(columns, list) or not isinstance(records, list) or len(records) > 100_000:
        raise WorkspaceBundleError("Invalid dataset rows in workspace file.")
    frame = pd.DataFrame(records, columns=[str(c) for c in columns])
    privacy = assess_tabular_privacy(frame, policy=DEMO_PRIVACY_POLICY)
    if privacy.restricted:
        raise WorkspaceBundleError("Workspace dataset violates prototype privacy rules.")
    return frame


def _serialize_investigations(items: tuple[Investigation, ...]) -> list[dict[str, Any]]:
    serialized: list[dict[str, Any]] = []
    for item in items:
        serialized.append(
            {
                "investigation_id": item.investigation_id,
                "source_sha256": item.source_sha256,
                "source_label": item.source_label,
                "source_row": item.source_row,
                "ruleset_version": item.ruleset_version,
                "evidence_json": item.evidence_json,
                "evidence_sha256": item.evidence_sha256,
                "transaction_key_unique": item.transaction_key_unique,
                "history": [
                    {
                        "occurred_at": event.occurred_at.isoformat(),
                        "action": event.action,
                        "reason": event.reason,
                        "status": event.status.value,
                        "owner": event.owner,
                        "due_date": event.due_date.isoformat() if event.due_date else None,
                        "disposition": event.disposition.value if event.disposition else None,
                    }
                    for event in item.history
                ],
                "outcomes": [
                    {
                        "captured_at": obs.captured_at.isoformat(),
                        "action_ordinal": obs.action_ordinal,
                        "observed_on": obs.observed_on.isoformat(),
                        "minimum_follow_up_days": obs.minimum_follow_up_days,
                        "definition": obs.definition,
                        "reason": obs.reason,
                        "source_sha256": obs.source_sha256,
                        "source_row": obs.source_row,
                        "original_flag": obs.original_flag,
                        "observed_flag": obs.observed_flag,
                        "evidence_json": obs.evidence_json,
                        "evidence_sha256": obs.evidence_sha256,
                    }
                    for obs in item.outcomes
                ],
            }
        )
    return serialized


def _deserialize_investigations(raw_items: Any) -> tuple[Investigation, ...]:
    if not isinstance(raw_items, list) or len(raw_items) > 100:
        raise WorkspaceBundleError("Invalid investigations list in workspace file.")
    output: list[Investigation] = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            raise WorkspaceBundleError("Invalid investigation entry.")
        history = tuple(
            InvestigationEvent(
                occurred_at=datetime.fromisoformat(str(ev["occurred_at"])),
                action=str(ev["action"]),
                reason=str(ev["reason"]),
                status=InvestigationStatus(str(ev["status"])),
                owner=str(ev.get("owner") or ""),
                due_date=date.fromisoformat(str(ev["due_date"])) if ev.get("due_date") else None,
                disposition=Disposition(str(ev["disposition"])) if ev.get("disposition") else None,
            )
            for ev in raw.get("history", ())
        )
        outcomes = tuple(
            OutcomeObservation(
                captured_at=datetime.fromisoformat(str(obs["captured_at"])),
                action_ordinal=int(obs["action_ordinal"]),
                observed_on=date.fromisoformat(str(obs["observed_on"])),
                minimum_follow_up_days=int(obs["minimum_follow_up_days"]),
                definition=str(obs["definition"]),
                reason=str(obs["reason"]),
                source_sha256=str(obs["source_sha256"]),
                source_row=int(obs["source_row"]),
                original_flag=int(obs["original_flag"]),
                observed_flag=int(obs["observed_flag"]),
                evidence_json=str(obs["evidence_json"]),
                evidence_sha256=str(obs["evidence_sha256"]),
            )
            for obs in raw.get("outcomes", ())
        )
        output.append(
            Investigation(
                investigation_id=str(raw["investigation_id"]),
                source_sha256=str(raw["source_sha256"]),
                source_label=str(raw["source_label"]),
                source_row=int(raw["source_row"]),
                ruleset_version=str(raw["ruleset_version"]),
                evidence_json=str(raw["evidence_json"]),
                evidence_sha256=str(raw["evidence_sha256"]),
                history=history,
                transaction_key_unique=bool(raw["transaction_key_unique"]),
                outcomes=outcomes,
            )
        )
    return tuple(output)


def _sanitize_ui_state(state: dict[str, Any] | None) -> dict[str, Any]:
    if not state:
        return {}
    cleaned: dict[str, Any] = {}
    for key, value in state.items():
        if not isinstance(key, str) or len(key) > 120:
            continue
        if isinstance(value, (bool, int, float, str)) or value is None:
            cleaned[key] = _json_safe_cell(value)
        elif isinstance(value, (list, tuple)):
            cleaned[key] = [_json_safe_cell(item) for item in value]
    return cleaned


def export_workspace_bundle(
    *,
    data: pd.DataFrame | None,
    data_source: str,
    data_currency: str | None,
    workspace_page: str,
    investigations: tuple[Investigation, ...] = (),
    business_datasets: dict[str, pd.DataFrame] | None = None,
    ui_state: dict[str, Any] | None = None,
) -> bytes:
    """Serialize the active workspace state into an integrity-checked JSON bundle."""

    dataset_payload = _serialize_frame(data) if data is not None else None
    serialized_business = {
        str(k): _serialize_frame(v) for k, v in (business_datasets or {}).items() if isinstance(v, pd.DataFrame)
    }
    payload: dict[str, Any] = {
        "version": WORKSPACE_BUNDLE_VERSION,
        "exported_at": datetime.now(UTC).isoformat(),
        "data_source": data_source,
        "data_currency": data_currency,
        "workspace_page": workspace_page,
        "dataset": dataset_payload,
        "business_datasets": serialized_business,
        "ui_state": _sanitize_ui_state(ui_state),
        "investigations": _serialize_investigations(investigations),
    }
    canonical = json.dumps(payload, allow_nan=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    digest = hashlib.sha256(canonical).hexdigest()
    envelope = {**payload, "sha256": digest}
    encoded = json.dumps(envelope, allow_nan=False, separators=(",", ":")).encode("utf-8")
    if len(encoded) > MAX_BUNDLE_BYTES:
        raise WorkspaceBundleError("Workspace exceeds the 25 MB portable export limit.")
    return encoded


def import_workspace_bundle(raw_bytes: bytes) -> WorkspaceBundle:
    """Validate and restore a portable workspace bundle without network or database access."""

    if not raw_bytes or len(raw_bytes) > MAX_BUNDLE_BYTES:
        raise WorkspaceBundleError("Workspace file is empty or exceeds the 25 MB limit.")
    try:
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise WorkspaceBundleError("Workspace file is not valid UTF-8 JSON.") from exc
    if not isinstance(parsed, dict) or parsed.get("version") != WORKSPACE_BUNDLE_VERSION:
        raise WorkspaceBundleError("Unsupported or invalid workspace file version.")
    expected_sha = parsed.get("sha256")
    if not isinstance(expected_sha, str):
        raise WorkspaceBundleError("Workspace file is missing its integrity checksum.")
    body = {k: v for k, v in parsed.items() if k != "sha256"}
    canonical = json.dumps(body, allow_nan=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if hashlib.sha256(canonical).hexdigest() != expected_sha:
        raise WorkspaceBundleError("Workspace file failed its integrity checksum check.")

    raw_dataset = parsed.get("dataset")
    frame = _deserialize_frame(raw_dataset) if raw_dataset is not None else None

    raw_business = parsed.get("business_datasets") or {}
    if not isinstance(raw_business, dict) or len(raw_business) > 16:
        raise WorkspaceBundleError("Invalid business datasets in workspace file.")
    business_datasets = {str(k): _deserialize_frame(v) for k, v in raw_business.items()}

    raw_ui = parsed.get("ui_state") or {}
    if not isinstance(raw_ui, dict):
        raise WorkspaceBundleError("Invalid UI state in workspace file.")
    ui_state = _sanitize_ui_state(raw_ui)

    investigations = _deserialize_investigations(parsed.get("investigations", []))
    return WorkspaceBundle(
        data=frame,
        data_source=str(parsed.get("data_source") or "Restored workspace"),
        data_currency=str(parsed["data_currency"]) if parsed.get("data_currency") else None,
        workspace_page=str(parsed.get("workspace_page") or "Home"),
        investigations=investigations,
        business_datasets=business_datasets,
        ui_state=ui_state,
        exported_at=str(parsed.get("exported_at") or ""),
    )
