"""Recurring sources reject unsafe inputs, reconcile exactly and stay read-only."""

from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID

import pytest

from pulseiq.recurring import ConnectionError, SourceDefinition, reconcile, require_aware, snapshot
from pulseiq.recurring_adapters import fetch_source, read_https_json
from pulseiq.recurring_review import recurring_review_html
from pulseiq.recurring_runtime import S3QuarantineWriter, load_registry, refresh_once


def definition(kind="https_json", options=None):
    return SourceDefinition(
        *(str(UUID(int=n)) for n in range(1, 6)),
        "Sales",
        kind,
        60,
        ("id",),
        "PULSEIQ_SOURCE_TOKEN",
        options or {"url": "https://api.example.com/data", "columns": ["id", "value"]},
    )


def test_reconciliation_stable_order_and_real_changes():
    first = snapshot(["id", "value"], [["a", 1], ["b", 2]], ("id",))
    assert first == snapshot(["id", "value"], [["b", 2], ["a", 1]], ("id",))
    second = snapshot(["id", "value"], [["b", 3], ["c", 4]], ("id",))
    assert reconcile(first.row_hashes, second) == {
        "baseline": False,
        "rows": 2,
        "added": 1,
        "removed": 1,
        "changed": 1,
        "unchanged": 0,
    }
    assert reconcile(None, first)["baseline"] is True
    assert "a" not in first.row_hashes and "b" not in first.row_hashes


@pytest.mark.parametrize(
    "rows,code",
    [
        ([["a", 1], ["a", 2]], "source_duplicate_key"),
        ([["", 1]], "source_key_missing"),
        ([["a"]], "source_shape_changed"),
        ([["a", float("nan")]], "invalid_source_value"),
        ([["a", {"secret": 1}]], "invalid_source_value"),
    ],
)
def test_snapshot_rejects_ambiguous_or_invalid_values(rows, code):
    with pytest.raises(ConnectionError) as caught:
        snapshot(["id", "value"], rows, ("id",))
    assert caught.value.code == code


def test_postgres_scalar_types_preserve_exact_values():
    result = snapshot(["id", "amount", "at"], [["a", Decimal("123.001"), datetime(2026, 1, 1, tzinfo=UTC)]], ("id",))
    assert b"123.001" in result.csv_bytes and b"2026-01-01T00:00:00+00:00" in result.csv_bytes


@pytest.mark.parametrize(
    "url",
    [
        "http://api.example.com/data",
        "https://user:pw@api.example.com/data",
        "https://api.example.com:8443/data",
        "https://api.example.com/data?token=secret",
    ],
)
def test_definition_disallows_insecure_or_embedded_secrets(url):
    with pytest.raises(ConnectionError):
        definition(options={"url": url, "columns": ["id"]})


def test_fetch_json_requires_complete_scalar_rows_and_credentials(monkeypatch):
    monkeypatch.setattr("pulseiq.recurring_adapters.read_https_json", lambda *args: [{"id": "a", "value": 7}])
    assert fetch_source(definition(), {"PULSEIQ_SOURCE_TOKEN": "token"}).csv_bytes == b"id,value\na,7\n"
    with pytest.raises(ConnectionError) as caught:
        fetch_source(definition(), {})
    assert caught.value.code == "source_credentials_unavailable"
    monkeypatch.setattr(
        "pulseiq.recurring_adapters.read_https_json", lambda *args: [{"id": "a", "value": 7, "extra": 1}]
    )
    with pytest.raises(ConnectionError):
        fetch_source(definition(), {"PULSEIQ_SOURCE_TOKEN": "token"})


