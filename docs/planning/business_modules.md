# Business workbench: observed definitions v1

The **Business modules** page works in the anonymous, in-memory app. Its own bounded
CSV or values-only Excel upload does not require portfolio fields. Users can also
choose the current workspace dataset. No data is transferred into a retained
workspace, written to disk, or automatically given portfolio activation approval.

## Confirmed source contracts

Every module requires an ISO calendar date (`YYYY-MM-DD`) and a business category.
Physical headers are explicitly mapped. Users confirm the row grain, measure
semantics, one currency and one consistent quantity unit. Dates are calendar dates,
without timezone conversion. Required and mapped optional fields must be usable in
every row: missing, infinite, negative or ambiguous values fail the calculation,
rather than silently dropping observations or inventing zero totals. Monetary
refund/net ledgers require preparation into these contracts first. A monetary
value without confirmed currency is visibly unconfirmed.

| Module | Row grain and fields | Definitions |
| --- | --- | --- |
| Sales | One additive sales line; revenue required, corresponding cost and whole units optional | Gross profit is revenue minus corresponding cost; margin divides that profit by revenue. Without cost, profit/margin stay unavailable. The source determines recognition, taxes and refunds. |
| Inventory | Complete snapshot per date; one item/location per date; on-hand and reorder point required; location and unit cost optional | Reorder gap is `max(reorder point - on-hand, 0)` per item/location. Stock value multiplies quantity by unit cost. Totals use only the latest selected complete snapshot, and monthly trends use each month's latest snapshot. Unit costs are never summed. Duplicate keys fail. Category filtering cannot resurrect an older snapshot. |
| Operations | One additive work observation; planned and completed whole units required; observed work hours optional | Attainment is `sum(completed) / sum(planned) * 100`, never an average of percentages. Zero planned gives unavailable attainment. The source must use the same population/unit for plan and completion. |
| Finance | One cash movement line; separate nonnegative inflow and outflow required | Net flow is inflow minus outflow. It does not imply an opening/closing bank balance, profit, or a statutory statement. |

The engine rejects restricted personal/contact/account data under the existing
prototype privacy policy. Limits remain 10 MiB uploads, 100,000 rows, 200 columns
and 500 categories. Category/item/location labels have bounded length. Controls
confirm semantics rather than guessing that a portfolio transaction amount is
sales revenue or available cash.

## Charts, filtering and evidence

- Shared month/category filters scope metrics, trends, comparisons and exports.
- Trends preserve calendar gaps. Period bridges compare two actually observed
  months; an absent month is never zero. A zero baseline has no percentage change.
- Category bars select exact supporting observations. A native category selector
  provides the same drill-down without pointer selection.
- Sales and finance have reconciling gross-profit/net-flow waterfalls. Inventory
  includes item-level reorder exposure. Operations includes weighted attainment
  heatmaps with unavailable zero-plan cells.
- Charts show at most 50 categories/items when necessary. The accompanying exact
  aggregate tables and CSV exports retain the complete scoped data. Supporting
  observations display the first 250 rows with a visible count; the evidence CSV
  includes all scoped mapped observations.
- CSV downloads contain source-row references, module, units, selected filters,
  definition version and an SHA-256 fingerprint of the mapped evidence and
  confirmed definition. Spreadsheet formula prefixes are escaped. Unmapped source
  columns do not appear in these exports.

The UI uses native labeled controls, system typography, existing clean chart
styling and semantic table alternatives. Chart interaction and exports are
exercised with Streamlit AppTest; this is not a real screen-reader or user pilot.

## Release boundaries

This is functional temporary analysis. Retained business versions, saved business
reports and recurring-source activation require a generic capability/schema
extension before they can safely reuse the portfolio activation contract.
Representative owners still need to accept each source's grain, completeness,
currency and business definitions. Live keyboard/screen-reader checks and
representative analyst acceptance remain release evidence to collect, not implied
by unit tests or demo charts.
