"""Self-contained protected activation review using the shared clean materials."""

import json
from pathlib import Path


def activation_review_html(*, api_base: str, run_id: str, actor_id: str, nonce: str) -> str:
    assets = Path(__file__).parent / "assets"
    config = json.dumps({"base": api_base, "run": run_id, "actorId": actor_id}).replace("<", "\\u003c")
    return (
        (assets / "activation/review.html")
        .read_text(encoding="utf-8")
        .replace(
            "__CSS__",
            (assets / "quality/review.css").read_text(encoding="utf-8")
            + (assets / "activation/review.css").read_text(encoding="utf-8"),
        )
        .replace("__SCRIPT__", (assets / "activation/review.js").read_text(encoding="utf-8"))
        .replace("__CONFIG__", config)
        .replace("__NONCE__", nonce)
    )


def activation_access_html(*, status: int, nonce: str) -> str:
    css = (Path(__file__).parent / "assets/quality/review.css").read_text(encoding="utf-8")
    title = "Sign in to continue" if status == 401 else "Version review unavailable"
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>{title} · PulseIQ Africa</title><style nonce="{nonce}">{css}</style></head>'
        f"<body><main><h1>{title}</h1><p>Refresh your access or return to your workspace.</p>"
        '<a href="/auth/sign-in">Sign in</a> · <a href="/workspace">Your workspaces</a></main></body></html>'
    )
