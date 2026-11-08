"""Self-contained saved-case screens; all data uses protected HTTP endpoints."""

import json
from pathlib import Path
from typing import Any


def case_review_html(
    *,
    api_base: str,
    case_id: str | None,
    source: dict[str, Any] | None,
    csrf: str,
    nonce: str,
    actor_id: str,
    outcomes_enabled: bool = False,
) -> str:
    assets = Path(__file__).parent / "assets"
    config = json.dumps(
        {"base": api_base, "caseId": case_id, "source": source, "csrf": csrf, "actorId": actor_id}
    ).replace("<", "\\u003c")
    return (
        (assets / "cases/review.html")
        .read_text(encoding="utf-8")
        .replace(
            "__CSS__",
            (assets / "quality/review.css").read_text(encoding="utf-8")
            + (assets / "cases/review.css").read_text(encoding="utf-8"),
        )
        .replace("__SCRIPT__", (assets / "cases/review.js").read_text(encoding="utf-8"))
        .replace("__CONFIG__", config)
        .replace("__NONCE__", nonce)
        .replace(
            "__OUTCOME_LINK__",
            f'<p><a href="{api_base}/{case_id}/outcomes/review">Compare saved outcomes</a></p>'
            if outcomes_enabled and case_id
            else "",
        )
    )


def case_access_html(*, status: int, nonce: str) -> str:
    css = (Path(__file__).parent / "assets/quality/review.css").read_text(encoding="utf-8")
    title = "Sign in to continue" if status == 401 else "This investigation is unavailable"
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>{title} · PulseIQ Africa</title><style nonce="{nonce}">{css}</style></head>'
        f"<body><main><h1>{title}</h1><p>Refresh your access or return to your current workspace.</p>"
        '<a href="/auth/sign-in">Sign in</a> · <a href="/workspace">Your workspaces</a></main></body></html>'
    )
