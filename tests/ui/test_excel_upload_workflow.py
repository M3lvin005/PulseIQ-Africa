"""Real XLSX parsing through the app; only the native uploader transport is mocked."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

import pandas as pd
import pytest
import streamlit as st
from openpyxl import Workbook
from streamlit.testing.v1 import AppTest

from pulseiq.data import load_demo_data

APP_PATH = Path(__file__).resolve().parents[2] / "app.py"


class UploadedWorkbook(BytesIO):
    name = "business.xlsx"


def make_business_workbook(*, formula: bool = False) -> bytes:
    workbook = Workbook()
    initial = workbook.active
    assert initial is not None
    workbook.remove(initial)
    data = load_demo_data().head(60)
    for name, multiplier in (("Portfolio", 1), ("Operations", 2)):
        sheet = workbook.create_sheet(name)
        sheet.append(list(data.columns))
        copied = data.copy()
        copied["transaction_amount"] *= multiplier
        for row in copied.itertuples(index=False, name=None):
            sheet.append(list(row))
        if formula:
            sheet["A2"] = "=1+1"
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def test_excel_sheet_selection_switching_rejection_and_analytics(monkeypatch: pytest.MonkeyPatch) -> None:
    pending = {"file": UploadedWorkbook(make_business_workbook())}

    def upload(*args: object, **kwargs: object) -> UploadedWorkbook | None:
        assert kwargs["type"] == ["csv", "xlsx"]
        return None if kwargs.get("disabled") else pending["file"]

    monkeypatch.setattr(st, "file_uploader", upload)
    app = AppTest.from_file(APP_PATH, default_timeout=20)
    app.session_state["workspace_page"] = "Upload Data"
    app.run()
    assert app.session_state["data"] is None
    next(
        widget for widget in app.checkbox if widget.label == "I confirm this file is synthetic or de-identified"
    ).check().run()
    assert app.session_state["data"] is None
    next(widget for widget in app.selectbox if widget.label == "Worksheet to use").set_value("Portfolio").run()
    assert not app.exception
    first = app.session_state["data"].copy()
    first_metadata = app.session_state["ingestion_metadata"]
    assert len(first) == 60
    assert first_metadata.worksheet == "Portfolio"
    app.session_state["model_bundle"] = "old model sentinel"
    app.session_state["data_currency"] = "NGN"
    next(widget for widget in app.selectbox if widget.label == "Worksheet to use").set_value("Operations").run()
    second = app.session_state["data"].copy()
    assert not app.exception
    assert app.session_state["ingestion_metadata"].sha256 == first_metadata.sha256
    assert app.session_state["ingestion_metadata"].worksheet == "Operations"
    assert pd.to_numeric(second["transaction_amount"]).sum() == pd.to_numeric(first["transaction_amount"]).sum() * 2
    assert app.session_state["model_bundle"] is None
    assert app.session_state["data_currency"] is None
    next(widget for widget in app.radio if widget.label == "Workspace").set_value("Dashboard").run()
    assert not app.exception
    assert len(app.get("plotly_chart")) > 0
    next(widget for widget in app.radio if widget.label == "Workspace").set_value("Report").run()
    assert not app.exception
    assert any(widget.label == "Download accessible HTML report" for widget in app.download_button)
    next(widget for widget in app.radio if widget.label == "Workspace").set_value("Upload Data").run()
    pending["file"] = UploadedWorkbook(make_business_workbook(formula=True))
    next(
        widget for widget in app.checkbox if widget.label == "I confirm this file is synthetic or de-identified"
    ).check().run()
    # A new workbook requires a fresh choice and cannot silently activate its first sheet.
    pd.testing.assert_frame_equal(app.session_state["data"], second)
    next(widget for widget in app.selectbox if widget.label == "Worksheet to use").set_value("Portfolio").run()
    assert not app.exception
    assert any("unsupported_workbook_content" in message.value for message in app.error)
    assert any("previous dataset remains active" in message.value for message in app.warning)
    pd.testing.assert_frame_equal(app.session_state["data"], second)
    next(widget for widget in app.button if widget.label == "Clear workspace").click().run()
    assert app.session_state["data"] is None
    assert "workbook_sheet_choices" not in app.session_state