def test_sheets_uses_readonly_value_endpoint_and_pads_blanks(monkeypatch):
    calls = []

    def read(url, token):
        calls.append((url, token))
        return {"values": [["id", "value"], ["a"]]}

    monkeypatch.setattr("pulseiq.recurring_adapters.read_https_json", read)
    source = definition("sheets", {"spreadsheet_id": "abc123456789", "range": "Sales!A1:B50001"})
    assert fetch_source(source, {"PULSEIQ_SOURCE_TOKEN": "token"}).csv_bytes == b"id,value\na,\n"
    assert "majorDimension=ROWS" in calls[0][0] and "UNFORMATTED_VALUE" in calls[0][0]


def test_https_denies_private_or_mixed_dns_before_credentials_leave(monkeypatch):
    monkeypatch.setattr("socket.getaddrinfo", lambda *args, **kwargs: [(None, None, None, None, ("127.0.0.1", 443))])
    with pytest.raises(ConnectionError) as caught:
        read_https_json("https://example.com/data", "private-token")
    assert caught.value.code == "source_destination_denied"


@pytest.mark.parametrize("status,retryable", [(302, False), (401, False), (429, True), (503, True)])
def test_https_never_follows_redirects_and_classifies_recovery(monkeypatch, status, retryable):
    monkeypatch.setattr("socket.getaddrinfo", lambda *args, **kwargs: [(None, None, None, None, ("8.8.8.8", 443))])

    class Connection:
        def __init__(self, *args):
            pass

        def request(self, *args, **kwargs):
            pass

        def getresponse(self):
            return SimpleNamespace(status=status)

        def close(self):
            pass

    monkeypatch.setattr("pulseiq.recurring_adapters._PinnedHTTPS", Connection)
    with pytest.raises(ConnectionError) as caught:
        read_https_json("https://example.com/data", "token")
    assert caught.value.retryable is retryable


def test_storage_verifies_checksum_and_keeps_source_quarantined():
    data = snapshot(["id"], [["a"]], ("id",))

    class Client:
        def put_object(self, **kwargs):
            self.put = kwargs

        def head_object(self, **kwargs):
            return {
                "ContentLength": len(data.csv_bytes),
                "ContentType": "text/csv",
                "ChecksumSHA256": self.put["ChecksumSHA256"],
            }

    client = Client()
    S3QuarantineWriter(client, "quarantine", "123456789012").write("quarantine/only", data)
    assert client.put["IfNoneMatch"] == "*" and client.put["ServerSideEncryption"] == "AES256"


def test_review_escapes_provider_labels_and_contains_accessible_alternatives():
    page = recurring_review_html(
        status={
            "sources": [
                {
                    "actor_id": "owner",
                    "connection_id": "id",
                    "label": "<script>bad</script>",
                    "kind": "sheets",
                    "enabled": False,
                    "error_code": "revoked",
                    "last_success_at": None,
                    "next_refresh_at": None,
                }
            ],
            "history": [],
        },
        api_base="/connections",
        nonce="safe",
        csrf="csrf",
        actor_id="other",
    )
    assert "<script>bad</script>" not in page and "&lt;script&gt;" in page
    assert 'role="status"' in page and "View only" in page and 'scope="row"' in page
    assert "__SOURCES__" not in page and "box-shadow" not in page


def test_registry_duplicate_and_secret_exclusion(tmp_path):
    import json
    from dataclasses import asdict

    path = tmp_path / "registry.json"
    path.write_text(json.dumps([asdict(definition())]), encoding="utf-8")
    assert load_registry(path)[0] == definition()
    path.write_text(json.dumps([asdict(definition()), asdict(definition())]), encoding="utf-8")
    with pytest.raises(ConnectionError):
        load_registry(path)


def test_refresh_records_failures_without_losing_claim(monkeypatch):
    events = []
    repository = SimpleNamespace(
        claim=lambda *args: "claim", complete=lambda *args: None, fail=lambda *args: events.append(args)
    )

    def fail(*args):
        raise ConnectionError("source_credentials_revoked")

    monkeypatch.setattr("pulseiq.recurring_runtime.fetch_source", fail)
    assert refresh_once(repository, definition(), None, {}) == "failed"
    assert events[0][0] == "claim" and events[0][1].code == "source_credentials_revoked"
    assert replace(definition(), interval_minutes=15).interval_minutes == 15


