"""Accessible investigation reports with explicit, per-snapshot lineage."""

from __future__ import annotations

import json
from html import escape

from .investigations import Investigation

REPORT_DISCLOSURE = (
    "Temporary anonymous workspace. Names, observation dates and outcome definitions are user attestations. "
    "Snapshots may belong to different source versions than the current portfolio summary. "
    "A flag change is an observation, not evidence that an action caused it. "
    "Checksums identify values; this report is not a signed or independently secured audit trail."
)


def investigation_sections(items: tuple[Investigation, ...]) -> tuple[tuple[str, tuple[tuple[str, str], ...]], ...]:
    """Provide identical exact-value content to HTML and PDF renderers."""
    sections: list[tuple[str, tuple[tuple[str, str], ...]]] = []
    for item in items:
        fields = [
            ("Investigation", item.investigation_id),
            ("Current status", item.current.status.value),
            ("Original source", item.source_label),
            ("Original source SHA-256", item.source_sha256),
            ("Original source row (excluding header)", str(item.source_row)),
            ("Ruleset", item.ruleset_version),
            ("Evidence SHA-256", item.evidence_sha256),
        ]
        sections.append((f"Investigation {item.investigation_id}", tuple(fields)))
        evidence = json.loads(item.evidence_json)[0]
        sections.append(
            ("Original captured evidence", tuple((str(key), str(value)) for key, value in evidence.items()))
        )
        for ordinal, event in enumerate(item.history, start=1):
            sections.append(
                (
                    f"Action {ordinal}: {event.action}",
                    (
                        ("Recorded at (UTC)", event.occurred_at.isoformat()),
                        ("Status", event.status.value),
                        ("Responsible person (unverified label)", event.owner or "Unassigned"),
                        ("Due date", str(event.due_date or "Not set")),
                        ("Reason", event.reason),
                        ("Disposition", event.disposition.value if event.disposition else "Not set"),
                    ),
                )
            )
        if not item.outcomes:
            sections.append(("Follow-up outcomes", (("Status", "No follow-up observation has been recorded."),)))
        for ordinal, observation in enumerate(item.outcomes, start=1):
            sections.append(
                (
                    f"Follow-up observation {ordinal}",
                    (
                        ("Captured at (UTC)", observation.captured_at.isoformat()),
                        ("Linked action ordinal", str(observation.action_ordinal)),
                        ("Attested observation date", observation.observed_on.isoformat()),
                        ("Declared minimum follow-up days", str(observation.minimum_follow_up_days)),
                        ("Confirmed definition", observation.definition),
                        ("Reason", observation.reason),
                        ("Original defaulted flag", str(observation.original_flag)),
                        ("Observed defaulted flag", str(observation.observed_flag)),
                        ("Follow-up source SHA-256", observation.source_sha256),
                        ("Follow-up source row", str(observation.source_row)),
                        ("Follow-up evidence SHA-256", observation.evidence_sha256),
                    ),
                )
            )
            captured = json.loads(observation.evidence_json)[0]
            sections.append(
                ("Follow-up captured evidence", tuple((str(key), str(value)) for key, value in captured.items()))
            )
    return tuple(sections)


def investigation_appendix_html(items: tuple[Investigation, ...]) -> str:
    if not items:
        return ""
    sections = "".join(
        f"<section><h3>{escape(title)}</h3><dl>"
        + "".join(f"<dt>{escape(label)}</dt><dd>{escape(value)}</dd>" for label, value in fields)
        + "</dl></section>"
        for title, fields in investigation_sections(items)
    )
    return (
        '<section aria-labelledby="investigation-history">'
        '<h2 id="investigation-history">Investigations and outcomes</h2>'
        f"<p>{escape(REPORT_DISCLOSURE)}</p>{sections}</section>"
    )


def build_investigation_report_html(items: tuple[Investigation, ...]) -> str:
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>PulseIQ investigation report</title></head><body><main><h1>PulseIQ investigation report</h1>"
        + investigation_appendix_html(items)
        + "</main></body></html>"
    )
