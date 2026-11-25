"""PDF report generation for PulseIQ Africa."""

from __future__ import annotations

from collections.abc import Sequence
from html import escape as html_escape
from io import BytesIO
from typing import Any

import pandas as pd
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import BaseDocTemplate, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .anomaly import RULESET_VERSION, rule_coverage
from .investigation_reports import REPORT_DISCLOSURE, investigation_appendix_html, investigation_sections
from .investigations import Investigation
from .portfolio_metrics import MetricStatus, MetricValue, PortfolioMetrics


def build_report_html(
    metrics: PortfolioMetrics,
    insights: list[str],
    anomaly_df: pd.DataFrame | None = None,
    *,
    investigations: tuple[Investigation, ...] = (),
) -> str:
    """Build the accessible primary report representation."""

    rows: list[str] = []
    for metric in metrics.metrics:
        period = (
            f"{metric.period.start.isoformat()} to {metric.period.end.isoformat()}"
            if metric.period
            else "Not specified"
        )
        interpretation = ""
        if metric.status is MetricStatus.UNAVAILABLE:
            interpretation = f"{metric.unavailable_reason} Recovery: {metric.recovery}"
        logic = f"; logic {metric.logic_version}" if metric.logic_version else ""
        rows.append(
            "<tr>"
            f'<th scope="row">{html_escape(metric.label)}</th>'
            f"<td>{html_escape(_metric_display_value(metric))}</td>"
            f"<td>{html_escape(metric.unit)}</td>"
            f"<td>{html_escape(period)}</td>"
            f"<td>{html_escape(metric.quality_status.value)}</td>"
            f"<td>{html_escape(metric.definition_version + logic)}</td>"
            f"<td>{html_escape(interpretation)}</td>"
            "</tr>"
        )
    insight_items = "".join(f"<li>{html_escape(insight)}</li>" for insight in insights)
    coverage_section = ""
    if anomaly_df is not None and not anomaly_df.empty:
        coverage = rule_coverage(anomaly_df)
        coverage_rows = "".join(
            "<tr>"
            f'<th scope="row">{html_escape(str(row["rule_label"]))}</th>'
            f"<td>{int(row['evaluated_records']):,}</td>"
            f"<td>{int(row['not_evaluated_records']):,}</td>"
            f"<td>{int(row['triggered_records']):,}</td>"
            f"<td>{float(row['coverage_percent']):.1f}%</td>"
            "</tr>"
            for _, row in coverage.iterrows()
        )
        coverage_section = (
            '<section aria-labelledby="rule-coverage"><h2 id="rule-coverage">Rule evidence coverage</h2>'
            f"<p>Ruleset {html_escape(RULESET_VERSION)}. A not-evaluated result is not a clear result.</p>"
            "<table><caption>Evaluation coverage by rule</caption><thead><tr>"
            '<th scope="col">Rule</th><th scope="col">Evaluated</th><th scope="col">Not evaluated</th>'
            '<th scope="col">Triggered</th><th scope="col">Coverage</th></tr></thead>'
            f"<tbody>{coverage_rows}</tbody></table></section>"
        )
    generated_at = metrics.generated_at.isoformat()
    return (
        "<!doctype html>"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>PulseIQ governed portfolio report</title></head><body><main>"
        "<h1>PulseIQ governed portfolio report</h1>"
        "<p><strong>Demonstration only.</strong> This report supports review and must not be used as the sole basis "
        "for a credit or other significant decision.</p>"
        f"<p>Generated: {html_escape(generated_at)}. Dataset: {html_escape(metrics.dataset_reference)}.</p>"
        '<section aria-labelledby="metric-summary"><h2 id="metric-summary">Metric summary</h2>'
        "<table><caption>Governed metric summary</caption><thead><tr>"
        '<th scope="col">Metric</th><th scope="col">Value</th><th scope="col">Unit</th>'
        '<th scope="col">Period</th><th scope="col">Quality</th><th scope="col">Definition</th>'
        '<th scope="col">Interpretation and recovery</th></tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table></section>{coverage_section}"
        '<section aria-labelledby="insights"><h2 id="insights">Review notes</h2>'
        f"<ul>{insight_items}</ul></section>{investigation_appendix_html(investigations)}</main></body></html>"
    )


def _metric_display_value(metric: MetricValue) -> str:
    """Format a metric without converting unavailable status into numeric zero."""

    if metric.status is MetricStatus.UNAVAILABLE or metric.value is None:
        return "Not available"
    if metric.unit == "currency":
        return f"{metric.currency} {float(metric.value):,.0f}"
    if metric.unit == "percent":
        return f"{float(metric.value):.1f}%"
    if isinstance(metric.value, int):
        return f"{metric.value:,}"
    return str(metric.value)


