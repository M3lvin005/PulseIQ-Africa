"""Evidence-linked observations, maturity limits and report acceptance."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest

from pulseiq.investigation_reports import build_investigation_report_html, investigation_appendix_html
from pulseiq.investigations import (
    Investigation,
    InvestigationStatus,
    create_investigation,
    export_investigations,
    record_outcome,
    update_investigation,
)
from pulseiq.portfolio_metrics import calculate_portfolio_metrics
from pulseiq.report import build_report_html, build_report_pdf

CREATED = datetime(2026, 11, 1, 12, tzinfo=UTC)
ACTION = CREATED + timedelta(days=1)
CAPTURED = CREATED + timedelta(days=2)


def original_case(*, duplicate: bool = False) -> tuple[Investigation, pd.DataFrame]:
    source = pd.DataFrame({"transaction_id": ["TX-1", "TX-1" if duplicate else "TX-2"], "defaulted": [0, 1]})
    evaluated = source.assign(is_suspicious=True, rule_version="test/1")
    case = create_investigation(
        source,
        evaluated,
        row_position=0,
        source_label="original.csv",
        ruleset_version="test/1",
        reason="Inspect finding",
        now=CREATED,
    )
    case = update_investigation(
        case,
        status=InvestigationStatus.IN_PROGRESS,
        owner="Reviewer A",
        due_date=None,
        reason="Requested source correction",
        now=ACTION,
    )
    follow_up = pd.DataFrame({"transaction_id": ["TX-2", "TX-1"], "defaulted": [1, 1]})
    return case, follow_up


def observe(case: Investigation, follow_up: pd.DataFrame, **changes: object) -> Investigation:
    arguments: dict[str, object] = {
        "action_ordinal": 2,
        "observed_on": CAPTURED.date(),
        "minimum_follow_up_days": 1,
        "definition": "Source-authoritative defaulted flag: 0 absent, 1 present",
        "reason": "Reviewed follow-up extract",
        "comparability_confirmed": True,
        "now": CAPTURED,
    }
    arguments.update(changes)
    return record_outcome(case, follow_up, **arguments)  # type: ignore[arg-type]


def test_matched_outcome_captures_exact_row_and_preserves_both_evidence_versions() -> None:
    case, follow_up = original_case()
    observed = observe(case, follow_up)
    assert case.transaction_key_unique
    assert not case.outcomes
    assert observed.history == case.history
    assert observed.evidence_json == case.evidence_json
    outcome = observed.outcomes[0]
    assert (outcome.original_flag, outcome.observed_flag) == (0, 1)
    assert outcome.action_ordinal == 2
    assert outcome.source_row == 2
    assert outcome.source_sha256 != case.source_sha256
    assert outcome.evidence_sha256 == hashlib.sha256(outcome.evidence_json.encode()).hexdigest()
    follow_up.loc[1, "defaulted"] = 0
    assert json.loads(outcome.evidence_json)[0]["defaulted"] == 1
    exported = json.loads(export_investigations((observed,)))
    assert exported["format"] == "pulseiq-temporary-investigations/2"
    assert exported["investigations"][0]["outcomes"][0]["action_ordinal"] == 2


@pytest.mark.parametrize(
    "changes,match",
    [
        ({"comparability_confirmed": False}, "Confirm"),
        ({"action_ordinal": 1}, "Record a follow-up action"),
        ({"action_ordinal": 3}, "Record a follow-up action"),
        ({"minimum_follow_up_days": -1}, "between"),
        ({"minimum_follow_up_days": 3651}, "between"),
        ({"minimum_follow_up_days": 30}, "not elapsed"),
        ({"observed_on": date(2026, 10, 31)}, "not elapsed"),
        ({"observed_on": date(2026, 11, 4)}, "future"),
        ({"now": CREATED}, "capture time"),
        ({"definition": ""}, "Outcome definition"),
        ({"reason": "Contact person@example.com"}, "personal"),
    ],
)
def test_unconfirmed_unmatured_and_invalid_observations_are_not_saved(changes: dict[str, object], match: str) -> None:
    case, follow_up = original_case()
    with pytest.raises(ValueError, match=match):
        observe(case, follow_up, **changes)
    assert case.outcomes == ()


@pytest.mark.parametrize(
    "problem",
    [
        "original_duplicate",
        "follow_up_duplicate",
        "no_match",
        "no_key",
        "invalid_binary",
        "missing_binary",
        "original_invalid",
    ],
)
def test_ambiguous_identity_and_invalid_flags_never_become_zero(problem: str) -> None:
    case, follow_up = original_case(duplicate=problem == "original_duplicate")
    if problem == "follow_up_duplicate":
        follow_up.loc[0, "transaction_id"] = "TX-1"
    elif problem == "no_match":
        follow_up["transaction_id"] = "unknown"
    elif problem == "no_key":
        follow_up = follow_up.drop(columns="transaction_id")
    elif problem == "invalid_binary":
        follow_up.loc[1, "defaulted"] = 2
    elif problem == "missing_binary":
        follow_up = follow_up.drop(columns="defaulted")
    elif problem == "original_invalid":
        evidence = json.loads(case.evidence_json)
        evidence[0]["defaulted"] = "unknown"
        case = replace(case, evidence_json=json.dumps(evidence))
    with pytest.raises(ValueError):
        observe(case, follow_up)
    assert case.outcomes == ()


def test_idempotency_bounds_and_monotonic_capture() -> None:
    case, follow_up = original_case()
    first = observe(case, follow_up)
    assert observe(first, follow_up) is first
    with pytest.raises(ValueError, match="different reason"):
        observe(first, follow_up, reason="Changed after recording")
    with pytest.raises(ValueError, match="capture time"):
        observe(first, follow_up, now=CAPTURED - timedelta(hours=1))
    with pytest.raises(ValueError, match="Action time"):
        update_investigation(
            first, status=InvestigationStatus.RESOLVED, owner="", due_date=None, reason="Late action", now=ACTION
        )
    full = replace(first, outcomes=first.outcomes * 100)
    with pytest.raises(ValueError, match="100 observations"):
        observe(full, follow_up, definition="A separately confirmed flag definition")


def test_same_day_window_is_explicit_and_snapshots_are_minimized() -> None:
    case, follow_up = original_case()
    follow_up["email"] = "person@example.com"
    observed = observe(case, follow_up, minimum_follow_up_days=0, observed_on=ACTION.date(), now=ACTION)
    assert observed.outcomes[0].minimum_follow_up_days == 0
    assert "person@example.com" not in observed.outcomes[0].evidence_json


def test_attested_unchanged_source_can_record_a_valid_no_change_outcome() -> None:
    case, _ = original_case()
    same_content = pd.DataFrame({"transaction_id": ["TX-1", "TX-2"], "defaulted": [0, 1]})
    observed = observe(case, same_content)
    assert observed.outcomes[0].source_sha256 == case.source_sha256
    assert observed.outcomes[0].original_flag == observed.outcomes[0].observed_flag == 0


def test_large_snapshots_are_bounded_before_retaining_them() -> None:
    case, follow_up = original_case()
    follow_up["large_text"] = "x" * 70_000
    with pytest.raises(ValueError, match="64 KiB"):
        observe(case, follow_up)
    with pytest.raises(ValueError, match="64 KiB"):
        create_investigation(
            follow_up,
            follow_up.assign(is_suspicious=True),
            row_position=0,
            source_label="large.csv",
            ruleset_version="test/1",
            reason="Inspect finding",
            now=CREATED,
        )


def test_reports_include_actions_and_observations_with_escaped_lineage() -> None:
    case, follow_up = original_case()
    case = replace(case, source_label="<script>unsafe()</script>")
    observed = observe(case, follow_up, definition="Flag 0 < 1; source-authoritative")
    standalone = build_investigation_report_html((observed,))
    assert "<script>" not in standalone
    assert "&lt;script&gt;" in standalone
    assert "Flag 0 &lt; 1" in standalone
    assert observed.source_sha256 in standalone
    assert observed.outcomes[0].source_sha256 in standalone
    assert "Linked action ordinal" in standalone
    assert "not evidence that an action caused" in standalone
    assert "Requested source correction" in standalone
    assert investigation_appendix_html(()) == ""
    assert "No follow-up observation" in build_investigation_report_html((case,))
    metrics = calculate_portfolio_metrics(follow_up)
    portfolio = build_report_html(metrics, [], investigations=(observed,))
    assert "Metric summary" in portfolio
    assert "Investigations and outcomes" in portfolio
    assert "different source versions" in portfolio
    pdf = build_report_pdf(follow_up, metrics, pd.DataFrame(), [], investigations=(observed,))
    assert pdf.startswith(b"%PDF")
