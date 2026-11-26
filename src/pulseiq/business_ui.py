"""Session-only business workbench with explicit mappings and exact chart tables."""

from __future__ import annotations

import hashlib

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from .business import (
    DEFINITION_VERSION,
    DEFINITIONS,
    FIELD_LABELS,
    BusinessModule,
    BusinessSnapshot,
    business_export,
    business_report_html,
    business_snapshot,
    compare_business_months,
    prepare_business,
    sample_business_data,
)
from .ingestion import UploadRejected, ingest_csv, ingest_xlsx, workbook_sheet_names
from .ui import render_chart_data_table, render_semantic_table


def _metric_label(field: str) -> str:
    return field.replace("_", " ").title().replace(" Pct", " (%)")


def _show_metrics(snapshot: BusinessSnapshot) -> None:
    module = snapshot.evidence.module
    fields = {
        BusinessModule.SALES: ("revenue", "gross_profit", "gross_margin_pct"),
        BusinessModule.INVENTORY: ("on_hand", "below_reorder_items", "stock_value"),
        BusinessModule.OPERATIONS: ("planned", "completed", "attainment_pct"),
        BusinessModule.FINANCE: ("inflow", "outflow", "net_flow"),
    }[module]
    monetary = {"revenue", "gross_profit", "stock_value", "inflow", "outflow", "net_flow"}
    for column, field in zip(st.columns(3), fields, strict=True):
        value = snapshot.metrics[field]
        if value is None:
            shown = "Unavailable"
        elif field in monetary:
            shown = f"{snapshot.evidence.currency or 'Currency unconfirmed'} {value:,.2f}"
        elif field.endswith("_pct"):
            shown = f"{value:,.1f}%"
        else:
            shown = f"{value:,.0f}"
        column.metric(_metric_label(field), shown)


