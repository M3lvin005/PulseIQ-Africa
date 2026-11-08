"""Self-contained browser review surface; all data and writes use protected APIs."""

from __future__ import annotations

import json
from pathlib import Path


def quality_review_html(*, api_base: str, csrf_token: str, nonce: str, case_api: str | None = None) -> str:
    assets = Path(__file__).parent / "assets" / "quality"
    config = json.dumps({"base": api_base, "csrf": csrf_token, "caseApi": case_api}).replace("<", "\\u003c")
    return (
        (assets / "review.html")
        .read_text(encoding="utf-8")
        .replace("__CSS__", (assets / "review.css").read_text(encoding="utf-8"))
        .replace("__SCRIPT__", (assets / "review.js").read_text(encoding="utf-8"))
        .replace("__CONFIG__", config)
        .replace("__NONCE__", nonce)
    )
