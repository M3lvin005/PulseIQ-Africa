# Current baseline and specification gaps

Reviewed: 2026-11-02 against repository HEAD `db27616`. This is a source/document review, not a new runtime or production acceptance result.

Subsequent working-tree delivery adds authorized validation issue/history reads and interactive portfolio month comparison (contribution selection, waterfall, heatmap and evidence drill-down). See the dated entries in `implementation_status.md` for current verification and limits. The locked Python environment is now restored; the environment limitation recorded at the end of this original review is historical.

Latest local verification supersedes the historical coverage limitation below: with disposable PostgreSQL 18.6 enabled, 556 tests pass and 3 Redis/S3 service tests skip; branch-aware coverage is 91.75%, above the configured 90% gate (2026-11-03). This includes protected quality-review HTML/metadata routes and durable one-time login/session/event persistence and the browser-bound callback with an RS256 verification adapter. Managed-provider acceptance, production sign-in/hosting and pilot navigation remain open. This is local verification, not a production release or all-provider acceptance.

## What the app is

PulseIQ Africa helps a portfolio analyst turn a CSV into understandable evidence: assess quality, inspect transaction/customer/outcome metrics, review transparent risk flags, explore demonstration models, ask deterministic questions, and export a report. Source, definitions, missing evidence, and human responsibility are part of the product.

The implemented product is a single-session Streamlit demonstration. The recommended future customer is a Nigerian SME lender's analyst/risk team; that wedge remains a proposal, not confirmed customer or jurisdiction acceptance. Production identity and ingestion components exist alongside the demo, but are not its request path.

## What we can consolidate as finished

“Demo complete” means implemented with historical local/browser evidence for synthetic-data exploration. “Foundation implemented” means a domain/adapter component exists with tests; it does not mean an end-to-end product capability is released. Production completion still requires the requirements catalog's global acceptance gate.

| Area | Consolidated status | Evidence and remaining boundary |
|---|---|---|
| Demo navigation, landing, themes, responsive workspace, inspectors | Demo complete | `app.py`, `src/pulseiq/ui.py`, `ui_models.py`, `tests/ui`; cycles 9–16. Manual assistive-technology acceptance remains open. |
| Bounded CSV intake, privacy restrictions, safe CSV export | Demo complete | `ingestion/csv.py`, `privacy.py`, `exports/csv.py`; cycles 2, 16–17. In-process upload remains separate from production quarantine. |
| Six quality dimensions and capability-specific blocking | Demo complete | `datasets/assessment.py`, `tests/datasets/test_assess_dataset.py`; cycles 1–3. |
| Governed metrics and portfolio filtering | Demo complete | `portfolio_metrics`, `app.py`, `tests/portfolio_metrics`; cycles 1, 12. No approved business glossary or persisted saved views. |
| Versioned rules and evidence coverage | Demo complete | `anomaly.py`, `tests/test_anomaly_provenance.py`; cycle 3. No case disposition or rules approval lifecycle. |
| Eligible-model comparison, independent holdout, manual-review scoring | Demo complete | `modeling`, `model.py`, `tests/modeling`; cycles 4, 13. No approved lending model or validated explanation. |
| Deterministic assistant and HTML/PDF reports | Demo complete | `assistant.py`, `report.py`, governance tests; cycles 12–13. No durable report history, delivery approval, or conversational storage. |
| Membership, permissions, invitations, sessions, PostgreSQL/RLS | Foundation implemented | `identity`, migration 0001, identity/integration tests; cycle 7. Production login and API integration remain open. |
| OIDC orchestration, secure cookies/CSRF, edge headers, rate limiting | Foundation implemented | `identity/oidc.py`, `identity/web.py`, `http_security.py`, `rate_limit.py`; cycles 17–18. Provider exchange/JWKS adapter and deployed composition remain open. |
| Quarantine upload, scan, lexical Parquet, jobs/outbox | Foundation implemented | `datasets`, `jobs`, migrations 0002–0005; cycle 8. Approved infrastructure and application integration remain open. |
| Mapping confirmation, validation evidence, expiring warning overrides | Foundation implemented | `mapping.py`, `validation.py`, `quality_overrides.py`, migrations 0006–0008. Effective-quality service exists; API/UI, template reuse, activation, and downstream typed artifacts remain open. |
| Reproducibility and security checks | Configured; historical evidence exists | `pyproject.toml`, `uv.lock`, `.github/workflows`, runbooks. Current CI result and service-backed coverage must be verified before release. |

Do not reopen these demo features as greenfield work. Extend their existing contracts and tests when a new requirement needs them.

