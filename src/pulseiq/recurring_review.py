"""Accessible recurring-source status, reconciliation and explicit recovery controls."""

from __future__ import annotations

from html import escape
from pathlib import Path
from typing import Any


def recurring_review_html(*, status: dict[str, Any], api_base: str, nonce: str, csrf: str, actor_id: str) -> str:
    def cell(value: Any) -> str:
        return escape(str(value)) if value is not None else "Never"

    rows: list[str] = []
    for source in status["sources"]:
        downstream = source.get("import_status")
        error = source["error_code"] or (
            "Imported version needs review: " + downstream
            if downstream in {"failed", "quarantined", "cancelled"}
            else None
        )
        state = (
            "Needs attention"
            if error
            else "Stale"
            if source.get("stale")
            else "Scheduled"
            if source["enabled"]
            else "Paused"
        )
        actions = ""
        if source["actor_id"] == actor_id:
            actions = " ".join(
                f'<button type="button" data-source="{cell(source["connection_id"])}" '
                f'data-action="{action}">{label}</button>'
                for action, label in (("retry", "Refresh now"), ("pause", "Pause"), ("resume", "Resume"))
            )
        rows.append(
            f'<tr><th scope="row">{cell(source["label"])}</th><td>{cell(source["kind"])}</td>'
            f"<td>{state}<br>{cell(error) if error else ''}</td><td>{cell(source['last_success_at'])}</td>"
            f"<td>{cell(source['next_refresh_at'])}</td><td>{actions or 'View only'}</td></tr>"
        )
    histories = []
    for run in status["history"]:
        summary = run["summary"]
        counts = ", ".join(
            f"{key}: {summary[key]}" for key in ("rows", "added", "removed", "changed") if key in summary
        )
        version = cell(run["dataset_version_id"]) if run["dataset_version_id"] else "No new version"
        alert = run["error_code"] or (
            "Import needs review" if run.get("import_status") in {"failed", "quarantined", "cancelled"} else "None"
        )
        histories.append(
            f"<tr><td>{cell(run['occurred_at'])}</td><td>{cell(run['status'])}"
            f"<br>{cell(run['import_status']) if run.get('import_status') else ''}</td>"
            f"<td>{cell(counts)}</td><td>{version}</td>"
            f"<td>{cell(alert)}</td></tr>"
        )
    safe_base, safe_csrf = escape(api_base, quote=True), escape(csrf, quote=True)
    template = (Path(__file__).parent / "assets" / "connections" / "review.html").read_text(encoding="utf-8")
    values = {
        "__NONCE__": escape(nonce, quote=True),
        "__BASE__": safe_base,
        "__CSRF__": safe_csrf,
        "__SOURCES__": "".join(rows) or '<tr><td colspan="6">No recurring sources configured.</td></tr>',
        "__HISTORY__": "".join(histories) or '<tr><td colspan="5">No refreshes yet.</td></tr>',
    }
    for key, value in values.items():
        template = template.replace(key, value)
    return template
