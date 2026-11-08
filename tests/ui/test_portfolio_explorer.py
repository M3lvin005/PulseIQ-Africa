from pathlib import Path

import pandas as pd
from streamlit.testing.v1 import AppTest

APP = Path(__file__).resolve().parents[2] / "app.py"


def test_comparison_selectors_link_evidence_and_preserve_source() -> None:
    data = pd.DataFrame(
        {
            "transaction_id": ["a", "b", "c", "d"],
            "date": ["2026-01-01", "2026-01-02", "2026-02-01", "2026-02-02"],
            "transaction_amount": [100, 20, 180, 10],
            "segment": ["A", "B", "A", "B"],
        }
    )
    app = AppTest.from_file(APP, default_timeout=20)
    app.session_state["data"] = data
    app.session_state["data_source"] = "Synthetic comparison"
    app.session_state["data_currency"] = "NGN"
    app.run()
    next(r for r in app.radio if r.label == "Workspace").set_value("Portfolio").run()
    assert not app.exception
    next(s for s in app.selectbox if s.label == "Compare contributions by").set_value("segment").run()
    next(s for s in app.selectbox if s.label == "Inspect contribution").set_value("A").run()
    assert not app.exception
    assert any("Comparison detail: 2 usable records" in c.value for c in app.caption)
    next(r for r in app.radio if r.label == "Inspect period").set_value("2026-02").run()
    assert any("Comparison detail: 1 usable records" in c.value for c in app.caption)
    assert any(m.label == "Observed change" and m.value == "NGN +70.00" for m in app.metric)
    assert any(b.label == "Download Comparison supporting records data" for b in app.get("download_button"))
    pd.testing.assert_frame_equal(app.session_state["data"], data)


def test_unconfirmed_currency_does_not_render_financial_comparison() -> None:
    app = AppTest.from_file(APP, default_timeout=20)
    app.session_state["data"] = pd.DataFrame({"date": ["2026-01-01", "2026-02-01"], "transaction_amount": [1, 2]})
    app.session_state["data_source"] = "Synthetic comparison"
    app.run()
    next(r for r in app.radio if r.label == "Workspace").set_value("Portfolio").run()
    assert not app.exception
    assert not any(s.label == "Comparison month" for s in app.selectbox)
