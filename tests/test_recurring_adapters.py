"""Provider boundary tests: pinned TLS, bounded JSON and SQL-side byte guards."""

from contextlib import contextmanager
from types import SimpleNamespace

import psycopg
import pytest

from pulseiq.recurring import ConnectionError
from pulseiq.recurring_adapters import _PinnedHTTPS, fetch_source, read_https_json
from test_recurring import definition


def database_options():
    return {
        "host": "db.example.com",
        "hostaddr": "192.0.2.10",
        "port": 5432,
        "database": "business",
        "user": "reader",
        "schema": "reporting",
        "table": "approved",
        "columns": ["id", "value"],
        "ca_file": "/ca.crt",
    }


def test_postgres_readonly_pinned_tls_quoted_query_and_bounded_cursor(monkeypatch):
    calls = []

    class Cursor:
        itersize = 100

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def execute(self, query):
            calls.append(query.as_string())

        def __iter__(self):
            return iter([("a", "7", False)])

    cursor = Cursor()
    connection = SimpleNamespace(read_only=False, cursor=lambda **kwargs: cursor)

    @contextmanager
    def connect(**kwargs):
        calls.append(kwargs)
        yield connection

    monkeypatch.setattr("pulseiq.recurring_adapters.psycopg.connect", connect)
    source = definition("postgres", database_options())
    result = fetch_source(source, {source.secret_ref: "password"})
    assert result.csv_bytes == b"id,value\na,7\n"
    assert connection.read_only and cursor.itersize == 1
    assert calls[0]["sslmode"] == "verify-full" and calls[0]["hostaddr"] == "192.0.2.10"
    assert "octet_length" in calls[1] and "32768" in calls[1] and '"reporting"."approved"' in calls[1]


def test_postgres_oversize_provider_cell_is_rejected_before_snapshot(monkeypatch):
    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def execute(self, query):
            pass

        def __iter__(self):
            return iter([("a", None, True)])

    @contextmanager
    def connect(**kwargs):
        yield SimpleNamespace(read_only=False, cursor=lambda **kwargs: Cursor())

    monkeypatch.setattr("pulseiq.recurring_adapters.psycopg.connect", connect)
    source = definition("postgres", database_options())
    with pytest.raises(ConnectionError) as caught:
        fetch_source(source, {source.secret_ref: "password"})
    assert caught.value.code == "source_too_large"


def test_postgres_connection_failure_is_safe_and_retryable(monkeypatch):
    def connect(**kwargs):
        raise psycopg.OperationalError("provider-private-error")

    monkeypatch.setattr("pulseiq.recurring_adapters.psycopg.connect", connect)
    source = definition("postgres", database_options())
    with pytest.raises(ConnectionError) as caught:
        fetch_source(source, {source.secret_ref: "password"})
    assert caught.value.retryable and "provider-private-error" not in str(caught.value)


def json_transport(
    monkeypatch, *, body=b'[{"id":"a","value":1.234567890123456789}]', encoding="identity", media="application/json"
):
    calls = []
    monkeypatch.setattr("socket.getaddrinfo", lambda *args, **kwargs: [(None, None, None, None, ("8.8.8.8", 443))])

    class Response:
        status = 200

        def getheader(self, name, default=""):
            return encoding if name == "Content-Encoding" else media

        def read(self, limit):
            return body

    class Transport:
        def __init__(self, host, address):
            calls.append((host, address))

        def request(self, *args, **kwargs):
            calls.append((args, kwargs))

        def getresponse(self):
            return Response()

        def close(self):
            calls.append("closed")

    monkeypatch.setattr("pulseiq.recurring_adapters._PinnedHTTPS", Transport)
    return calls


def test_json_transport_pins_address_preserves_decimal_and_closes(monkeypatch):
    calls = json_transport(monkeypatch)
    result = read_https_json("https://example.com/data?dimension=rows", "token")
    assert str(result[0]["value"]) == "1.234567890123456789"
    assert calls[0] == ("example.com", "8.8.8.8") and calls[-1] == "closed"
    assert calls[1][0] == ("GET", "/data?dimension=rows")


@pytest.mark.parametrize(
    "kwargs,code",
    [
        ({"encoding": "gzip"}, "source_encoding_unsupported"),
        ({"media": "text/html"}, "source_content_type_invalid"),
        ({"body": b'{"id":1,"id":2}'}, "source_duplicate_json_field"),
        ({"body": b'{"value":NaN}'}, "invalid_source_value"),
        ({"body": b"not-json"}, "source_unavailable"),
    ],
)
def test_json_transport_rejects_ambiguous_or_unsupported_responses(monkeypatch, kwargs, code):
    calls = json_transport(monkeypatch, **kwargs)
    with pytest.raises(ConnectionError) as caught:
        read_https_json("https://example.com/data", "token")
    assert caught.value.code == code and calls[-1] == "closed"