def _charts(snapshot: BusinessSnapshot, *, token: str) -> None:
    definition = DEFINITIONS[snapshot.evidence.module]
    module = snapshot.evidence.module
    monthly, grouped = snapshot.monthly, snapshot.categories
    primary = definition.primary
    unit = (
        (snapshot.evidence.currency or "Currency unconfirmed")
        if module in {BusinessModule.SALES, BusinessModule.FINANCE}
        else snapshot.evidence.quantity_unit
    )
    overview, structure, comparison = st.tabs(["Trends & patterns", "Drivers & drill-down", "Period comparison"])
    with overview:
        fields = {
            BusinessModule.SALES: [field for field in ("revenue", "cost", "gross_profit") if field in monthly],
            BusinessModule.INVENTORY: ["on_hand", "reorder_point", "reorder_gap"],
            BusinessModule.OPERATIONS: ["planned", "completed"],
            BusinessModule.FINANCE: ["inflow", "outflow", "net_flow"],
        }[module]
        figure = px.line(
            monthly, x="month", y=fields, markers=True, title=f"{definition.title}: observed monthly measures"
        )
        figure.update_traces(connectgaps=False)
        figure.update_layout(xaxis_title="Calendar month", yaxis_title=unit, legend_title_text="Measure")
        st.plotly_chart(figure, width="stretch", key=f"business_trend_{token}")
        st.caption(
            "Blank months are unavailable, not zero. Inventory uses the last complete selected snapshot of each "
            "month. Monetary charts use the confirmed currency; quantity charts use the confirmed unit."
        )
        render_chart_data_table(f"{definition.title} monthly measures", monthly)
        if module is BusinessModule.OPERATIONS:
            grid = snapshot.records.groupby(["category", "month"], observed=True)[["planned", "completed"]].sum()
            grid["attainment_pct"] = 100 * grid["completed"] / grid["planned"].replace(0, float("nan"))
            matrix = grid["attainment_pct"].unstack("month")
            matrix = matrix.reindex(columns=monthly["month"].tolist()).head(50)
            heatmap = go.Figure(
                go.Heatmap(
                    x=matrix.columns.tolist(),
                    y=matrix.index.tolist(),
                    z=matrix.to_numpy(dtype=float),
                    colorscale="Blues",
                    colorbar={"title": "Attainment %"},
                    hoverongaps=False,
                    hovertemplate="%{y} · %{x}<br>Attainment: %{z:.1f}%<extra></extra>",
                )
            )
            heatmap.update_layout(title="Weighted delivery attainment by category and month", height=420)
            st.plotly_chart(heatmap, width="stretch", key=f"business_heatmap_{token}")
            st.caption(
                "First 50 categories shown. Blank cells include zero-planned observations; "
                "the exact table includes all."
            )
            render_chart_data_table("Operations weighted attainment", grid.reset_index())
    with structure:
        st.caption("Select a bar for its exact evidence, or use the equivalent category selector below.")
        category_key = f"business_drill_{token}"
        chart_key = f"business_driver_{token}"
        chart_measure = "reorder_gap" if module is BusinessModule.INVENTORY else primary
        visible = grouped.sort_values(chart_measure, ascending=False).head(50)
        category_options = grouped["category"].tolist()
        if st.session_state.get(category_key) not in category_options:
            st.session_state[category_key] = None

        def select_category() -> None:
            event = st.session_state.get(chart_key, {})
            points = event.get("selection", {}).get("points", [])
            if points:
                custom = points[-1].get("customdata", [])
                if custom and custom[0] in category_options:
                    st.session_state[category_key] = custom[0]

        figure = px.bar(
            visible,
            x=chart_measure,
            y="category",
            orientation="h",
            custom_data=["category"],
            title=f"Observed {_metric_label(chart_measure).lower()} by category",
        )
        figure.update_layout(
            yaxis={"categoryorder": "total ascending"},
            xaxis_title=f"{_metric_label(chart_measure)} ({unit})",
            height=min(900, max(350, len(visible) * 28)),
        )
        st.plotly_chart(figure, width="stretch", key=chart_key, on_select=select_category, selection_mode="points")
        st.caption("Chart shows at most 50 categories. All categories remain available in the exact table and export.")
        render_chart_data_table(f"{definition.title} category totals", grouped)
        selected = st.selectbox(
            "Inspect category",
            [None, *category_options],
            format_func=lambda item: item or "All categories",
            key=category_key,
        )
        detail = snapshot.records if selected is None else snapshot.records[snapshot.records["category"].eq(selected)]
        render_semantic_table("Mapped supporting observations (first 250)", detail.head(250))
        st.caption(
            f"{len(detail):,} matching observations. Source row refers to the normalized upload's "
            "header-first row number."
        )
        st.caption(
            "Inspect category narrows this table only. Use the Categories filter above to scope metrics and exports."
        )
        if module is BusinessModule.INVENTORY:
            items = detail.sort_values("reorder_gap", ascending=False).head(50)
            figure = px.scatter(
                items,
                x="on_hand",
                y="reorder_point",
                size="reorder_gap",
                color="category",
                hover_data=["item", "location"],
                title="Reorder exposure: stock versus threshold (up to 50 items)",
                size_max=35,
            )
            st.plotly_chart(figure, width="stretch", key=f"business_stock_{token}")
            st.caption("A zero gap has no bubble area. The exact supporting table includes every selected item.")
        elif module in {BusinessModule.SALES, BusinessModule.FINANCE}:
            if module is BusinessModule.SALES and snapshot.metrics.get("gross_profit") is None:
                st.info(
                    "Map corresponding cost to enable the gross-profit bridge. Revenue alone does not establish profit."
                )
            else:
                incoming, outgoing, total = (
                    ("revenue", "cost", "gross_profit")
                    if module is BusinessModule.SALES
                    else ("inflow", "outflow", "net_flow")
                )
                figure = go.Figure(
                    go.Waterfall(
                        x=[_metric_label(incoming), _metric_label(outgoing), _metric_label(total)],
                        measure=["absolute", "relative", "total"],
                        y=[snapshot.metrics[incoming], -float(snapshot.metrics[outgoing] or 0), 0],
                        increasing={"marker": {"color": "#3154F5"}},
                        decreasing={"marker": {"color": "#976000"}},
                        totals={"marker": {"color": "#087A5B"}},
                    )
                )
                figure.update_layout(
                    title=f"Observed {_metric_label(total).lower()} bridge", yaxis_title=unit, showlegend=False
                )
                st.plotly_chart(figure, width="stretch", key=f"business_bridge_{token}")
                render_chart_data_table(
                    "Bridge exact measures",
                    pd.DataFrame(
                        [
                            {
                                incoming: snapshot.metrics[incoming],
                                outgoing: snapshot.metrics[outgoing],
                                total: snapshot.metrics[total],
                            }
                        ]
                    ),
                )
    with comparison:
        observed = monthly.loc[monthly[primary].notna(), "month"].tolist()
        if len(observed) < 2:
            st.info("At least two observed months are needed for comparison. Missing months are never treated as zero.")
        else:
            left, right = st.columns(2)
            for suffix, fallback in (("baseline", observed[0]), ("current", observed[-1])):
                state_key = f"business_{suffix}_{token}"
                if st.session_state.get(state_key) not in observed:
                    st.session_state[state_key] = fallback
            baseline = left.selectbox("Baseline month", observed, index=0, key=f"business_baseline_{token}")
            current = right.selectbox(
                "Comparison month", observed, index=len(observed) - 1, key=f"business_current_{token}"
            )
            if baseline == current:
                st.info("Choose two different observed months.")
            else:
                changes = compare_business_months(snapshot, baseline=baseline, comparison=current)
                row = changes.iloc[0]
                bridge = go.Figure(
                    go.Waterfall(
                        x=[baseline, "Observed change", current],
                        measure=["absolute", "relative", "total"],
                        y=[row["baseline"], row["change"], 0],
                    )
                )
                bridge.update_layout(
                    title=f"{_metric_label(primary)}: baseline to comparison", yaxis_title=unit, showlegend=False
                )
                st.plotly_chart(bridge, width="stretch", key=f"business_comparison_{token}")
                render_chart_data_table("Business period comparison", changes)
                st.caption(
                    "An observed increase is not automatically a better outcome. "
                    "Source completeness and causality are not inferred."
                )