def _p(text: object, style: ParagraphStyle) -> Paragraph:
    return Paragraph(html_escape(str(text)), style)


def build_report_pdf(
    df: pd.DataFrame,
    metrics: PortfolioMetrics,
    anomaly_df: pd.DataFrame,
    insights: list[str],
    model_name: str | None = None,
    model_metrics: dict[str, float] | None = None,
    model_run_id: str | None = None,
    model_split_strategy: str | None = None,
    model_probability_status: str | None = None,
    *,
    investigations: tuple[Investigation, ...] = (),
) -> bytes:
    """Build a downloadable PDF report from the current dashboard state."""

    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        rightMargin=0.62 * inch,
        leftMargin=0.62 * inch,
        topMargin=0.58 * inch,
        bottomMargin=0.58 * inch,
        title="PulseIQ Business Intelligence Report",
    )

    styles = getSampleStyleSheet()
    title = ParagraphStyle(
        "PulseTitle",
        parent=styles["Title"],
        fontName="Helvetica-Bold",
        fontSize=20,
        leading=24,
        textColor=colors.HexColor("#102033"),
        spaceAfter=10,
    )
    h2 = ParagraphStyle(
        "PulseHeading",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=12,
        leading=15,
        textColor=colors.HexColor("#0D5C63"),
        spaceBefore=12,
        spaceAfter=6,
    )
    body = ParagraphStyle(
        "PulseBody", parent=styles["BodyText"], fontSize=9.5, leading=13, textColor=colors.HexColor("#182B3A")
    )
    small = ParagraphStyle("PulseSmall", parent=body, fontSize=8.5, leading=11)

    story: list[object] = []
    story.append(_p("PulseIQ Business Intelligence Report", title))
    story.append(_p("Governed decision-support summary for SME, fintech, and portfolio review workflows.", body))
    story.append(_p("Demonstration only. Do not use as the sole basis for a significant credit decision.", body))
    story.append(_p(f"Dataset: {metrics.dataset_reference}; generated: {metrics.generated_at.isoformat()}.", small))
    story.append(Spacer(1, 0.12 * inch))

    summary_rows: list[list[object]] = [["Metric", "Value", "Definition"]]
    for metric in metrics.metrics:
        summary_rows.append([metric.label, _metric_display_value(metric), metric.definition_version])
    story.append(_p("Dataset Summary", h2))
    story.append(_table(summary_rows, widths=[2.2 * inch, 1.5 * inch, 2.5 * inch]))

    story.append(_p("Key Insights", h2))
    for insight in insights:
        story.append(_p(f"- {insight}", body))

    story.append(_p("Prediction Model", h2))
    if model_metrics:
        model_rows = [["Model", model_name or "Selected classifier"]]
        for key in ["accuracy", "precision", "recall", "f1_score", "roc_auc", "pr_auc", "brier_score", "log_loss"]:
            if key in model_metrics:
                model_rows.append([key.replace("_", " ").title(), f"{model_metrics[key]:.3f}"])
        story.append(_table(model_rows, widths=[2.4 * inch, 3.8 * inch]))
        story.append(
            _p(
                "Demonstration model only. The candidate was selected on validation data and metrics are from a "
                "separate holdout. Output is uncalibrated and requires human review.",
                body,
            )
        )
        if model_run_id:
            story.append(_p(f"Run: {model_run_id}.", small))
        if model_split_strategy:
            story.append(_p(f"Split strategy: {model_split_strategy}.", small))
        if model_probability_status:
            story.append(_p(f"Output status: {model_probability_status}.", small))
    else:
        story.append(_p("The prediction model was not trained in this report session.", body))

    story.append(_p("Suspicious Activity", h2))
    flagged = anomaly_df[anomaly_df.get("is_suspicious", False)].copy() if not anomaly_df.empty else pd.DataFrame()
    if flagged.empty:
        story.append(_p("No suspicious records were flagged by the current rules.", body))
    else:
        grouped = (
            flagged.groupby(["suspicious_category", "risk_level"], dropna=False)
            .size()
            .reset_index(name="records")
            .sort_values("records", ascending=False)
            .head(8)
        )
        rows = [["Issue", "Risk", "Records"]]
        for _, row in grouped.iterrows():
            rows.append([row["suspicious_category"], row["risk_level"], f"{int(row['records']):,}"])
        story.append(_table(rows, widths=[3.3 * inch, 1.2 * inch, 1.3 * inch]))

    if not anomaly_df.empty:
        coverage = rule_coverage(anomaly_df)
        story.append(_p("Rule Evidence Coverage", h2))
        story.append(_p(f"Ruleset {RULESET_VERSION}. A not-evaluated result is not a clear result.", body))
        coverage_rows: list[list[object]] = [["Rule", "Evaluated", "Not evaluated", "Triggered", "Coverage"]]
        for _, row in coverage.iterrows():
            coverage_rows.append(
                [
                    row["rule_label"],
                    f"{int(row['evaluated_records']):,}",
                    f"{int(row['not_evaluated_records']):,}",
                    f"{int(row['triggered_records']):,}",
                    f"{float(row['coverage_percent']):.1f}%",
                ]
            )
        story.append(_table(coverage_rows, widths=[2.4 * inch, 0.8 * inch, 1.0 * inch, 0.8 * inch, 0.8 * inch]))

    if investigations:
        story.append(_p("Investigations and outcomes", h2))
        story.append(_p(REPORT_DISCLOSURE, body))
        for section_title, fields in investigation_sections(investigations):
            story.append(_p(section_title, h2))
            for label, value in fields:
                story.append(_p(f"{label}: {value}", small))

    story.append(_p("Recommendations", h2))
    recommendations = [
        "Resolve blocking metric and dataset issues before relying on dependent analysis.",
        "Review versioned rule evidence and preserve reviewer dispositions.",
        "Confirm metric definitions, currency, period, and source version before sharing.",
        "Use the model as decision support, not as the only approval rule.",
    ]
    for item in recommendations:
        story.append(_p(f"- {item}", body))

    story.append(Spacer(1, 0.14 * inch))
    story.append(_p("Generated by PulseIQ Africa. Demonstration only.", small))
    document.build(story, onFirstPage=_page_footer, onLaterPages=_page_footer)
    return buffer.getvalue()


