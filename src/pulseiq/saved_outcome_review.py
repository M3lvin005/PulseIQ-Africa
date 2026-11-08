"""Clean same-origin saved outcome review surface."""

import html
import json
from importlib.resources import files


def saved_outcome_review_html(*, api_base: str, actor_id: str, csrf_token: str, nonce: str) -> str:
    assets = files("pulseiq").joinpath("assets", "outcomes")
    template = assets.joinpath("review.html").read_text(encoding="utf-8")
    config = json.dumps({"api": api_base, "actor": actor_id, "csrf": csrf_token}).replace("<", "\\u003c")
    return (
        template.replace("__NONCE__", html.escape(nonce, quote=True))
        .replace("__CONFIG__", config)
        .replace("__STYLE__", assets.joinpath("review.css").read_text(encoding="utf-8"))
        .replace("__SCRIPT__", assets.joinpath("review.js").read_text(encoding="utf-8"))
    )
