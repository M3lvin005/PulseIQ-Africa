"""Read-only provider adapters with pinned destinations and bounded responses."""

from __future__ import annotations

import http.client
import ipaddress
import json
import socket
import ssl
from collections.abc import Mapping
from decimal import Decimal
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

import psycopg
from psycopg import sql

from .recurring import MAX_BYTES, MAX_ROWS, ConnectionError, SourceDefinition, SourceSnapshot, snapshot


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    output: dict[str, Any] = {}
    for key, value in pairs:
        if key in output:
            raise ConnectionError("source_duplicate_json_field")
        output[key] = value
    return output


def _reject_constant(value: str) -> Any:
    raise ConnectionError("invalid_source_value")


class _PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, host: str, address: str) -> None:
        self._tls_context = ssl.create_default_context()
        super().__init__(host, timeout=15, context=self._tls_context)
        self._address = address

    def connect(self) -> None:
        # Resolve once, validate every result, then connect exactly that address.
        raw = socket.create_connection((self._address, 443), self.timeout)
        try:
            self.sock = self._tls_context.wrap_socket(raw, server_hostname=self.host)
        except BaseException:
            raw.close()
            raise


_DEFAULT_SHEETS_TOKEN_URI = "https://oauth2.googleapis.com/token"
_TOKEN_RESPONSE_MAX_BYTES = 64 * 1024


def _pinned_https_json_request(
    url: str,
    *,
    method: str,
    headers: dict[str, str],
    body: bytes | None = None,
    max_bytes: int = MAX_BYTES,
    auth_error_on_400: bool = False,
    bearer_token: str | None = None,
) -> Any:
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.port not in {None, 443} or parsed.username:
        raise ConnectionError("source_destination_denied")
    try:
        addresses = sorted(
            {str(entry[4][0]) for entry in socket.getaddrinfo(parsed.hostname, 443, type=socket.SOCK_STREAM)}
        )
        if not addresses or not all(ipaddress.ip_address(address).is_global for address in addresses):
            raise ConnectionError("source_destination_denied")
        connection = _PinnedHTTPS(parsed.hostname, addresses[0])
        try:
            target = parsed.path or "/"
            if parsed.query:
                target += "?" + parsed.query
            if bearer_token is not None and (
                not bearer_token or len(bearer_token) > 8192 or any(ord(c) < 33 or ord(c) > 126 for c in bearer_token)
            ):
                raise ConnectionError("source_credentials_unavailable")
            connection.request(method, target, body=body, headers=headers)
            response = connection.getresponse()
            if response.status in {401, 403} or (auth_error_on_400 and response.status == 400):
                raise ConnectionError("source_credentials_revoked")
            if response.status != 200:
                raise ConnectionError("source_http_failure", retryable=response.status == 429 or response.status >= 500)
            if response.getheader("Content-Encoding", "identity") != "identity":
                raise ConnectionError("source_encoding_unsupported")
            media = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
            if media != "application/json" and not media.endswith("+json"):
                raise ConnectionError("source_content_type_invalid")
            payload = response.read(max_bytes + 1)
            if len(payload) > max_bytes:
                raise ConnectionError("source_too_large")
            return json.loads(
                payload, object_pairs_hook=_unique_pairs, parse_float=Decimal, parse_constant=_reject_constant
            )
        finally:
            connection.close()
    except ConnectionError:
        raise
    except (OSError, ValueError, RecursionError, http.client.HTTPException) as exc:
        raise ConnectionError("source_unavailable", retryable=True) from exc


def read_https_json(url: str, token: str) -> Any:
    return _pinned_https_json_request(
        url,
        method="GET",
        headers={"Authorization": "Bearer " + token, "Accept": "application/json"},
        bearer_token=token,
    )


def resolve_sheets_access_token(secret: str) -> str:
    """Use a static bearer token directly, or exchange a JSON OAuth refresh credential."""

    stripped = secret.strip()
    if not stripped.startswith("{"):
        return secret
    try:
        parsed = json.loads(stripped, object_pairs_hook=_unique_pairs, parse_constant=_reject_constant)
    except ValueError as exc:
        raise ConnectionError("source_credentials_unavailable") from exc
    if not isinstance(parsed, dict):
        raise ConnectionError("source_credentials_unavailable")
    allowed = {"refresh_token", "client_id", "client_secret", "token_uri"}
    if set(parsed) - allowed or not {"refresh_token", "client_id", "client_secret"}.issubset(parsed):
        raise ConnectionError("source_credentials_unavailable")
    refresh_token = parsed["refresh_token"]
    client_id = parsed["client_id"]
    client_secret = parsed["client_secret"]
    token_uri = parsed.get("token_uri", _DEFAULT_SHEETS_TOKEN_URI)
    if not all(
        isinstance(v, str) and 1 <= len(v) <= 4096 for v in (refresh_token, client_id, client_secret, token_uri)
    ):
        raise ConnectionError("source_credentials_unavailable")
    endpoint = urlsplit(token_uri)
    if (
        endpoint.scheme != "https"
        or not endpoint.hostname
        or endpoint.port not in {None, 443}
        or endpoint.username is not None
        or endpoint.password is not None
        or endpoint.query
        or endpoint.fragment
    ):
        raise ConnectionError("source_destination_denied")
    form = urlencode(
        {
            "grant_type": "refresh_token",
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
        }
    ).encode("utf-8")
    response = _pinned_https_json_request(
        token_uri,
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        body=form,
        max_bytes=_TOKEN_RESPONSE_MAX_BYTES,
        auth_error_on_400=True,
    )
    if not isinstance(response, dict):
        raise ConnectionError("source_credentials_revoked")
    access_token = response.get("access_token")
    if not isinstance(access_token, str) or not access_token or len(access_token) > 8192:
        raise ConnectionError("source_credentials_revoked")
    return access_token