## Missing or incomplete specifications

Most broad requirements already exist. The main gaps are accepted product decisions and executable contracts for the next integrated workflow.

| Gap | Existing anchor | What must be specified to close it |
|---|---|---|
| Launch scope | Product blueprint §1; ADR-001 | Primary buyer, first country, demonstration versus internal pilot versus SaaS, allowed real-data uses, excluded decisions, success metric, budget/owner. |
| Representative data and metric semantics | Requirements DATA-004, KPI-001/003 | Sample schemas; row grain/business keys; outcome observation window; currency, time, direction, duplicate and aggregation policies; glossary approver. |
| Login-to-workspace composition | Identity contract; cycle 18 | Provider selection, provisioning/linking, persistent OIDC transaction/event storage, exchange/JWKS verification, callback/session routes, revocation propagation target, request-scope ownership. |
| Quality review API/UI | Ingestion contract; QUAL-003 | Authorized response/error shapes, source and effective status, override eligibility/expiry/history, stale-state behavior, request idempotency, permission/error/loading states. |
| Reusable mapping templates | DATA-005; mapping contract | Tenant ownership, immutable template revisions, schema compatibility, explicit target confirmation, divergence/conflicts, audit and retirement. No silent reuse. |
| Activation and typed artifacts | Ingestion contract | Distinguish `ready` from `active`; activation permission and prerequisites; artifact schema/hash/lineage; atomic publication/retry; supersession and concurrency; downstream read eligibility. An `ACTIVE` enum alone is not an activation workflow. |
| Reviewer cases and human decisions | RISK-004/005; DEC-001–005 | Case identity, assignments, allowed transitions, evidence snapshots, reason requirements, separation of duties, appeals, concurrency, immutable history. Current risk inspection is not case management. |
| Rules/model approval | RISK-001/006; ML-004–008 | Owners, validation datasets, temporal leakage, calibration/fairness criteria, thresholds/costs, registry, expiry, monitoring, suspension and rollback. |
| Production operations and privacy | SEC/OBS/NFR requirements; runbooks | Approved providers/residency, retention/legal hold/deletion, quota values, SLOs/RPO/RTO, telemetry schemas, alert ownership, restore/security/accessibility acceptance evidence. |

## Recommended next delivery

Finish the governed data-review journey before adding more dashboards or model features. Start with effective-quality presentation, which already has an authorized backend read model and warning-override service.

1. Write the quality-review API/UI contract and requirement-linked Given/When/Then acceptance cases. Use the existing service outputs; keep the Streamlit demonstration synthetic-only.
2. Build the authenticated application composition required to expose it: current server session, exact workspace permission, CSRF for mutation, safe errors, and audit/idempotency. Provider selection remains a product/infrastructure decision.
3. Present immutable validation results alongside current effective warning counts, override history, expiry, and recovery guidance. Never turn an acknowledgement into a data correction or unblock a blocking issue.
4. Specify and deliver mapping-template reuse with target-version confirmation.
5. Specify and deliver activation and typed materialization, then connect portfolio/report consumers to the activated immutable snapshot.

First-slice acceptance: unauthorized/cross-workspace requests fail; original evidence stays unchanged; eligible warnings require permission/reason/expiry; blocking issues cannot be overridden; retries do not duplicate audit/override rows; expiry restores warnings at server time; stale/missing evidence has explicit UI states; keyboard and screen-reader checks cover the review form. Verify service-backed integration and the configured coverage gate before calling the integrated slice complete.

## Documentation corrections and verification

- The reverse specification is historical evidence for `04b1005`, not a description of today's code. Its claims about missing migrations/tests and unsafe legacy behavior must not be used as the current backlog.
- Delivery cycles are historical evidence, not current test results. Cycle 18 reports 392 passing tests, 23 environment skips and 84.97% local coverage; that is below the configured 90% release gate.
- The README's S3/scanning/queue wording describes undeployed capabilities; implemented adapters are inventoried above. “Not deployed” and “not implemented” must remain distinct.
- ADR-001 is accepted in its own record; the other ADR statuses must be read individually. The pack does not grant blanket architecture or stakeholder approval.
- This review could not rerun tests: no local `.venv` or `uv` command was available, and the available Python is 3.15 with no pytest; the project requires Python 3.12. No dependency or runtime changes were made. Restore the documented locked 3.12 environment, then run the README gates and required service-backed integration checks.

Use this document for the current consolidated view, the requirements catalog for target obligations, contracts for invariants, and implementation status for chronological evidence. Update this baseline when an integrated workflow actually closes a gap.
