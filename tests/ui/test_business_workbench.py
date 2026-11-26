from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

APP = Path(__file__).resolve().parents[2] / "app.py"


def test_business_navigation_and_upload_do_not_require_portfolio_fields() -> None:
    app = AppTest.from_file(APP, default_timeout=30).run()
    next(widget for widget in app.radio if widget.label == "Workspace").set_value("Business modules").run()
    assert not app.exception
    assert any("Portfolio-specific fields are not required" in item.value for item in app.info)
    assert any(item.label == "Upload de-identified business data" for item in app.get("file_uploader"))


def test_mobile_more_discovers_business_workbench() -> None:
    app = AppTest.from_file(APP, default_timeout=30)
    app.session_state["workspace_page"] = "About Project"
    app.run()
    next(widget for widget in app.button if widget.label == "Explore business modules").click().run()
    assert not app.exception
    assert app.session_state["workspace_page"] == "Business Modules"
    assert any(item.label == "Upload de-identified business data" for item in app.get("file_uploader"))


def test_sample_business_data_and_html_report_work_for_all_modules() -> None:
    from pulseiq.business import (
        DEFINITIONS,
        BusinessModule,
        business_report_html,
        business_snapshot,
        prepare_business,
        sample_business_data,
    )

    for module in BusinessModule:
        df = sample_business_data(module)
        assert not df.empty
        cols = {c: c for c in (*DEFINITIONS[module].required, *DEFINITIONS[module].optional) if c in df.columns}
        evidence = prepare_business(df, module=module, mappings=cols, currency="NGN")
        snap = business_snapshot(evidence)
        html = business_report_html(snap)
        assert DEFINITIONS[module].title in html and "<table" in html

    app = AppTest.from_file(APP, default_timeout=30)
    app.session_state["workspace_page"] = "Business Modules"
    app.run()
    next(b for b in app.button if b.label == "Load sample sales data").click().run()
    assert not app.exception
    assert any(cb.label.startswith("I confirm") for cb in app.checkbox)


@pytest.mark.parametrize(
    ("module", "measures", "expected_label", "expected_value"),
    [
        ("sales", {"revenue": [100, 250], "cost": [80, 100]}, "Gross Profit", "NGN 170.00"),
        ("inventory", {"item": ["sku-a", "sku-a"], "on_hand": [20, 5], "reorder_point": [10, 10]}, "On Hand", "5"),
        ("operations", {"planned": [100, 10], "completed": [50, 10]}, "Completed", "60"),
        ("finance", {"inflow": [100, 0], "outflow": [40, 80]}, "Net Flow", "NGN -20.00"),
    ],
)
def test_module_charts_filters_and_exports_work_without_changing_source(
    module: str, measures: dict[str, list[object]], expected_label: str, expected_value: str
) -> None:
    frame = pd.DataFrame({"date": ["2026-01-01", "2026-02-01"], "category": ["A", "A"], **measures})
    app = AppTest.from_file(APP, default_timeout=30)
    app.session_state["data"] = frame
    app.session_state["workspace_page"] = "Business Modules"
    app.run()
    next(widget for widget in app.selectbox if widget.label == "Business module").set_value(module).run()
    next(widget for widget in app.radio if widget.label == "Analysis source").set_value(
        "Current workspace dataset"
    ).run()
    next(widget for widget in app.text_input if widget.label.startswith("Currency code")).set_value("NGN")
    next(widget for widget in app.checkbox if widget.label.startswith("I confirm")).check().run()
    assert not app.exception
    assert not app.error
    assert any(metric.label == expected_label and metric.value == expected_value for metric in app.metric)
    assert len(app.get("plotly_chart")) >= 3
    assert any(item.label == "Download evidence CSV" for item in app.get("download_button"))
    next(widget for widget in app.multiselect if widget.label == "Observed months").set_value(["2026-01"]).run()
    assert not app.exception
    assert any("At least two observed months" in item.value for item in app.info)
    pd.testing.assert_frame_equal(app.session_state["data"], frame)


