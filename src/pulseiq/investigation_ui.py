"""Temporary case creation, action recording, evidence review and export."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pandas as pd
import plotly.express as px
import streamlit as st

from .investigation_reports import build_investigation_report_html
from .investigations import (
    Disposition,
    Investigation,
    InvestigationStatus,
    create_investigation,
    dataset_fingerprint,
    export_investigations,
    record_outcome,
    update_investigation,
)
from .ui import render_chart_data_table, render_semantic_table


def render_follow_up_outcomes(item: Investigation, data: pd.DataFrame | None) -> None:
    st.caption(
        "Compare the canonical 0/1 defaulted flag for the same unique transaction. "
        "This does not measure repayment or prove that an action caused a change."
    )
    if item.outcomes:
        selected = st.selectbox(
            "Recorded observation",
            range(len(item.outcomes)),
            format_func=lambda index: f"{index + 1} · {item.outcomes[index].observed_on.isoformat()}",
            key=f"outcome_selection_{item.investigation_id}",
        )
        observation = item.outcomes[selected]
        comparison = pd.DataFrame(
            {
                "Snapshot": ["Original finding", "Follow-up observation"],
                "Defaulted flag": [observation.original_flag, observation.observed_flag],
                "Meaning": [
                    "Flag 1" if value else "Flag 0" for value in (observation.original_flag, observation.observed_flag)
                ],
            }
        )
        figure = px.scatter(
            comparison,
            x="Snapshot",
            y="Meaning",
            hover_data=["Defaulted flag"],
            title="Recorded outcome flags",
            category_orders={"Meaning": ["Flag 0", "Flag 1"]},
        )
        figure.update_traces(marker={"size": 16})
        st.plotly_chart(figure, width="stretch")
        render_chart_data_table("Recorded outcome flags", comparison)
        st.write(f"Confirmed definition: {observation.definition}")
        st.caption(
            f"Observation date: {observation.observed_on.isoformat()} · Linked action: {observation.action_ordinal} · "
            f"Declared window: {observation.minimum_follow_up_days} day(s). Dates and meaning are user-attested."
        )
    if len(item.history) < 2:
        st.info("Record a human action before adding a follow-up observation.")
        return
    if not item.transaction_key_unique:
        st.info("Follow-up matching is unavailable: the original source needs a unique transaction_id.")
        return
    if data is None:
        st.info("Load a follow-up source in Data workspace, then return here. Captured evidence stays available.")
        return
    if dataset_fingerprint(data) == item.source_sha256:
        st.info(
            "The current source has identical content to the original. Recording an unchanged observation "
            "requires confirming it is current as of the observation date; a checksum cannot verify freshness."
        )
    if not {"transaction_id", "defaulted"}.issubset(data.columns):
        st.info("The follow-up source needs transaction_id and the canonical binary defaulted outcome.")
        return
    st.subheader("Record a follow-up observation")
    with st.form(f"outcome_{item.investigation_id}_{len(item.outcomes)}"):
        action_ordinal = st.selectbox(
            "Action to follow up",
            range(2, len(item.history) + 1),
            format_func=lambda ordinal: (
                f"{ordinal} · {item.history[ordinal - 1].action} · {item.history[ordinal - 1].occurred_at.isoformat()}"
            ),
        )
        observed_on = st.date_input("Source observation date", value=datetime.now(UTC).date())
        window = st.number_input("Minimum follow-up days", min_value=0, max_value=3650, value=30, step=1)
        st.caption("Zero permits a same-day check. It does not establish long-term outcome maturity.")
        definition = st.text_input(
            "Shared outcome definition",
            max_chars=500,
            placeholder="Describe precisely what 0 and 1 mean in both sources",
        )
        reason = st.text_input("Observation reason", max_chars=1000)
        confirmed = st.checkbox(
            "I confirm the same transaction identity and outcome definition, and that this source is current "
            "as of the observation date"
        )
        submit = st.form_submit_button("Record observation", type="primary")
    if submit:
        try:
            updated = record_outcome(
                item,
                data,
                action_ordinal=action_ordinal,
                observed_on=observed_on,
                minimum_follow_up_days=int(window),
                definition=definition,
                reason=reason,
                comparability_confirmed=confirmed,
            )
            items: tuple[Investigation, ...] = st.session_state.get("investigations", ())
            if sum(len(candidate.outcomes) for candidate in items) >= 100 and len(updated.outcomes) > len(
                item.outcomes
            ):
                raise ValueError(
                    "This temporary workspace supports 100 observations. Download your work before clearing."
                )
            st.session_state.investigations = tuple(
                updated if candidate.investigation_id == item.investigation_id else candidate for candidate in items
            )
            st.rerun()
        except ValueError as error:
            st.error(str(error))


def render_investigation_intake(data: pd.DataFrame, evaluated: pd.DataFrame, *, source: str, ruleset: str) -> None:
    flagged_positions = [position for position, flagged in enumerate(evaluated["is_suspicious"]) if flagged]
    if not flagged_positions:
        return
    with st.expander("Start an investigation", expanded=False):
        st.caption("Capture a flagged record and its rule evidence before recording follow-up work.")
        fingerprint = dataset_fingerprint(data)

        def label(position: int) -> str:
            row = evaluated.iloc[position]
            identifier = row.get("transaction_id", row.get("customer_id", "Record"))
            return f"Row {position + 1} · {identifier} · {row.get('risk_level', 'Review')}"

        with st.form("investigation_intake"):
            position = st.selectbox(
                "Record to investigate",
                flagged_positions,
                format_func=label,
                key=f"investigation_source_{fingerprint}",
            )
            owner = st.text_input("Responsible person (optional label)", max_chars=120)
            due = st.date_input("Due date (optional)", value=None)
            reason = st.text_input("Why does this need investigation?", max_chars=1000)
            submitted = st.form_submit_button("Create investigation", type="primary")
        if submitted:
            items: tuple[Investigation, ...] = st.session_state.get("investigations", ())
            existing = next(
                (
                    item
                    for item in items
                    if item.source_sha256 == fingerprint
                    and item.source_row == position + 1
                    and item.ruleset_version == ruleset
                ),
                None,
            )
            if existing:
                st.info(f"This record already has investigation {existing.investigation_id[:8]}. Open Investigations.")
            elif len(items) >= 100:
                st.warning(
                    "This temporary workspace supports 100 investigations. Download your work before clearing it."
                )
            else:
                try:
                    item = create_investigation(
                        data,
                        evaluated,
                        row_position=position,
                        source_label=source,
                        ruleset_version=ruleset,
                        reason=reason,
                        owner=owner,
                        due_date=due,
                    )
                    st.session_state.investigations = (*items, item)
                    st.success(
                        f"Investigation {item.investigation_id[:8]} created. Open Investigations to record actions."
                    )
                except ValueError as error:
                    st.error(str(error))


def render_investigations(data: pd.DataFrame | None) -> None:
    st.title("Investigations")
    st.caption(
        "Review captured findings and record human follow-up. This temporary history stays in session memory. "
        "Responsible people are labels; assigning one does not notify anyone or verify their identity."
    )
    items: tuple[Investigation, ...] = st.session_state.get("investigations", ())
    if not items:
        st.info("Start an investigation from a flagged record in Risk review.")
        return
    today = datetime.now(UTC).date()
    open_count = sum(item.current.status is not InvestigationStatus.RESOLVED for item in items)
    overdue_count = sum(
        item.current.status is not InvestigationStatus.RESOLVED
        and item.current.due_date is not None
        and item.current.due_date < today
        for item in items
    )
    first, second, third = st.columns(3)
    first.metric("Open investigations", open_count)
    second.metric("Overdue actions", overdue_count)
    third.metric("Resolved", len(items) - open_count)
    status_filter = st.selectbox("Investigation status", ["All", *InvestigationStatus])
    visible = [item for item in items if status_filter == "All" or item.current.status == status_filter]
    st.download_button(
        "Download investigation history",
        export_investigations(items),
        file_name="pulseiq-investigations.json",
        mime="application/json",
    )
    if not visible:
        st.info("No investigations match this status. Choose All to see the full history.")
        return
    selected_id = st.selectbox(
        "Investigation",
        [item.investigation_id for item in visible],
        format_func=lambda value: next(
            f"{item.investigation_id[:8]} · Row {item.source_row} · {item.current.status}"
            for item in visible
            if item.investigation_id == value
        ),
    )
    item = next(item for item in visible if item.investigation_id == selected_id)
    st.download_button(
        "Download investigation HTML report",
        build_investigation_report_html((item,)).encode("utf-8"),
        file_name=f"pulseiq-investigation-{item.investigation_id[:8]}.html",
        mime="text/html",
    )
    if data is None or dataset_fingerprint(data) != item.source_sha256:
        st.warning("The active dataset differs from this investigation. Review the captured evidence below.")
    evidence_tab, action_tab, outcome_tab, history_tab = st.tabs(
        ["Captured evidence", "Record action", "Follow-up outcomes", "History"]
    )
    with evidence_tab:
        st.caption(f"Source: {item.source_label} · Source row: {item.source_row} · Rules: {item.ruleset_version}")
        st.caption("Source rows count data records from 1, excluding the file header.")
        render_semantic_table("Captured finding evidence", pd.DataFrame(json.loads(item.evidence_json)))
        with st.expander("Snapshot references"):
            st.text(f"Source SHA-256: {item.source_sha256}\nEvidence SHA-256: {item.evidence_sha256}")
            st.caption("Checksums identify the captured values; they are not an independent audit signature.")
    with action_tab:
        current = item.current
        st.write(f"Current status: {current.status} · Responsible person: {current.owner or 'Unassigned'}")
        st.caption("A resolution records follow-up; it does not change source data or clear the original risk flag.")
        with st.form(f"action_{item.investigation_id}_{len(item.history)}"):
            options = list(InvestigationStatus)
            if current.status is InvestigationStatus.RESOLVED:
                options = [InvestigationStatus.OPEN, InvestigationStatus.IN_PROGRESS]
                st.info("This investigation is resolved. Record a reason to reopen it.")
            target = st.selectbox(
                "New status", options, index=options.index(current.status) if current.status in options else 0
            )
            owner = st.text_input("Responsible person", value=current.owner, max_chars=120)
            due = st.date_input("Action due date (optional)", value=current.due_date)
            disposition_label = st.selectbox("Resolution disposition", ["Choose when resolving", *Disposition])
            reason = st.text_input("Action taken or reason for change", max_chars=1000)
            submit = st.form_submit_button("Record action", type="primary")
        if submit:
            try:
                updated = update_investigation(
                    item,
                    status=target,
                    owner=owner,
                    due_date=due,
                    reason=reason,
                    disposition=Disposition(disposition_label) if disposition_label in list(Disposition) else None,
                )
                st.session_state.investigations = tuple(
                    updated if candidate.investigation_id == item.investigation_id else candidate for candidate in items
                )
                st.rerun()
            except ValueError as error:
                st.error(str(error))
    with outcome_tab:
        render_follow_up_outcomes(item, data)
    with history_tab:
        st.caption(
            "Append-only within this session. Names and actions are self-reported, not authenticated team activity."
        )
        render_semantic_table(
            "Investigation action history",
            pd.DataFrame(
                [
                    {
                        "Time (UTC)": event.occurred_at.isoformat(),
                        "Action": event.action,
                        "Status": event.status.value,
                        "Responsible person": event.owner or "Unassigned",
                        "Due": str(event.due_date or "Not set"),
                        "Reason": event.reason,
                        "Disposition": event.disposition.value if event.disposition else "None",
                    }
                    for event in item.history
                ]
            ),
        )
