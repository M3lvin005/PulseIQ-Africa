"""Exercise finding-to-action workflow without an account or database."""

from pathlib import Path

from streamlit.testing.v1 import AppTest

from pulseiq.data import load_demo_data
from pulseiq.investigations import InvestigationStatus

APP_PATH = Path(__file__).resolve().parents[2] / "app.py"


def test_anonymous_investigation_create_resolve_reopen_and_clear() -> None:
    app = AppTest.from_file(APP_PATH, default_timeout=20)
    app.session_state["data"] = load_demo_data().head(60)
    app.session_state["data_source"] = "test-source.csv"
    app.session_state["workspace_page"] = "Anomaly Detection"
    app.run()
    next(widget for widget in app.text_input if widget.label == "Why does this need investigation?").input(
        "Check the flagged source record"
    )
    next(widget for widget in app.button if widget.label == "Create investigation").click().run()
    assert not app.exception
    items = app.session_state["investigations"]
    assert len(items) == 1
    captured = items[0].evidence_json
    # Replaying the create form must not create a second case for the same finding.
    next(widget for widget in app.button if widget.label == "Create investigation").click().run()
    assert len(app.session_state["investigations"]) == 1
    next(widget for widget in app.radio if widget.label == "Workspace").set_value("Investigations").run()
    assert not app.exception
    next(widget for widget in app.selectbox if widget.label == "New status").set_value("Resolved")
    next(widget for widget in app.selectbox if widget.label == "Resolution disposition").set_value("No action required")
    next(widget for widget in app.text_input if widget.label == "Responsible person").input("Reviewer A")
    next(widget for widget in app.text_input if widget.label == "Action taken or reason for change").input(
        "Compared evidence and completed follow-up"
    )
    next(widget for widget in app.button if widget.label == "Record action").click().run()
    assert not app.exception
    resolved = app.session_state["investigations"][0]
    assert resolved.current.status is InvestigationStatus.RESOLVED
    assert resolved.current.owner == "Reviewer A"
    assert len(resolved.history) == 2
    assert resolved.evidence_json == captured
    next(widget for widget in app.text_input if widget.label == "Action taken or reason for change").input(
        "Reopen to inspect new evidence"
    )
    next(widget for widget in app.button if widget.label == "Record action").click().run()
    assert app.session_state["investigations"][0].current.status is InvestigationStatus.OPEN
    assert len(app.session_state["investigations"][0].history) == 3
    assert any(widget.label == "Download investigation history" for widget in app.download_button)
    follow_up = app.session_state["data"].copy()
    original_row = resolved.source_row - 1
    follow_up.iloc[original_row, follow_up.columns.get_loc("defaulted")] = 1 - int(
        follow_up.iloc[original_row]["defaulted"]
    )
    app.session_state["data"] = follow_up
    app.run()
    next(widget for widget in app.text_input if widget.label == "Shared outcome definition").input(
        "Source-authoritative defaulted flag, 0 absent and 1 present"
    )
    next(widget for widget in app.text_input if widget.label == "Observation reason").input(
        "Compared the matching transaction in a follow-up extract"
    )
    next(widget for widget in app.checkbox if widget.label.startswith("I confirm the same transaction")).check()
    next(widget for widget in app.button if widget.label == "Record observation").click().run()
    assert not app.session_state["investigations"][0].outcomes
    assert any("not elapsed" in message.value for message in app.error)
    next(widget for widget in app.number_input if widget.label == "Minimum follow-up days").set_value(0)
    next(widget for widget in app.button if widget.label == "Record observation").click().run()
    assert not app.exception
    assert len(app.session_state["investigations"][0].outcomes) == 1
    assert app.session_state["investigations"][0].evidence_json == captured
    assert any(widget.label == "Download investigation HTML report" for widget in app.download_button)
    assert len(app.get("plotly_chart")) >= 1
    next(widget for widget in app.radio if widget.label == "Workspace").set_value("Report").run()
    assert not app.exception
    assert next(
        widget for widget in app.checkbox if widget.label == "Include investigations and recorded outcomes"
    ).value
    next(widget for widget in app.radio if widget.label == "Workspace").set_value("Investigations").run()
    app.session_state["data"] = load_demo_data().head(20)
    app.run()
    assert any("active dataset differs" in message.value for message in app.warning)
    next(widget for widget in app.button if widget.label == "Clear workspace").click().run()
    assert not app.exception
    assert app.session_state["investigations"] == ()
    assert app.session_state["data"] is None
