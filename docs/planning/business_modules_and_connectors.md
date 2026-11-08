# Business modules and diverse data connections

User direction recorded 2026-11-02: cover different aspects of businesses and support diverse data sources. This expands the product roadmap; it does not declare any connector or domain implemented or approve external account access.

## Product direction

PulseIQ is a business evidence and operations workspace. Shared capabilities handle connection, validation, traceable metrics, investigation, team action, outcomes and reporting. Business modules supply their own concepts, measures, rules and workflows. Lending remains supported without forcing lending terminology or features onto every business dataset.

An organization enables the modules it needs. Display readiness per module and capability: a sales dataset need not contain loan features, and a stock ledger must not be treated as a customer-outcome table. Shared entities need explicit identifiers, grain, relationships, effective times and confirmed meaning before cross-domain joins.

## Module roadmap and completion boundaries

| Module | Intended workflows | Done when |
|---|---|---|
| Finance and cash flow | Collections/payments, receivables/payables, cash movement, budget/actual comparisons | Accepted ledger/invoice/payment semantics reconcile to source totals; currencies and cash versus accrual measures remain explicit; an analyst can investigate a variance and track action. |
| Sales and customers | Orders, returns, sales trends, repeat purchase, customer cohorts | Order/item/customer grain and returns reconcile; sales definitions and identity joins are accepted; trends and cohorts trace to records and support follow-up cases. |
| Inventory and purchasing | Stock movement, stockouts, slow stock, purchase orders, supplier fulfillment | Units, locations and movement directions reconcile; opening/movement/closing quantities agree under the accepted policy; alerts link to actionable evidence. |
| Operations and projects | Delivery/service performance, workload, project milestones, operational exceptions | Status/event definitions, ownership and timing are confirmed; a team can detect a missed target, assign recovery and measure resolution. |
| Lending and portfolio risk | Exposure, repayment/outcomes, transparent flags, review cases | Loan/repayment/outcome definitions and observation windows are accepted; reviewers trace and disposition findings; significant decisions retain human governance. Existing demo model scores remain unapproved. |
| Management reporting | Cross-function scorecards, period comparisons, scheduled reports | Accepted metrics reconcile to their owning modules; joins do not double-count; reports preserve scope, definitions, source versions, limitations and recipient permissions. |
| People and capacity | Aggregated staffing/capacity and workforce planning where approved | A separately approved privacy/access policy limits sensitive employee data; aggregation and minimum group sizes protect individuals; measures are validated for planning. No employee ranking or consequential automated decision is implied. |

Each row is a planned capability, not a promise that every industry-specific workflow fits it. A new domain requires representative evidence, an owner and acceptance cases. The core operational loop must work across finance, sales, inventory and lending examples before claiming broad business coverage; operations, reporting and people workflows require their own acceptance as delivered.

## Interactive visual analysis is a core deliverable

User emphasis recorded 2026-11-02: rich visual representation, interactive charts and advanced charts are vital to the product. Every module must deliver its visual workflow alongside its tables and cases, rather than deferring charts to a cosmetic pass.

| Business question | Visual workflow | Required interaction |
|---|---|---|
| What changed over time? | Time-series comparison with prior-period overlay and explicit gaps | Date-range selection, consistent bucket/grain, series selection, drill to contributing records. |
| Where did the change come from? | Cash/variance waterfall and category contribution bars | Select a contribution to inspect the reconciled subset, definitions and filters. |
| Which customers or products drive results? | Ranked bars, concentration/Pareto curve and distribution plots | Top-N control with visible remainder, segment selection and evidence drill-down. |
| How do cohorts behave? | Retention/outcome heatmaps and vintage curves | Cohort/window selection, exact cell denominators, immature/unavailable states and accessible tables. |
| Where are operational issues? | Aging distributions, status/time heatmaps and target trends | Owner/location/status filters and direct case creation from supporting evidence. |
| What is happening to inventory? | Stock movement trends, aging and reorder exposure views | Product/location/unit selection, movement reconciliation and action drill-down. |
| What if assumptions change? | Scenario comparison with uncertainty bands where justified | Bounded explicit assumptions, baseline/reset, visible recalculation state and retained scenario provenance. |
| How do locations compare? | Region comparisons and maps only where valid location data supports them | Geographic aggregation, accessible ranked-table alternative, minimum-group/privacy controls. |

