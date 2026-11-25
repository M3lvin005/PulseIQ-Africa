"""Protected aggregate endpoints preserve source selection and reject ambiguity."""

import pytest

from pulseiq.datasets.active_analysis import ActiveAnalysisError
from pulseiq.http_security import HttpSecurityPolicy
from pulseiq.identity import (
    BrowserSessionKey,
    BrowserSessionPolicy,
    InMemorySessionRepository,
    SessionRecord,
    SessionStatus,
)
from pulseiq.identity.web import BrowserSessionCodec
from pulseiq.rate_limit import InMemoryRateLimitStore, RateLimitPolicy, RateLimitScope, RateLimitService
from pulseiq.saved_analysis_api import SavedAnalysisRequestServices, create_saved_analysis_application
from test_quality_api import ORIGIN
from test_quality_api import Harness as HttpHarness
from test_saved_analysis import ACTIVATION, NOW, SCOPE, fixture


class Harness(HttpHarness):
    def __init__(self, rate_limit=100, reports_enabled=False):
        f = self.fixture = fixture()
        self.base = (
            f"/api/v1/organizations/{SCOPE.organization_id}/workspaces/{SCOPE.workspace_id}"
            f"/datasets/{SCOPE.dataset_id}/analysis"
        )
        self.codec = BrowserSessionCodec(
            BrowserSessionKey("test", b"a" * 32, b"b" * 32), policy=BrowserSessionPolicy(frozenset({ORIGIN}))
        )
        self.cookie = self.codec.issue(f.actor, now=NOW).set_cookie.split(";", 1)[0]
        self.sessions = InMemorySessionRepository(
            [
                SessionRecord(
                    f.actor.session_id,
                    f.actor.actor_id,
                    f.actor.authenticated_at,
                    f.actor.expires_at,
                    SessionStatus.ACTIVE,
                )
            ]
        )

        def services(actor, scope):
            if scope != SCOPE:
                raise ActiveAnalysisError("analysis_scope_conflict")
            return SavedAnalysisRequestServices(self.sessions, f.service)

        self.app = create_saved_analysis_application(
            services=services,
            sessions=self.codec,
            limits=RateLimitService(
                InMemoryRateLimitStore(),
                subject_pepper=b"c" * 32,
                clock=lambda: NOW,
                policies={scope: RateLimitPolicy(rate_limit, f.actor.expires_at - NOW) for scope in RateLimitScope},
            ),
            security=HttpSecurityPolicy(ORIGIN, frozenset({ORIGIN})),
            clock=lambda: NOW,
            reports_enabled=reports_enabled,
        )


def test_snapshot_and_review_are_uncached_aggregate_only_and_nonce_protected():
    h = Harness()
    status, headers, body = h.request("/snapshot?capability=transaction_analytics")
    assert status == 200 and body["lineage"]["activation_id"] == ACTIVATION
    assert headers["cache-control"] == "no-store, private"
    assert "dataframe" not in body and "snapshot_sha256" in body
    status, headers, html = h.request("/review?capability=transaction_analytics")
    assert status == 200 and "chart-month" in html and "Original warning." in html
    assert "nonce-" in headers["content-security-policy"]


def test_save_report_navigation_preserves_selection_and_requires_composed_history():
    for enabled in (False, True):
        h = Harness(reports_enabled=enabled)
        status, _, html = h.request("/review?capability=transaction_analytics")
        assert status == 200 and ("Save report</a>" in html) is enabled
        if enabled:
            expected = f"/reports/review?capability=transaction_analytics&amp;activation={ACTIVATION}&amp;revision=1"
            assert expected in html


def test_report_rechecks_exact_selection_and_never_switches_after_pointer_change():
    h = Harness()
    suffix = f"/report?capability=transaction_analytics&activation={ACTIVATION}&revision=1"
    status, headers, html = h.request(suffix)
    assert status == 200 and headers["content-disposition"].startswith("attachment;")
    assert "<script" not in html and h.fixture.sources.loads == 1
    h.fixture.decision.revision = 2
    status, headers, html = h.request(suffix)
    assert status == 409 and "Saved analysis unavailable" in html
    assert "content-disposition" not in headers


