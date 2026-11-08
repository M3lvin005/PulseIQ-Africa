"""Accessible saved analysis and standalone aggregate report rendering."""

from __future__ import annotations

import json
from dataclasses import asdict
from html import escape
from pathlib import Path
from urllib.parse import urlencode

from .portfolio_metrics import MetricStatus
from .saved_analysis import SUPPORTED_CAPABILITIES, SavedPortfolioSnapshot, snapshot_json

_ASSETS = Path(__file__).parent / "assets"


def saved_analysis_html(snapshot: SavedPortfolioSnapshot, *, api_base: str, nonce: str, report: bool = False) -> str:
    lineage = snapshot.lineage
    source = (
        f"Version {lineage.dataset_version_id} · activation revision {lineage.activation_revision}. "
        f"Generated {snapshot.generated_at.isoformat()}."
    )
    controls = ""
    navigation = '<a href="/workspace">Your workspaces</a>'
    if not report:
        links = []
        for capability in SUPPORTED_CAPABILITIES:
            if capability.value not in lineage.activated_capabilities:
                continue
            href = f"{api_base}/review?{urlencode({'capability': capability.value})}"
            links.append(f'<a href="{escape(href)}">{escape(capability.value.replace("_", " ").title())}</a>')
        navigation += " · " + " · ".join(links)
        report_query = urlencode(
            {
                "capability": snapshot.selected_capability,
                "activation": lineage.activation_id,
                "revision": lineage.activation_revision,
            }
        )
        controls = (
            f'<a class="action" href="{escape(api_base + "/report?" + report_query)}">Download HTML report</a>'
            '<p class="fine">The download rechecks access and this exact activation. If the active version changes, '
            "refresh this view before downloading.</p>"
        )
    metric_rows = []
    for metric in snapshot.metrics:
        value = "Unavailable" if metric.status is MetricStatus.UNAVAILABLE else str(metric.value)
        unit = metric.currency or metric.unit
        explanation = metric.unavailable_reason or ""
        if metric.recovery:
            explanation += " " + metric.recovery
        metric_rows.append(
            f'<tr><th scope="row">{escape(metric.label)}</th><td>{escape(value)}</td>'
            f"<td>{escape(unit)}</td><td>{escape(metric.quality_status.value)}</td>"
            f"<td>{escape(metric.definition_version)}</td><td>{escape(explanation)}</td></tr>"
        )
    monthly_rows = "".join(
        f'<tr><th scope="row">{escape(item.month)}</th><td>{escape(str(item.transaction_value)) if item.transaction_value is not None else "Unavailable"}</td>'
        f"<td>{item.records if item.records is not None else 'Unavailable'}</td></tr>"
        for item in snapshot.monthly
    )
    chart_controls = (
        ""
        if report
        else (
            '<fieldset class="chart-controls"><legend>Chart controls</legend>'
            '<label for="chart-mode">View<select id="chart-mode"><option value="line">Line</option>'
            '<option value="bar">Bars</option></select></label>'
            '<label for="chart-window">Calendar window<select id="chart-window"><option value="all">All months</option>'
            '<option value="12">Latest 12 months</option><option value="6">Latest 6 months</option></select></label>'
            '<label for="chart-month">Inspect month<select id="chart-month"></select></label></fieldset>'
            '<p id="chart-selection" role="status" aria-live="polite"></p>'
        )
    )
    trend = (
        f"<p>{escape(snapshot.trend_unavailable_reason)}</p>"
        if snapshot.trend_unavailable_reason
        else f"<p>Observed transaction value ({escape(snapshot.monetary_currency or 'currency unavailable')}). "
        f"Calendar boundaries use UTC. Excluded records: {snapshot.trend_excluded_records}.</p>"
        + chart_controls
        + '<div id="monthly-chart" class="chart"></div>'
        + "<noscript><p>The exact monthly observations remain available in the table below.</p></noscript>"
        + '<div class="table-scroll"><table><caption>Exact monthly observations; unavailable months are gaps, not zero.</caption>'
        + '<thead><tr><th scope="col">Month</th><th scope="col">Transaction value</th>'
        + '<th scope="col">Records</th></tr></thead><tbody>'
        + monthly_rows
        + "</tbody></table></div>"
    )
    warnings = "<p>No relevant validation warnings were recorded.</p>"
    if snapshot.warnings:
        warnings = (
            "<ol>"
            + "".join(
                f"<li><strong>Issue {item.issue_ordinal}: {escape(item.rule_id)}</strong> — {escape(item.message)} "
                f"{escape(item.recovery)} "
                f"({'Acknowledged at source evaluation' if item.acknowledged_at_evaluation else 'Not acknowledged at source evaluation'}).</li>"
                for item in snapshot.warnings
            )
            + "</ol>"
        )
    provenance = "".join(
        f"<dt>{escape(key.replace('_', ' ').title())}</dt><dd>{escape(str(value))}</dd>"
        for key, value in asdict(lineage).items()
    )
    disclosures = "".join(f"<li>{escape(item)}</li>" for item in snapshot.disclosures)
    css = (_ASSETS / "quality/review.css").read_text(encoding="utf-8") + (_ASSETS / "analysis/review.css").read_text(
        encoding="utf-8"
    )
    script = ""
    if not report and snapshot.monthly and not snapshot.trend_unavailable_reason:
        config = json.dumps(
            {"monthly": json.loads(snapshot_json(snapshot))["monthly"], "currency": snapshot.monetary_currency},
            allow_nan=False,
        ).replace("<", "\\u003c")
        script = (
            f'<script nonce="{nonce}">const analysisConfig={config};\n'
            + (_ASSETS / "analysis/review.js").read_text(encoding="utf-8")
            + "</script>"
        )
    # Standalone downloads retain exact tables and lineage without a dependency
    # on a running service, remote scripts, local credentials or client storage.
    if report:
        trend = trend.replace('<div id="monthly-chart" class="chart"></div>', "")
    content = (
        (_ASSETS / "analysis/review.html")
        .read_text(encoding="utf-8")
        .replace("__CSS__", css)
        .replace("__NAVIGATION__", navigation)
        .replace("__SOURCE__", escape(source))
        .replace("__CONTROLS__", controls)
        .replace("__METRICS__", "".join(metric_rows))
        .replace("__TREND__", trend)
        .replace("__WARNINGS__", warnings)
        .replace("__PROVENANCE__", provenance)
        .replace("__DISCLOSURES__", disclosures)
        .replace("__SEMANTICS__", escape(snapshot.monetary_semantics))
        .replace("__SNAPSHOT__", snapshot.snapshot_sha256)
        .replace("__SCRIPT__", script)
        .replace("__NONCE__", nonce)
    )
    return content


def saved_analysis_access_html(*, status: int, nonce: str) -> str:
    title = "Sign in to continue" if status == 401 else "Saved analysis unavailable"
    css = (_ASSETS / "quality/review.css").read_text(encoding="utf-8")
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>{title} · PulseIQ Africa</title><style nonce="{nonce}">{css}</style></head>'
        f"<body><main><h1>{title}</h1><p>Refresh access and open an eligible active dataset from your workspace.</p>"
        '<a href="/workspace">Your workspaces</a> · <a href="/auth/sign-in">Sign in</a></main></body></html>'
    )