Chart completion requires confirmed metric definitions, units/currencies, period, denominator, source/run versions, active filters and quality limitations. Cross-filtering must update charts, measures, tables and exports consistently; clearing filters restores the defined baseline. Missing data is never drawn as zero. Selection must open the exact scoped supporting records, with a clear return path. Exact-value tables and keyboard-operable filter/drill controls provide equivalent access to chart-only gestures. Check light/dark contrast, responsive layouts, 200% zoom, loading/empty/error states, dense-data performance and bounded export behavior.

Use advanced charts when they answer a defined business question; avoid 3D, decorative density, implied causality, misleading axes, or unsupported forecast certainty. Large datasets need server-side aggregation or explicit sampling with counts/limits. Visual polish and performance are part of acceptance, not proof that the underlying metric is valid.

## Connection roadmap

| Family | Candidate sources/formats | Delivery requirement |
|---|---|---|
| Files | CSV/TSV, Excel XLSX, JSON/JSONL, Parquet | Bounded content validation, explicit table/sheet selection, safe types, lineage, schema changes and privacy controls. Never execute workbook formulas/macros or deserialize arbitrary executable objects. |
| Collaborative spreadsheets | Google Sheets; Microsoft Excel/OneDrive/SharePoint workbooks | Approved read-only scopes, explicit file/range/table selection, snapshot identity, credential lifecycle and refresh reconciliation. |
| Databases | PostgreSQL, MySQL, SQL Server; later additional engines | Least-privilege read-only credentials, approved network access, bounded extraction, declared checkpoint/watermark, consistency and schema-change behavior. |
| Accounting and ERP | Pilot-selected accounting, invoicing, procurement and ERP systems | Source-specific semantics for invoices, payments, credit notes, stock and journal entries; source-total reconciliation. |
| CRM and commerce | Pilot-selected CRM, point-of-sale and ecommerce systems | Stable customer/order/item IDs, returns/deletions, pagination, incremental updates and relationship mapping. |
| Payments and banking | Approved payment processor, bank/open-banking or mobile-money interfaces | Explicit consent/scopes, balances versus flows, settlement/fees/refunds, statement reconciliation and jurisdiction/provider acceptance. |
| Lending systems | Pilot-selected loan servicing/origination systems | Loan identity, disbursement, repayment allocation, delinquency/as-of time and matured outcome contracts. |
| General integration | Versioned ingestion API, signed webhooks, scheduled secure file transfer | Service identities, scoped authorization, bounded typed payloads, signature/replay protections where applicable, idempotency and dead-letter recovery. |
| Documents | Statements, invoices, receipts and PDF extraction | Treat extraction as unconfirmed evidence; require confidence/field review and reconciliation before activation. Uploaded documents are never instructions to the assistant. |

Start with Excel alongside CSV, then collaborative spreadsheets and one real operational system. Deliver representative coverage across families incrementally. Individual vendors are selected through actual source access and demand, official API verification, supported regions, licensing and operational feasibility. This roadmap intentionally does not claim support for every vendor or unlimited data volume.

## Every connector's definition of done

1. Document supported entities, scopes, extraction limits, ownership, region and retention; test with representative fixtures and an approved test account when required.
2. Route records through the same quarantine/validation/mapping/versioning controls; record source identity, extraction window, schema version and checkpoint without exposing secrets.
3. Prove full and incremental sync, pagination, duplicate delivery, corrections, deletes, partial failure, expired/revoked credentials, throttling and schema drift. Preserve the last valid version after failure.
4. Reconcile counts and business totals; distinguish missing records, excluded records and delayed records. Never label a partial sync as current and complete.
5. Expose last success, coverage/freshness, next refresh, safe failure/recovery, permission and disconnect controls. Revocation prevents future source access; retention policy determines existing-data disposition.
6. Pass tenant isolation, security/privacy review, operational recovery, accessibility and source-specific acceptance. A connector card or mocked response does not count as support.

## Architecture implications and next implementation

Keep reusable ingestion/quality/identity services. Add source-connection and sync-run contracts, connector capability declarations and module-specific semantic catalogs. Extend canonical concepts in versioned modules rather than expanding one lending-only required feature list. Module routing must use confirmed mappings and explicit enablement, not filename guesses or automatic business classification.

After the quality-review slice, specify typed activation and a bounded Excel adapter that preserves sheet/header/value lineage. In parallel, define synthetic finance, sales and inventory fixtures and acceptance cases to expose assumptions in existing portfolio-only contracts. Broader domain and connector delivery is unfinished until those flows are implemented and independently verified.