@pytest.mark.parametrize(
    "changes",
    [
        {"connection_id": "00000000-0000-0000-0000-00000000000A"},
        {"interval_minutes": 1},
        {"kind": "arbitrary"},
        {"label": ""},
        {"label": "bad\nlabel"},
        {"key_columns": ()},
        {"key_columns": ("id", "id")},
        {"secret_ref": "PASSWORD"},
        {"options": {"url": "https://example.com", "columns": ["id"], "password": "not-allowed"}},
    ],
)
def test_source_definition_rejects_ambiguous_registry_settings(changes):
    with pytest.raises((ConnectionError, ValueError)):
        replace(definition(), **changes)


def test_source_columns_and_value_boundaries(monkeypatch):
    for columns in (["id", "id"], ["bad\ncolumn"], []):
        with pytest.raises(ConnectionError):
            snapshot(columns, [], ("id",))
    for value in (Decimal("NaN"), "x\x00y", "x" * 32769):
        with pytest.raises(ConnectionError):
            snapshot(["id", "value"], [["a", value]], ("id",))
    result = snapshot(["id", "value"], [["a", True], ["b", UUID(int=20)]], ("id",))
    assert b"true" in result.csv_bytes and str(UUID(int=20)).encode() in result.csv_bytes
    with pytest.raises(ConnectionError):
        snapshot(["id"], [["a"]], ("missing",))
    monkeypatch.setattr("pulseiq.recurring.MAX_BYTES", 3)
    with pytest.raises(ConnectionError):
        snapshot(["id"], [["abcd"]], ("id",))
    with pytest.raises(ConnectionError):
        snapshot(["id"], [["a"]], ("id",))
    with pytest.raises(ValueError):
        require_aware(datetime(2026, 1, 1))


def test_sheets_registry_and_response_shapes_are_strict(monkeypatch):
    with pytest.raises(ConnectionError):
        definition("sheets", {"spreadsheet_id": "invalid", "range": "A:A"})
    with pytest.raises(ConnectionError):
        definition("postgres", {"host": "missing other settings"})
    source = definition("sheets", {"spreadsheet_id": "abc123456789", "range": "Sales!A1:B50001"})
    for result in ({}, {"values": []}, {"values": ["not-a-row"]}):
        monkeypatch.setattr("pulseiq.recurring_adapters.read_https_json", lambda *args, result=result: result)
        with pytest.raises(ConnectionError):
            fetch_source(source, {source.secret_ref: "token"})
    monkeypatch.setattr("pulseiq.recurring_adapters.read_https_json", lambda *args: {"items": []})
    with pytest.raises(ConnectionError):
        fetch_source(definition(), {source.secret_ref: "token"})


def test_review_owner_recovery_actions_and_downstream_alerts_are_explicit():
    source = {
        "actor_id": "owner",
        "connection_id": "id",
        "label": "Sales",
        "kind": "postgres",
        "enabled": True,
        "error_code": None,
        "import_status": "quarantined",
        "last_success_at": None,
        "next_refresh_at": None,
    }
    run = {
        "occurred_at": "2026-11-15T00:00:00+00:00",
        "status": "import_queued",
        "summary": {"rows": 1, "removed": 2},
        "dataset_version_id": "exact-version",
        "error_code": None,
        "import_status": "quarantined",
    }
    page = recurring_review_html(
        status={"sources": [source], "history": [run]},
        api_base="/connections",
        nonce="nonce",
        csrf="csrf",
        actor_id="owner",
    )
    assert "Needs attention" in page and "Imported version needs review: quarantined" in page
    assert 'data-action="retry"' in page and "removed: 2" in page and "exact-version" in page
    assert "Import needs review" in page and 'href="/workspace"' in page
