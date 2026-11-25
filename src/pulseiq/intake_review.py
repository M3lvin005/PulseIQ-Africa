"""Self-contained clean saved-intake interface with native selection controls."""

import json
from pathlib import Path


def intake_review_html(*, api_base: str, actor_id: str, nonce: str, upload_origin: str) -> str:
    assets = Path(__file__).parent / "assets"
    config = json.dumps({"base": api_base, "actor": actor_id, "uploadOrigin": upload_origin}).replace("<", "\\u003c")
    return (
        (assets / "intake/review.html")
        .read_text(encoding="utf-8")
        .replace(
            "__CSS__",
            (assets / "quality/review.css").read_text(encoding="utf-8")
            + (assets / "intake/review.css").read_text(encoding="utf-8"),
        )
        .replace("__SCRIPT__", (assets / "intake/review.js").read_text(encoding="utf-8"))
        .replace("__CONFIG__", config)
        .replace("__NONCE__", nonce)
    )