def _raw_get(app, path: str, cookie: str):
    import asyncio

    async def run():
        sent = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            sent.append(message)

        route_path, _, query = path.partition("?")
        await app(
            {
                "type": "http",
                "method": "GET",
                "path": route_path,
                "query_string": query.encode(),
                "headers": [(b"cookie", cookie.encode())],
            },
            receive,
            send,
        )
        start = sent[0]
        headers = {k.decode(): v.decode() for k, v in start["headers"]}
        payload = b"".join(m.get("body", b"") for m in sent[1:])
        return start["status"], headers, payload

    return asyncio.run(run())


def test_json_and_pdf_downloads_use_the_same_exact_report_binding():
    h = Harness()
    suffix = f"/report?capability=transaction_analytics&activation={ACTIVATION}&revision=1&format=json"
    status, headers, result = h.request(suffix)
    assert status == 200 and headers["content-disposition"].endswith('.json"')
    assert result["lineage"]["activation_id"] == ACTIVATION and h.fixture.sources.loads == 1
    pdf_status, pdf_headers, pdf_body = _raw_get(h.app, h.base + suffix.replace("format=json", "format=pdf"), h.cookie)
    assert pdf_status == 200 and pdf_headers["content-type"] == "application/pdf"
    assert pdf_headers["content-disposition"].endswith('.pdf"')
    assert pdf_body.startswith(b"%PDF-")
    review_status, _, review_html = h.request("/review?capability=transaction_analytics")
    assert review_status == 200 and "Download PDF report</a>" in review_html
    h.fixture.decision.revision = 2
    assert h.request(suffix)[0] == 409
    assert _raw_get(h.app, h.base + suffix.replace("format=json", "format=pdf"), h.cookie)[0] == 409
    assert h.request(suffix.replace("format=json", "format=xml"))[0] == 400


def test_missing_expired_or_ambiguous_session_and_cross_origin_are_denied():
    h = Harness()
    assert h.request("/snapshot?capability=transaction_analytics", cookie=False)[0] == 401
    assert h.request("/snapshot?capability=transaction_analytics", headers=[("cookie", h.cookie)])[0] == 400
    assert (
        h.request("/snapshot?capability=transaction_analytics", headers=[("origin", "https://untrusted.example")])[0]
        == 403
    )
    assert h.fixture.sources.loads == 0


def test_unknown_duplicate_or_malformed_selection_and_methods_fail_closed():
    h = Harness()
    for suffix in (
        "/snapshot",
        "/snapshot?capability=transaction_analytics&capability=customer_analytics",
        "/snapshot?capability=transaction_analytics&unexpected=yes",
        "/report?capability=transaction_analytics",
        "/report?capability=transaction_analytics&activation=bad&revision=1",
        f"/report?capability=transaction_analytics&activation={ACTIVATION}&revision=01",
    ):
        assert h.request(suffix)[0] == 400
    assert h.request("/snapshot?capability=transaction_analytics", method="POST")[0] == 405
    assert h.request("/snapshot?capability=model_exploration")[0] == 422
    assert h.fixture.sources.loads == 0


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("permission_required", 403),
        ("active_dataset_not_found", 404),
        ("analysis_activation_changed", 409),
        ("analysis_privacy_restricted", 422),
        ("unclassified_internal_error", 503),
    ],
)
def test_source_denials_are_safe_and_never_replace_the_requested_dataset(code, expected):
    h = Harness()

    def fail(*args, **kwargs):
        raise ActiveAnalysisError(code)

    h.fixture.sources.load = fail
    status, _, data = h.request("/snapshot?capability=transaction_analytics")
    assert status == expected and "error" in data and "metrics" not in data


def test_rate_limit_preflight_and_internal_failure_do_not_expose_private_details():
    h = Harness(rate_limit=1)
    suffix = "/snapshot?capability=transaction_analytics"
    assert h.request(suffix)[0] == 200
    status, headers, data = h.request(suffix)
    assert status == 429 and "retry-after" in headers
    assert h.fixture.sources.loads == 1
    h = Harness()

    def fail(*args, **kwargs):
        raise RuntimeError("private-provider-credential")

    h.fixture.sources.load = fail
    status, _, data = h.request(suffix)
    assert status == 503 and "private-provider" not in str(data)
    assert h.request(suffix, method="OPTIONS", headers=[("origin", ORIGIN)])[0] == 200
    assert h.request(suffix, method="OPTIONS")[0] == 403


