"""Tests for the no-login portable workspace bundle (.json)."""

from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path

import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from pulseiq.anomaly import RULESET_VERSION, detect_anomalies
from pulseiq.business import BusinessModule, sample_business_data
from pulseiq.data import load_demo_data
from pulseiq.investigations import (
    Disposition,
    InvestigationStatus,
    create_investigation,
    update_investigation,
)
from pulseiq.workspace_bundle import (
    WORKSPACE_BUNDLE_VERSION,
    WorkspaceBundleError,
    export_workspace_bundle,
    import_workspace_bundle,
)

APP = Path(__file__).resolve().parents[1] / "app.py"


def test_workspace_bundle_roundtrip_handles_nans_business_modules_and_investigations():
    df = load_demo_data()
    anomalies = detect_anomalies(df)
    flagged_pos = int(anomalies.index[anomalies["is_suspicious"]][0])
    inv = create_investigation(
        df,
        anomalies,
        row_position=flagged_pos,
        source_label="Demo",
        ruleset_version=RULESET_VERSION,
        reason="High risk score needs review.",
    )
    inv = update_investigation(
        inv,
        status=InvestigationStatus.RESOLVED,
        owner="Analyst",
        due_date=None,
        reason="Reviewed and confirmed with borrower.",
        disposition=Disposition.FOLLOW_UP_COMPLETED,
    )
    sales_df = sample_business_data(BusinessModule.SALES)
    ui_state = {
        "business_module": "sales",
        "business_currency_sales": "NGN",
        "business_months_abc": ["2026-06", "2026-07"],
    }
    bundle_bytes = export_workspace_bundle(
        data=df,
        data_source="Demo",
        data_currency="NGN",
        workspace_page="Dashboard",
        investigations=(inv,),
        business_datasets={"business_sample_sales": sales_df},
        ui_state=ui_state,
    )
    restored = import_workspace_bundle(bundle_bytes)
    assert restored.data is not None and len(restored.data) == len(df)
    assert restored.data_source == "Demo"
    assert restored.data_currency == "NGN"
    assert restored.workspace_page == "Dashboard"
    assert len(restored.investigations) == 1
    assert restored.investigations[0].current.disposition is Disposition.FOLLOW_UP_COMPLETED
    assert "business_sample_sales" in restored.business_datasets
    assert len(restored.business_datasets["business_sample_sales"]) == len(sales_df)
    assert restored.ui_state == ui_state


def test_workspace_bundle_rejects_tampering_invalid_version_and_privacy_violations():
    df = pd.DataFrame({"date": ["2026-01-01"], "amount": [100]})
    bundle_bytes = export_workspace_bundle(
        data=df,
        data_source="Test",
        data_currency="NGN",
        workspace_page="Home",
    )
    tampered = json.loads(bundle_bytes.decode("utf-8"))
    tampered["data_currency"] = "USD"
    with pytest.raises(WorkspaceBundleError, match="checksum"):
        import_workspace_bundle(json.dumps(tampered).encode("utf-8"))

    bad_ver = json.loads(bundle_bytes.decode("utf-8"))
    bad_ver["version"] = "wrong/0"
    with pytest.raises(WorkspaceBundleError, match="version"):
        import_workspace_bundle(json.dumps(bad_ver).encode("utf-8"))

    with pytest.raises(WorkspaceBundleError, match="UTF-8 JSON"):
        import_workspace_bundle(b"not-json")

    assert WORKSPACE_BUNDLE_VERSION == "pulseiq-workspace/1"


class _UploadedBundle(BytesIO):
    name = "pulseiq-workspace.json"


def test_streamlit_save_clear_reopen_without_login(monkeypatch: pytest.MonkeyPatch):
    captured: dict[str, bytes | None] = {"bundle": None, "upload": None}
    real_download_button = st.download_button
    real_file_uploader = st.file_uploader

    def spy_download_button(label: str, data: object, *args: object, **kwargs: object) -> bool:
        if label == "Save workspace file (.json)" and isinstance(data, bytes):
            captured["bundle"] = data
        return real_download_button(label, data, *args, **kwargs)

    def spy_file_uploader(label: str, *args: object, **kwargs: object) -> object:
        if kwargs.get("key") == "reopen_workspace_bundle" and captured["upload"] is not None:
            return _UploadedBundle(captured["upload"])
        return real_file_uploader(label, *args, **kwargs)

    monkeypatch.setattr(st, "download_button", spy_download_button)
    monkeypatch.setattr(st, "file_uploader", spy_file_uploader)

    app = AppTest.from_file(APP, default_timeout=30).run()
    assert not any(b.label == "Open connected storage" for b in app.get("link_button"))
    next(b for b in app.button if b.label == "Try demo dataset").click().run()
    assert not app.exception

    next(c for c in app.checkbox if c.label == "Save or reopen workspace file").check().run()
    assert not app.exception
    assert any(b.label == "Save workspace file (.json)" for b in app.get("download_button"))
    assert any(u.label == "Workspace file (.json)" for u in app.get("file_uploader"))
    assert isinstance(captured["bundle"], bytes)

    next(b for b in app.button if b.label == "Clear workspace").click().run()
    assert app.session_state["data"] is None

    # Seed unrelated business state to confirm reopening cleanly replaces the previous workspace.
    app.session_state["business_sample_inventory"] = pd.DataFrame({"sku": ["OLD-1"]})
    app.session_state["business_currency_inventory"] = "KES"
    app.session_state["business_module"] = "inventory"

    captured["upload"] = captured["bundle"]
    next(c for c in app.checkbox if c.label == "Save or reopen workspace file").check().run()
    assert not app.exception
    assert app.session_state["data"] is not None and len(app.session_state["data"]) == 5000
    assert app.session_state["data_currency"] == "NGN"
    assert "business_sample_inventory" not in app.session_state
    assert "business_currency_inventory" not in app.session_state
    assert "business_module" not in app.session_state