def test_json_transport_rejects_insecure_urls_and_credentials(monkeypatch):
    with pytest.raises(ConnectionError):
        read_https_json("http://example.com", "token")
    calls = json_transport(monkeypatch)
    with pytest.raises(ConnectionError) as caught:
        read_https_json("https://example.com", "bad\nheader")
    assert caught.value.code == "source_credentials_unavailable" and calls[-1] == "closed"


def test_pinned_tls_uses_original_hostname_and_closes_raw_socket_on_handshake_error(monkeypatch):
    calls = []
    raw = SimpleNamespace(close=lambda: calls.append("closed"))
    monkeypatch.setattr("socket.create_connection", lambda *args: raw)
    transport = _PinnedHTTPS("api.example.com", "8.8.8.8")

    def wrap(value, **kwargs):
        calls.append(kwargs)
        raise OSError("bad TLS")

    transport._tls_context = SimpleNamespace(wrap_socket=wrap)
    with pytest.raises(OSError):
        transport.connect()
    assert calls == [{"server_hostname": "api.example.com"}, "closed"]


@pytest.mark.parametrize(
    "change",
    [
        {"port": "5432"},
        {"port": 0},
        {"hostaddr": "localhost"},
        {"host": "bad@host"},
        {"table": "table; DROP SCHEMA pulseiq"},
        {"columns": ["bad;sql"]},
        {"ca_file": ""},
    ],
)
def test_postgres_operator_definition_requires_explicit_safe_destination(change):
    with pytest.raises(ConnectionError):
        definition("postgres", {**database_options(), **change})


def test_sheets_oauth_refresh_token_exchange_and_revocation(monkeypatch):
    import json

    monkeypatch.setattr("socket.getaddrinfo", lambda *args, **kwargs: [(None, None, None, None, ("8.8.8.8", 443))])
    requests = []

    class Transport:
        def __init__(self, host, address):
            self.host = host

        def request(self, method, target, body=None, headers=None):
            requests.append((self.host, method, target, body, headers))

        def getresponse(self):
            if self.host == "oauth2.googleapis.com":
                if b"revoked-token" in (requests[-1][3] or b""):
                    return SimpleNamespace(
                        status=400,
                        getheader=lambda name, default="": "application/json" if name == "Content-Type" else default,
                        read=lambda n: b'{"error":"invalid_grant"}',
                    )
                return SimpleNamespace(
                    status=200,
                    getheader=lambda name, default="": "application/json" if name == "Content-Type" else "identity",
                    read=lambda n: b'{"access_token":"fresh-access-token","expires_in":3600}',
                )
            return SimpleNamespace(
                status=200,
                getheader=lambda name, default="": "application/json" if name == "Content-Type" else "identity",
                read=lambda n: b'{"values":[["id","amount"],["t1",100]]}',
            )

        def close(self):
            pass

    monkeypatch.setattr("pulseiq.recurring_adapters._PinnedHTTPS", Transport)
    source = definition("sheets", {"spreadsheet_id": "sheet_1234567890", "range": "Sales!A1:B10"})
    cred = json.dumps({"refresh_token": "r-tok", "client_id": "cid", "client_secret": "csec"})
    result = fetch_source(source, {source.secret_ref: cred})
    assert result.csv_bytes == b"id,amount\nt1,100\n"
    assert requests[0][0] == "oauth2.googleapis.com" and requests[0][1] == "POST"
    assert requests[1][0] == "sheets.googleapis.com"
    assert requests[1][4]["Authorization"] == "Bearer fresh-access-token"

    revoked_cred = json.dumps({"refresh_token": "revoked-token", "client_id": "cid", "client_secret": "csec"})
    with pytest.raises(ConnectionError) as caught:
        fetch_source(source, {source.secret_ref: revoked_cred})
    assert caught.value.code == "source_credentials_revoked"

    bad_uri = json.dumps(
        {"refresh_token": "r", "client_id": "c", "client_secret": "s", "token_uri": "http://insecure.example/token"}
    )
    with pytest.raises(ConnectionError) as caught:
        fetch_source(source, {source.secret_ref: bad_uri})
    assert caught.value.code == "source_destination_denied"