def test_unconfirmed_mapping_and_empty_filters_do_not_show_invented_totals() -> None:
    app = AppTest.from_file(APP, default_timeout=30)
    app.session_state["data"] = pd.DataFrame({"date": ["2026-01-01"], "category": ["A"], "revenue": [10]})
    app.session_state["workspace_page"] = "Business Modules"
    app.run()
    next(widget for widget in app.radio if widget.label == "Analysis source").set_value(
        "Current workspace dataset"
    ).run()
    assert not app.metric
    next(widget for widget in app.checkbox if widget.label.startswith("I confirm")).check().run()
    assert not app.exception
    assert any(item.label == "Gross Profit" and item.value == "Unavailable" for item in app.metric)
    next(widget for widget in app.multiselect if widget.label == "Categories").set_value([]).run()
    assert not app.exception
    assert not app.metric
    assert any("No observations match" in item.value for item in app.error)


def test_category_drilldown_recovers_when_filters_remove_selected_category() -> None:
    app = AppTest.from_file(APP, default_timeout=30)
    app.session_state["data"] = pd.DataFrame(
        {
            "date": ["2026-01-01", "2026-02-01"],
            "category": ["A", "B"],
            "revenue": [10, 20],
        }
    )
    app.session_state["workspace_page"] = "Business Modules"
    app.run()
    next(widget for widget in app.radio if widget.label == "Analysis source").set_value(
        "Current workspace dataset"
    ).run()
    next(widget for widget in app.checkbox if widget.label.startswith("I confirm")).check().run()
    next(widget for widget in app.selectbox if widget.label == "Inspect category").set_value("A").run()
    next(widget for widget in app.multiselect if widget.label == "Categories").set_value(["B"]).run()
    assert not app.exception
    assert next(widget for widget in app.selectbox if widget.label == "Inspect category").value is None
    assert any(item.label == "Revenue" and "20.00" in item.value for item in app.metric)


def test_same_shape_source_replacement_requires_fresh_confirmation() -> None:
    app = AppTest.from_file(APP, default_timeout=30)
    original = pd.DataFrame({"date": ["2026-01-01"], "category": ["A"], "revenue": [10]})
    app.session_state["data"] = original
    app.session_state["workspace_page"] = "Business Modules"
    app.session_state["business_source_mode"] = "Current workspace dataset"
    app.run()
    next(widget for widget in app.checkbox if widget.label.startswith("I confirm")).check().run()
    assert app.metric
    replacement = original.assign(revenue=999)
    app.session_state["data"] = replacement
    app.run()
    assert not app.exception
    assert next(widget for widget in app.checkbox if widget.label.startswith("I confirm")).value is False
    assert not app.metric
    next(widget for widget in app.checkbox if widget.label.startswith("I confirm")).check().run()
    assert any(item.label == "Revenue" and "999.00" in item.value for item in app.metric)


def test_clear_workspace_removes_business_state_without_affecting_another_session() -> None:
    frame = pd.DataFrame({"date": ["2026-01-01"], "category": ["A"], "revenue": [10]})
    sessions = []
    for _ in range(2):
        app = AppTest.from_file(APP, default_timeout=30)
        app.session_state["data"] = frame.copy()
        app.session_state["workspace_page"] = "Business Modules"
        app.session_state["business_source_mode"] = "Current workspace dataset"
        app.run()
        next(widget for widget in app.checkbox if widget.label.startswith("I confirm")).check().run()
        next(widget for widget in app.selectbox if widget.label == "Inspect category").set_value("A").run()
        sessions.append(app)
    cleared, retained = sessions
    # Hidden upload widget state can coexist with active-workspace analysis. It
    # must be cleared along with mappings/confirmation/drill-down, not only data.
    cleared.session_state["business_upload"] = b"private source bytes"
    next(widget for widget in cleared.button if widget.label == "Clear workspace").click().run()
    assert not cleared.exception
    assert cleared.session_state["data"] is None
    assert cleared.session_state["workspace_page"] == "Home"
    assert not any(key.startswith("business_") for key in cleared.session_state)
    retained.run()
    assert not retained.exception
    assert next(widget for widget in retained.checkbox if widget.label.startswith("I confirm")).value is True
    assert next(widget for widget in retained.selectbox if widget.label == "Inspect category").value == "A"
    pd.testing.assert_frame_equal(retained.session_state["data"], frame)