def fetch_source(definition: SourceDefinition, secrets: Mapping[str, str]) -> SourceSnapshot:
    secret = secrets.get(definition.secret_ref, "")
    if not secret:
        raise ConnectionError("source_credentials_unavailable")
    options = definition.options
    if definition.kind == "sheets":
        token = resolve_sheets_access_token(secret)
        url = (
            "https://sheets.googleapis.com/v4/spreadsheets/"
            + quote(str(options["spreadsheet_id"]), safe="")
            + "/values/"
            + quote(str(options["range"]), safe="")
            + "?"
            + urlencode({"majorDimension": "ROWS", "valueRenderOption": "UNFORMATTED_VALUE"})
        )
        result = read_https_json(url, token)
        if not isinstance(result, dict) or not isinstance(result.get("values"), list) or not result["values"]:
            raise ConnectionError("source_empty_or_invalid")
        values = result["values"]
        if not all(isinstance(row, list) for row in values):
            raise ConnectionError("source_shape_changed")
        # Sheets omits trailing empty cells; pad them without hiding extra columns.
        width = len(values[0])
        rows = [row + [None] * (width - len(row)) for row in values[1:]]
        return snapshot(values[0], rows, definition.key_columns)
    if definition.kind == "https_json":
        result = read_https_json(str(options["url"]), secret)
        if not isinstance(result, list) or len(result) > MAX_ROWS:
            raise ConnectionError("source_shape_changed")
        columns = tuple(options["columns"])
        if not all(isinstance(row, dict) and set(row) == set(columns) for row in result):
            raise ConnectionError("source_shape_changed")
        return snapshot(columns, [[row[c] for c in columns] for row in result], definition.key_columns)
    try:
        # Both host and pinned hostaddr are mandatory; TLS verifies the named host.
        # No DSN/options/query text from users, no libpq ambient service settings.
        with psycopg.connect(
            host=str(options["host"]),
            hostaddr=str(options["hostaddr"]),
            port=options["port"],
            dbname=str(options["database"]),
            user=str(options["user"]),
            password=secret,
            sslmode="verify-full",
            sslrootcert=str(options["ca_file"]),
            connect_timeout=10,
            application_name="pulseiq-recurring-readonly",
            options="-c statement_timeout=15000 -c lock_timeout=3000",
        ) as connection:
            connection.read_only = True
            with connection.cursor(name="pulseiq_bounded_snapshot") as cursor:
                columns = tuple(options["columns"])
                cursor.itersize = 1
                # Guard values in PostgreSQL before they cross the wire. LIMIT
                # alone cannot bound a single enormous text/bytea/provider cell.
                expressions = [
                    sql.SQL("CASE WHEN octet_length({}::text)<=32768 THEN {}::text ELSE NULL END").format(
                        sql.Identifier(c), sql.Identifier(c)
                    )
                    for c in columns
                ]
                oversized = sql.SQL(" OR ").join(
                    sql.SQL("octet_length({}::text)>32768").format(sql.Identifier(c)) for c in columns
                )
                cursor.execute(
                    sql.SQL("SELECT {},({}) FROM {}.{} LIMIT {}").format(
                        sql.SQL(",").join(expressions),
                        oversized,
                        sql.Identifier(str(options["schema"])),
                        sql.Identifier(str(options["table"])),
                        sql.Literal(MAX_ROWS + 1),
                    )
                )
                database_rows: list[tuple[Any, ...]] = []
                total = 0
                for row in cursor:
                    total += sum(len(str(value).encode("utf-8")) for value in row[:-1])
                    if row[-1] or len(database_rows) == MAX_ROWS or total > MAX_BYTES:
                        raise ConnectionError("source_too_large")
                    database_rows.append(row[:-1])
                return snapshot(columns, database_rows, definition.key_columns)
    except ConnectionError:
        raise
    except psycopg.Error as exc:
        code = "source_credentials_revoked" if exc.sqlstate and exc.sqlstate.startswith("28") else "source_unavailable"
        raise ConnectionError(code, retryable=code == "source_unavailable") from exc