def test_saved_pdf_handles_unavailable_trend_and_warnings():
    from pulseiq.report import build_saved_analysis_pdf

    pdf = build_saved_analysis_pdf(
        {
            "selected_capability": "transaction_analytics",
            "generated_at": "2026-11-24T00:00:00+00:00",
            "lineage": {"dataset_version_id": "v1", "activation_revision": 1},
            "metrics": [
                {
                    "label": "Transaction value",
                    "value": None,
                    "unit": "currency",
                    "currency": None,
                    "status": "unavailable",
                    "quality_status": "blocked",
                    "definition_version": "v1",
                    "unavailable_reason": "Currency unconfirmed.",
                    "recovery": "Confirm currency.",
                }
            ],
            "warnings": [],
            "trend_unavailable_reason": "Period unconfirmed.",
            "disclosures": ["Demonstration only."],
        },
        snapshot_sha256="a" * 64,
        report_id="r1",
        created_at="2026-11-24T01:00:00+00:00",
    )
    assert pdf.startswith(b"%PDF-")


def test_saved_html_assets_use_valid_sign_in_and_workspace_links():
    from pathlib import Path

    assets = Path(__file__).resolve().parents[1] / "src" / "pulseiq" / "assets"
    for name in (
        "quality/review.html",
        "outcomes/review.html",
        "cases/review.html",
        "activation/review.html",
        "intake/review.html",
        "connections/review.html",
    ):
        html = (assets / name).read_text(encoding="utf-8")
        assert "/workspace" in html, name
        assert 'href="/auth/login"' not in html, name


def test_saved_business_module_analysis_and_pdf():
    from types import SimpleNamespace

    import pandas as pd

    from pulseiq.datasets.contracts import DatasetCapability
    from pulseiq.datasets.mapping import (
        AmountDirection,
        ConfirmedFieldMapping,
        CurrencyMode,
        PeriodSemantics,
        TargetType,
        TimeSemantics,
        UnitSemantics,
    )
    from pulseiq.ingestion import GovernedConcept

    h = Harness()
    sales_df = pd.DataFrame(
        {
            "date": ["2026-10-01", "2026-11-01"],
            "category": ["Retail", "Wholesale"],
            "revenue": ["1500.0", "2500.0"],
            "cost": ["900.0", "1400.0"],
        }
    )
    sales_mapping = SimpleNamespace(
        fields=(
            ConfirmedFieldMapping(
                "date",
                "date",
                GovernedConcept.DATE,
                TargetType.DATE,
                False,
                UnitSemantics.TEMPORAL,
                time_semantics=TimeSemantics.EVENT_TIME,
            ),
            ConfirmedFieldMapping(
                "category",
                "category",
                GovernedConcept.BUSINESS_CATEGORY,
                TargetType.STRING,
                False,
                UnitSemantics.CATEGORY,
            ),
            ConfirmedFieldMapping(
                "revenue",
                "revenue",
                GovernedConcept.REVENUE,
                TargetType.DECIMAL,
                False,
                UnitSemantics.MONEY,
                CurrencyMode.FIXED,
                "NGN",
                PeriodSemantics.DAILY,
                AmountDirection.INFLOW_POSITIVE,
            ),
            ConfirmedFieldMapping(
                "cost",
                "cost",
                GovernedConcept.COST,
                TargetType.DECIMAL,
                False,
                UnitSemantics.MONEY,
                CurrencyMode.FIXED,
                "NGN",
                PeriodSemantics.DAILY,
                AmountDirection.OUTFLOW_POSITIVE,
            ),
        ),
    )
    h.fixture.decision.eligibility.capabilities = (DatasetCapability.SALES_ANALYTICS,)
    h.fixture.loaded.dataframe = sales_df
    h.fixture.loaded.mapping = sales_mapping

    status, _, body = h.request("/snapshot?capability=sales_analytics")
    assert status == 200 and body["selected_capability"] == "sales_analytics"
    assert any(m["metric_id"] == "sales_revenue" and m["value"] == 4000.0 for m in body["metrics"])
    pdf_status, _, pdf_bytes = _raw_get(
        h.app,
        h.base + f"/report?capability=sales_analytics&activation={ACTIVATION}&revision=1&format=pdf",
        h.cookie,
    )
    assert pdf_status == 200 and pdf_bytes.startswith(b"%PDF-")