def _table(rows: Sequence[Sequence[object]], widths: list[float]) -> Table:
    wrapped = [[_cell(value, header=index == 0) for value in row] for index, row in enumerate(rows)]
    table = Table(wrapped, colWidths=widths, hAlign="LEFT", repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E8EDF4")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#0B1739")),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
                ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                ("LEADING", (0, 0), (-1, -1), 10.5),
                ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#D8E3E7")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F4F8F9")]),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 7),
                ("RIGHTPADDING", (0, 0), (-1, -1), 7),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    return table


def _page_footer(canvas: Canvas, document: BaseDocTemplate) -> None:
    canvas.saveState()
    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(colors.HexColor("#526174"))
    canvas.drawString(document.leftMargin, 0.3 * inch, "PulseIQ Africa | Demonstration")
    canvas.drawRightString(letter[0] - document.rightMargin, 0.3 * inch, f"Page {document.page}")
    canvas.restoreState()


def _cell(value: object, *, header: bool = False) -> Paragraph:
    styles = getSampleStyleSheet()
    style = ParagraphStyle(
        "TableCell",
        parent=styles["BodyText"],
        fontSize=8.5,
        leading=10.5,
        fontName="Helvetica-Bold" if header else "Helvetica",
        textColor=colors.HexColor("#0B1739"),
    )
    return Paragraph(html_escape(str(value)), style)


def _saved_page_footer(canvas: Canvas, document: BaseDocTemplate) -> None:
    canvas.saveState()
    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(colors.HexColor("#526174"))
    canvas.drawString(document.leftMargin, 0.3 * inch, "PulseIQ Africa | Governed Saved Report")
    canvas.drawRightString(letter[0] - document.rightMargin, 0.3 * inch, f"Page {document.page}")
    canvas.restoreState()


