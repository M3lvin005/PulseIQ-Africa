"""Team directory boundaries and exact-source outcome cohort semantics."""

import json
from dataclasses import replace
from datetime import timedelta
from uuid import UUID

import pytest

from pulseiq.cases import CaseError, CaseFilters, CaseScope
from pulseiq.identity import Role, SessionStatus
from pulseiq.saved_outcomes import OutcomeError, outcome_cohorts
from test_case_api import Harness
from test_saved_cases import NOW, SCOPE
from test_saved_outcomes import setup


class Search:
    def __init__(self, items=()) -> None:
        self.calls = []
        self.items = items

    def search_cases(self, scope, **kwargs):
        self.calls.append((scope, kwargs))
        return self.items[: kwargs["limit"]]


def test_search_is_authorized_utc_scoped_and_filter_bound_pagination() -> None:
    harness = Harness()
    harness.post()
    harness.post()
    entries = harness.store.list_cases(SCOPE, after=None, limit=25)
    search = Search(entries)
    harness.service._search_directory = search
    status, _, page = harness.request("?q=duplicate&owner=mine&status=active&due=week&limit=1")
    assert status == 200 and len(page["items"]) == 1 and page["next_cursor"]
    scope, call = search.calls[-1]
    assert scope == SCOPE and call["actor_id"] == harness.actor.actor_id
    assert call["today"] == NOW.date()
    assert call["filters"] == CaseFilters("duplicate", "mine", "active", "week")
    cursor = page["next_cursor"]
    assert harness.request("?q=duplicate&owner=mine&status=active&due=week&limit=1&cursor=" + cursor)[0] == 200
    assert harness.request("?q=different&owner=mine&status=active&due=week&cursor=" + cursor)[0] == 400
    assert harness.request("?cursor=" + cursor)[0] == 400
    assert harness.request("/assignees?q=duplicate")[0] == 400
    session = harness.domain.sessions.find_active_session(
        session_id=harness.actor.session_id, actor_id=harness.actor.actor_id, active_at=NOW
    )
    assert session is not None
    harness.domain.sessions.save_session_revocation(
        replace(session, status=SessionStatus.REVOKED, revision=2, revoked_at=NOW),
        replace(harness.store.audit[0], target_id=harness.actor.session_id),
        expected_revision=1,
    )
    previous = len(search.calls)
    assert harness.request("?owner=mine")[0] == 401
    assert len(search.calls) == previous


@pytest.mark.parametrize("query", ["?owner=unknown", "?status=unknown", "?due=unknown", "?q=" + "a" * 121])
def test_invalid_team_filters_are_rejected_before_repository(query) -> None:
    harness = Harness()
    search = Search()
    harness.service._search_directory = search
    assert harness.request(query)[0] == 422
    assert search.calls == []


def test_search_rejects_cross_workspace_repository_output_and_invalid_limits() -> None:
    harness = Harness()
    harness.post()
    entry = harness.store.list_cases(SCOPE, after=None, limit=1)[0]
    search = Search((replace(entry, scope=CaseScope(str(UUID(int=901)), str(UUID(int=902)))),))
    harness.service._search_directory = search
    assert harness.request("?owner=mine")[0] == 503
    with pytest.raises(CaseError, match="Saved case"):
        harness.service.search_cases(harness.actor, SCOPE, filters=CaseFilters(), limit=51)
    harness.as_role(Role.AUDITOR)
    assert harness.request("?owner=mine")[0] == 503  # same malformed repository cannot leak another workspace


def test_cohorts_deduplicate_latest_capture_without_pooling_versions_dates_or_definitions() -> None:
    _, _, _, service, command = setup()
    original = service.record(command)
    later = replace(
        original, observation_id=str(UUID(int=100)), captured_at=NOW + timedelta(seconds=1), follow_up_value=1
    )
    another_record = replace(
        original,
        observation_id=str(UUID(int=101)),
        evidence_json=json.dumps({**json.loads(original.evidence_json), "transaction_key_sha256": "b" * 64}),
    )
    rows = (original, later, another_record)
    (cohort,) = outcome_cohorts(rows)
    assert cohort["observations"] == 3 and cohort["matched_records"] == 2
    assert cohort["transitions"] == {"0→0": 0, "0→1": 0, "1→0": 1, "1→1": 1}
    assert cohort["causal_claim"] is False
    assert outcome_cohorts(tuple(reversed(rows))) == (cohort,)
    for changed in (
        replace(original, follow_up_run_id=str(UUID(int=103))),
        replace(original, observed_on=original.observed_on + timedelta(days=1)),
        replace(original, definition="A different human comparison definition."),
        replace(original, minimum_follow_up_days=7),
        replace(original, action_revision=3),
    ):
        assert len(outcome_cohorts((original, changed))) == 2
    assert outcome_cohorts(()) == ()


@pytest.mark.parametrize("evidence", [{}, {"transaction_key_sha256": "z" * 64}, {"transaction_key_sha256": "short"}])
def test_invalid_cohort_linkage_fails_closed(evidence) -> None:
    _, _, _, service, command = setup()
    original = service.record(command)
    with pytest.raises(OutcomeError):
        outcome_cohorts((replace(original, evidence_json=json.dumps(evidence)),))


def test_outcome_api_exposes_only_authorized_case_cohorts() -> None:
    from test_saved_outcome_api import Harness as OutcomeHarness

    harness = OutcomeHarness()
    harness.post()
    status, _, content = harness.request()
    assert status == 200 and len(content["cohorts"]) == 1
    cohort = content["cohorts"][0]
    assert cohort["case_id"] == harness.command.case_id
    assert cohort["baseline_run_id"] == content["baseline_run_id"]
    assert cohort["transitions"]["1→0"] == 1
    assert "transaction_key_sha256" not in json.dumps(cohort)