def render_business_modules(active_data: pd.DataFrame | None = None) -> None:
    st.title("Business modules")
    st.caption("Explore sales, stock, delivery, and cash using explicitly confirmed source definitions.")
    top_left, top_right = st.columns([1, 1.25])
    with top_left:
        module = BusinessModule(
            st.selectbox(
                "Business module", [item.value for item in BusinessModule], format_func=str.title, key="business_module"
            )
        )
    definition = DEFINITIONS[module]
    with top_right:
        source_mode = st.radio(
            "Analysis source",
            ["Module upload", "Current workspace dataset"],
            horizontal=True,
            key="business_source_mode",
        )
    st.caption(f"{definition.description} ({definition.grain})")
    dataframe = active_data
    if source_mode == "Module upload":
        up_col, req_col = st.columns([1.45, 0.85])
        with up_col:
            upload = st.file_uploader(
                "Upload de-identified business data", type=["csv", "xlsx"], key="business_upload", max_upload_size=10
            )
            if st.button(f"Load sample {definition.title.lower()} data", key=f"business_sample_btn_{module.value}"):
                st.session_state[f"business_sample_{module.value}"] = sample_business_data(module)
                if module in {BusinessModule.SALES, BusinessModule.INVENTORY, BusinessModule.FINANCE}:
                    st.session_state[f"business_currency_{module.value}"] = "NGN"
        with req_col:
            required_list = ", ".join(definition.required)
            st.markdown(
                f'<div class="pulse-card"><strong>Required columns</strong><span>{required_list}</span></div>',
                unsafe_allow_html=True,
            )
        sample_df = st.session_state.get(f"business_sample_{module.value}")
        if upload is None and sample_df is None:
            st.info(
                "Upload a CSV or values-only Excel file for this module, or load the sample data above. "
                "Portfolio-specific fields are not required."
            )
            return
        if upload is not None:
            payload = upload.getvalue()
            try:
                if upload.name.lower().endswith(".xlsx"):
                    sheets = workbook_sheet_names(payload, filename=upload.name)
                    sheet = st.selectbox("Business worksheet", sheets, key="business_sheet")
                    dataframe = ingest_xlsx(payload, filename=upload.name, worksheet=sheet).dataframe
                else:
                    dataframe = ingest_csv(payload, filename=upload.name, preserve_lexical_values=True).dataframe
                st.session_state[f"business_last_valid_{module.value}"] = dataframe
            except UploadRejected as error:
                st.error(error.user_message)
                st.info(error.recovery)
                previous = st.session_state.get(f"business_last_valid_{module.value}")
                if previous is None:
                    return
                st.warning("Preserving your previous valid dataset.")
                dataframe = previous
        else:
            dataframe = sample_df
    if dataframe is None or dataframe.empty:
        st.info("The current workspace has no data. Use Module upload or load a workspace dataset first.")
        return
    source_digest = hashlib.sha256(dataframe.to_csv(index=False).encode("utf-8")).hexdigest()
    token = hashlib.sha256(f"{module.value}:{source_digest}".encode()).hexdigest()[:12]
    st.caption(
        f"{len(dataframe):,} source observations. Confirm mappings; similar-looking amounts are not interchangeable."
    )
    mappings: dict[str, str] = {}
    with st.expander("Source mappings and units", expanded=True):
        columns = [str(column) for column in dataframe.columns]
        for field in (*definition.required, *definition.optional):
            suggested = columns.index(field) + 1 if field in columns else 0
            value = st.selectbox(
                FIELD_LABELS[field] + (" · required" if field in definition.required else " · optional"),
                [None, *columns],
                index=suggested,
                format_func=lambda item: item or "Not mapped",
                key=f"business_map_{token}_{field}",
            )
            if value is not None:
                mappings[field] = value
        currency_value = (
            st.text_input(
                "Currency code (one currency only; leave blank if unconfirmed)",
                max_chars=3,
                key=f"business_currency_{module.value}",
            )
            .strip()
            .upper()
        )
        quantity_unit = st.text_input(
            "Quantity unit (one consistent unit)", value="units", max_chars=40, key=f"business_unit_{module.value}"
        )
        confirmed = st.checkbox(
            "I confirm the row grain, field meanings and units above", key=f"business_confirm_{token}"
        )
    if not confirmed:
        st.info("Confirm the source definition to calculate results. Missing optional fields stay unavailable.")
        return
    try:
        evidence = prepare_business(
            dataframe, module=module, mappings=mappings, currency=currency_value or None, quantity_unit=quantity_unit
        )
        filter_left, filter_right = st.columns(2)
        available_months = sorted(evidence.records["month"].unique())
        available_categories = sorted(evidence.records["category"].unique())
        selected_months = filter_left.multiselect(
            "Observed months",
            available_months,
            default=available_months,
            key=f"business_months_{evidence.source_reference}",
        )
        selected_categories = filter_right.multiselect(
            "Categories",
            available_categories,
            default=available_categories,
            key=f"business_categories_{evidence.source_reference}",
        )
        snapshot = business_snapshot(evidence, months=tuple(selected_months), categories=tuple(selected_categories))
    except ValueError as error:
        st.error(str(error))
        return
    monetary_view = module in {BusinessModule.SALES, BusinessModule.FINANCE} or (
        module is BusinessModule.INVENTORY and "unit_cost" in evidence.records
    )
    if evidence.currency is None and monetary_view:
        st.warning(
            "Currency is unconfirmed. Do not combine currencies or interpret monetary values as a named currency."
        )
    if module is BusinessModule.INVENTORY:
        st.caption(
            f"Current totals use snapshot {snapshot.records['date'].max():%Y-%m-%d}; "
            "repeated snapshots are not added together."
        )
    _show_metrics(snapshot)
    _charts(snapshot, token=evidence.source_reference[:16])
    st.subheader("Download reproducible evidence")
    cols = st.columns(4)
    for column, kind in zip(cols[:3], ("evidence", "monthly", "categories"), strict=True):
        column.download_button(
            f"Download {kind} CSV",
            business_export(snapshot, kind=kind),
            file_name=f"pulseiq-{module.value}-{kind}.csv",
            mime="text/csv",
            key=f"business_export_{kind}",
            width="stretch",
        )
    cols[3].download_button(
        "Download HTML report",
        business_report_html(snapshot).encode("utf-8"),
        file_name=f"pulseiq-{module.value}-report.html",
        mime="text/html",
        key=f"business_export_html_{module.value}",
        width="stretch",
    )
    with st.expander("Definitions and source provenance"):
        st.write(f"Definition: {DEFINITION_VERSION}; source: {evidence.source_reference}")
        st.write(
            "Calendar dates have no timezone conversion. Blank periods are not imputed. "
            "No forecast or causal attribution is made."
        )
        st.write(
            "Exports include exact mapped observations, source rows, filter scope, units and the definition "
            "fingerprint. "
            "Spreadsheet formulas are escaped."
        )
        st.write("These business uploads stay in this temporary session and are not activated as saved portfolio data.")