def build_saved_analysis_pdf(
    snapshot: dict[str, Any],
    *,
    snapshot_sha256: str,
    report_id: str | None = None,
    created_at: str | None = None,
) -> bytes:
    """Build a deterministic, aggregate-only PDF from a saved portfolio snapshot."""

    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        rightMargin=0.62 * inch,
        leftMargin=0.62 * inch,
        topMargin=0.58 * inch,
        bottomMargin=0.58 * inch,
        title="PulseIQ Saved Portfolio Report",
    )
    styles = getSampleStyleSheet()
    title = ParagraphStyle(
        "SavedPulseTitle",
        parent=styles["Title"],
        fontName="Helvetica-Bold",
        fontSize=19,
        leading=23,
        textColor=colors.HexColor("#102033"),
        spaceAfter=8,
    )
    h2 = ParagraphStyle(
        "SavedPulseHeading",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=12,
        leading=15,
        textColor=colors.HexColor("#0D5C63"),
        spaceBefore=12,
        spaceAfter=6,
    )
    body = ParagraphStyle(
        "SavedPulseBody", parent=styles["BodyText"], fontSize=9.5, leading=13, textColor=colors.HexColor("#182B3A")
    )
    small = ParagraphStyle("SavedPulseSmall", parent=body, fontSize=8.5, leading=11)

    lineage = snapshot.get("lineage", {})
    story: list[object] = [
        _p("PulseIQ Saved Portfolio Report", title),
        _p(
            f"Capability: {snapshot.get('selected_capability', '')} · "
            f"Dataset version: {lineage.get('dataset_version_id', '')} · "
            f"Activation revision: {lineage.get('activation_revision', '')}",
            small,
        ),
        _p(f"Generated: {snapshot.get('generated_at', '')} · Snapshot SHA-256: {snapshot_sha256}", small),
    ]
    if report_id:
        saved_line = f"Retained report ID: {report_id}"
        if created_at:
            saved_line += f" · Retained at: {created_at}"
        story.append(_p(saved_line, small))
    story.append(Spacer(1, 0.1 * inch))

    metric_rows: list[list[object]] = [["Metric", "Value", "Unit", "Quality", "Definition", "Interpretation"]]
    for metric in snapshot.get("metrics", ()):
        status = metric.get("status")
        raw_value = metric.get("value")
        shown = "Unavailable" if status == "unavailable" or raw_value is None else str(raw_value)
        unit = metric.get("currency") or metric.get("unit") or ""
        explanation = metric.get("unavailable_reason") or ""
        if metric.get("recovery"):
            explanation = f"{explanation} {metric['recovery']}".strip()
        metric_rows.append(
            [
                metric.get("label", ""),
                shown,
                unit,
                metric.get("quality_status", ""),
                metric.get("definition_version", ""),
                explanation,
            ]
        )
    story.append(_p("Metric Evidence", h2))
    story.append(
        _table(metric_rows, widths=[1.35 * inch, 0.85 * inch, 0.65 * inch, 0.75 * inch, 1.05 * inch, 2.55 * inch])
    )

    story.append(_p("Monthly Transaction Observations", h2))
    trend_reason = snapshot.get("trend_unavailable_reason")
    if trend_reason:
        story.append(_p(str(trend_reason), body))
    else:
        currency = snapshot.get("monetary_currency") or "currency unavailable"
        story.append(_p(str(snapshot.get("monetary_semantics", "")), small))
        excluded_count = snapshot.get("trend_excluded_records", 0)
        story.append(_p(f"Observed transaction value ({currency}). Excluded records: {excluded_count}.", small))
        monthly_rows: list[list[object]] = [["Month", "Transaction value", "Records"]]
        for item in snapshot.get("monthly", ()):
            tx_val = item.get("transaction_value")
            records = item.get("records")
            monthly_rows.append(
                [
                    item.get("month", ""),
                    "Unavailable" if tx_val is None else str(tx_val),
                    "Unavailable" if records is None else str(records),
                ]
            )
        story.append(_table(monthly_rows, widths=[2.2 * inch, 2.6 * inch, 2.4 * inch]))

    story.append(_p("Original Warnings", h2))
    warnings = snapshot.get("warnings", ())
    if not warnings:
        story.append(_p("No relevant validation warnings were recorded.", body))
    else:
        for item in warnings:
            ack = "Acknowledged" if item.get("acknowledged_at_evaluation") else "Not acknowledged"
            story.append(
                _p(
                    f"Issue {item.get('issue_ordinal')}: {item.get('rule_id')} — {item.get('message')} "
                    f"{item.get('recovery')} ({ack} at source evaluation).",
                    small,
                )
            )

    story.append(_p("Source and Lineage", h2))
    lineage_rows: list[list[object]] = [["Field", "Value"]]
    for key, value in lineage.items():
        lineage_rows.append([str(key).replace("_", " ").title(), str(value)])
    story.append(_table(lineage_rows, widths=[2.2 * inch, 5.0 * inch]))

    story.append(_p("Disclosures", h2))
    for item in snapshot.get("disclosures", ()):
        story.append(_p(f"- {item}", small))

    document.build(story, onFirstPage=_saved_page_footer, onLaterPages=_saved_page_footer)
    return buffer.getvalue()
