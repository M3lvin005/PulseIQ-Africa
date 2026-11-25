"""Retained host startup gates and partial resource cleanup without network."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any

import pytest
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

from pulseiq.saved_host import SavedHost, SavedHostStartupError, open_saved_host_resources, verify_runtime_role


def config() -> Any:
    return SimpleNamespace(
        security=SimpleNamespace(
            app_origin="https://app.pulseiq.africa",
            allowed_origins=frozenset({"https://app.pulseiq.africa"}),
            database_url="tenant-secret",
            quarantine_bucket="quarantine-test",
            redis_url="redis-secret",
        ),
        auth_database_url="auth-secret",
        aws_region="eu-west-1",
        normalized_bucket="normalized-test",
        expected_bucket_owner="123456789012",
    )


async def request(
    host: SavedHost, headers: list[tuple[bytes, bytes]] | None = None, path: str = "/workspace"
) -> list[Any]:
    messages: list[Any] = []

    async def receive() -> Any:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Any) -> None:
        messages.append(message)

    await host(
        {
            "type": "http",
            "method": "GET",
            "path": path,
            "raw_path": b"/workspace",
            "query_string": b"",
            "scheme": "https",
            "server": ("app.pulseiq.africa", 443),
            "client": ("127.0.0.1", 123),
            "headers": headers if headers is not None else [(b"host", b"app.pulseiq.africa")],
        },
        receive,
        send,
    )
    return messages


def test_lifecycle_exposes_portal_only_between_successful_start_and_close() -> None:
    events: list[str] = []

    @contextmanager
    def resources(settings: Any) -> Any:
        events.append("open")
        try:
            yield "bound"
        finally:
            events.append("closed")

    def compose(settings: Any, bound: Any, clock: Any) -> Starlette:
        assert bound == "bound" and clock().tzinfo is not None
        events.append("compose")
        return Starlette(routes=[Route("/workspace", lambda request: JSONResponse({"ready": True}))])

    host = SavedHost(config(), resources=resources, compose=compose)

    async def run() -> None:
        assert (await request(host))[0]["status"] == 503
        async with host.lifecycle.router.lifespan_context(host.lifecycle):
            assert (await request(host))[0]["status"] == 200
        assert (await request(host))[0]["status"] == 503

    asyncio.run(run())
    assert events == ["open", "compose", "closed"]


@pytest.mark.parametrize(
    "headers",
    [[(b"host", b"attacker.example")], [], [(b"host", b"app.pulseiq.africa"), (b"host", b"app.pulseiq.africa")]],
)
def test_host_header_is_exact_and_unambiguous(headers: list[tuple[bytes, bytes]]) -> None:
    assert asyncio.run(request(SavedHost(config()), headers))[0]["status"] == 400


def test_composition_failure_cleans_resources_and_hides_secret() -> None:
    closed: list[bool] = []

    @contextmanager
    def resources(settings: Any) -> Any:
        try:
            yield None
        finally:
            closed.append(True)

    def fail(*args: Any) -> Any:
        raise RuntimeError("password-in-provider-error")

    host = SavedHost(config(), resources=resources, compose=fail)

    async def run() -> None:
        async with host.lifecycle.router.lifespan_context(host.lifecycle):
            pytest.fail("Startup must fail")

    with pytest.raises(SavedHostStartupError) as failure:
        asyncio.run(run())
    assert "password" not in str(failure.value)
    assert failure.value.__suppress_context__
    assert closed == [True]
    assert asyncio.run(request(host))[0]["status"] == 503


def test_partial_pool_startup_closes_every_created_pool(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[Any] = []

    class Pool:
        def __init__(self, url: str, **kwargs: Any) -> None:
            assert kwargs["open"] is False and kwargs["timeout"] == 5
            self.url = url
            events.append(("new", url))

        def open(self) -> None:
            events.append(("open", self.url))

        def wait(self, **kwargs: Any) -> None:
            if self.url == "auth-secret":
                raise RuntimeError("secret-connection-error")

        def close(self, **kwargs: Any) -> None:
            events.append(("close", self.url))

    monkeypatch.setattr("pulseiq.saved_host.ConnectionPool", Pool)
    monkeypatch.setattr("pulseiq.saved_host.verify_runtime_role", lambda *args: None)
    with pytest.raises(SavedHostStartupError, match="could not start safely"), open_saved_host_resources(config()):
        pytest.fail("Must not yield half-open resources")
    assert events[-2:] == [("close", "auth-secret"), ("close", "tenant-secret")]


@pytest.mark.parametrize(
    "role", [("pulseiq_app", "owner", *([False] * 9)), ("pulseiq_app", "pulseiq_app", True, *([False] * 8)), None]
)
def test_runtime_role_verifies_actual_identity_and_privilege(role: Any) -> None:
    class Pool:
        @contextmanager
        def connection(self) -> Any:
            yield self

        def execute(self, *args: Any) -> Any:
            return self

        def fetchone(self) -> Any:
            return role

    with pytest.raises(SavedHostStartupError):
        verify_runtime_role(Pool(), "pulseiq_app")  # type: ignore[arg-type]


@pytest.mark.parametrize("safe_rls", [True, False])
def test_runtime_schema_requires_every_critical_table_and_forced_rls(safe_rls: bool) -> None:
    class Pool:
        @contextmanager
        def connection(self) -> Any:
            yield self

        def execute(self, *args: Any) -> Any:
            if len(args) > 1:
                self.tables = args[1][0]
            return self

        def fetchone(self) -> Any:
            return ("pulseiq_app", "pulseiq_app", *([False] * 9))

        def fetchall(self) -> Any:
            return [(name, True, safe_rls, True, True) for name in self.tables]

    if safe_rls:
        verify_runtime_role(Pool(), "pulseiq_app")  # type: ignore[arg-type]
    else:
        with pytest.raises(SavedHostStartupError):
            verify_runtime_role(Pool(), "pulseiq_app")  # type: ignore[arg-type]


@pytest.mark.parametrize("redis_ready", [True, False])
def test_resources_require_shared_redis_and_close_all_clients(
    monkeypatch: pytest.MonkeyPatch, redis_ready: bool
) -> None:
    closed: list[str] = []

    class Pool:
        def __init__(self, url: str, **kwargs: Any) -> None:
            self.url = url

        def open(self) -> None:
            pass

        def wait(self, **kwargs: Any) -> None:
            pass

        def close(self, **kwargs: Any) -> None:
            closed.append(self.url)

    class Client:
        @staticmethod
        def from_url(url: str, **kwargs: Any) -> Any:
            assert kwargs["max_connections"] == 8 and kwargs["socket_timeout"] == 5
            return Client()

        def ping(self) -> bool:
            return redis_ready

        def close(self) -> None:
            closed.append("redis")

    monkeypatch.setattr("pulseiq.saved_host.ConnectionPool", Pool)
    monkeypatch.setattr("pulseiq.saved_host.Redis", Client)

    class S3:
        def client(self, service: str, **kwargs: Any) -> Any:
            assert service == "s3" and kwargs["config"].ignore_configured_endpoint_urls
            return self

        def close(self) -> None:
            closed.append("s3")

    monkeypatch.setattr("pulseiq.saved_host.boto3.Session", S3)
    monkeypatch.setattr("pulseiq.saved_host.verify_runtime_role", lambda *args: None)
    if redis_ready:
        with open_saved_host_resources(config()) as resources:
            assert resources.tenant_pool.url == "tenant-secret"
            assert "secret" not in repr(resources)
    else:
        with pytest.raises(SavedHostStartupError), open_saved_host_resources(config()):
            pytest.fail("Shared rate limit protection must be available")
    assert closed == (["s3"] if redis_ready else []) + ["redis", "auth-secret", "tenant-secret"]


def test_health_and_saved_entry_use_safe_headers_and_explicit_saving() -> None:
    @contextmanager
    def resources(settings: Any) -> Any:
        yield None

    host = SavedHost(config(), resources=resources, compose=lambda *args: Starlette())

    async def run() -> None:
        assert (await request(host, path="/health/live"))[0]["status"] == 200
        assert (await request(host, path="/health/ready"))[0]["status"] == 503
        async with host.lifecycle.router.lifespan_context(host.lifecycle):
            assert (await request(host, path="/health/ready"))[0]["status"] == 200
            response = await request(host, path="/saved")
            assert response[0]["status"] == 200
            headers = dict(response[0]["headers"])
            assert b"no-store" in headers[b"cache-control"]
            assert b"form-action 'self'" in headers[b"content-security-policy"]
            assert b"does not transfer or save data" in response[1]["body"]
            assert b'action="/auth/login"' in response[1]["body"]
        assert (await request(host, path="/health/ready"))[0]["status"] == 503

    asyncio.run(run())


def test_pool_background_log_details_are_redacted_during_resource_lifetime(monkeypatch: pytest.MonkeyPatch) -> None:
    import logging

    observed: list[str] = []

    class Handler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            observed.append(self.format(record))

    class Pool:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        def open(self) -> None:
            logging.getLogger("psycopg.pool").warning("error connecting %s", "secret-db-password")
            raise RuntimeError("sensitive")

        def close(self, **kwargs: Any) -> None:
            pass

    monkeypatch.setattr("pulseiq.saved_host.ConnectionPool", Pool)
    logger = logging.getLogger("psycopg.pool")
    handler = Handler()
    before = tuple(logger.filters)
    logger.addHandler(handler)
    try:
        with pytest.raises(SavedHostStartupError), open_saved_host_resources(config()):
            pytest.fail("Should fail")
    finally:
        logger.removeHandler(handler)
    assert observed == ["Saved workspace database pool status changed."]
    assert tuple(logger.filters) == before


def test_cancelled_lifespan_still_closes_resources() -> None:
    import anyio

    closed: list[bool] = []

    @contextmanager
    def resources(settings: Any) -> Any:
        try:
            yield None
        finally:
            closed.append(True)

    host = SavedHost(config(), resources=resources, compose=lambda *args: Starlette())

    async def run() -> None:
        with anyio.CancelScope() as cancel:
            async with host.lifecycle.router.lifespan_context(host.lifecycle):
                cancel.cancel()
                await anyio.sleep(0)

    anyio.run(run)
    assert closed == [True]
    assert host._portal is None


@pytest.mark.parametrize("has_storage", [False, True])
def test_real_composition_registers_outcome_routes_before_case_catchall(has_storage: bool) -> None:
    from datetime import UTC, datetime

    from starlette.routing import Match

    from pulseiq.production_config import load_saved_host_config
    from pulseiq.saved_host import SavedHostResources, compose_saved_portal
    from test_saved_host_config import environment

    resources = SavedHostResources(None, None, None, object() if has_storage else None)  # type: ignore[arg-type]
    portal = compose_saved_portal(load_saved_host_config(environment()), resources, lambda: datetime.now(UTC))
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/v1/organizations/11111111-1111-4111-8111-111111111111"
        "/workspaces/22222222-2222-4222-8222-222222222222"
        "/cases/33333333-3333-4333-8333-333333333333/outcomes",
    }
    matches = [route for route in portal.routes if route.matches(scope)[0] == Match.FULL]
    assert len(matches) == (3 if has_storage else 2)  # outcomes/case catchall/quality catchall
    assert ("/outcomes" in matches[0].path) is has_storage
    scope["path"] = (
        "/api/v1/organizations/11111111-1111-4111-8111-111111111111"
        "/workspaces/22222222-2222-4222-8222-222222222222/connections/review"
    )
    matches = [route for route in portal.routes if route.matches(scope)[0] == Match.FULL]
    assert "/connections/" in matches[0].path


def test_s3_client_creation_failure_closes_both_pools_and_redis(monkeypatch: pytest.MonkeyPatch) -> None:
    closed: list[str] = []

    class Pool:
        def __init__(self, url: str, **kwargs: Any) -> None:
            self.url = url

        def open(self) -> None:
            pass

        def wait(self, **kwargs: Any) -> None:
            pass

        def close(self, **kwargs: Any) -> None:
            closed.append(self.url)

    class Client:
        @staticmethod
        def from_url(*args: Any, **kwargs: Any) -> Any:
            return Client()

        def ping(self) -> bool:
            return True

        def close(self) -> None:
            closed.append("redis")

    class Session:
        def client(self, *args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("sensitive-provider-credential-error")

    monkeypatch.setattr("pulseiq.saved_host.ConnectionPool", Pool)
    monkeypatch.setattr("pulseiq.saved_host.Redis", Client)
    monkeypatch.setattr("pulseiq.saved_host.boto3.Session", Session)
    monkeypatch.setattr("pulseiq.saved_host.verify_runtime_role", lambda *args: None)
    with pytest.raises(SavedHostStartupError) as failure, open_saved_host_resources(config()):
        pytest.fail("Must not yield without storage")
    assert "sensitive" not in str(failure.value)
    assert closed == ["redis", "auth-secret", "tenant-secret"]


def test_asgi_lifespan_protocol_opens_then_closes_resources() -> None:
    events: list[str] = []

    @contextmanager
    def resources(settings: Any) -> Any:
        events.append("open")
        try:
            yield None
        finally:
            events.append("close")

    host = SavedHost(config(), resources=resources, compose=lambda *args: Starlette())
    sent: list[Any] = []

    async def run() -> None:
        incoming = iter([{"type": "lifespan.startup"}, {"type": "lifespan.shutdown"}])

        async def receive() -> Any:
            return next(incoming)

        async def send(message: Any) -> None:
            sent.append(message)

        await host({"type": "lifespan", "state": {}}, receive, send)

    asyncio.run(run())
    assert events == ["open", "close"]
    assert [message["type"] for message in sent] == ["lifespan.startup.complete", "lifespan.shutdown.complete"]


def test_shutdown_failure_hides_provider_details_and_closes_route_gate() -> None:
    @contextmanager
    def resources(settings: Any) -> Any:
        yield None
        raise RuntimeError("private-cleanup-detail")

    host = SavedHost(config(), resources=resources, compose=lambda *args: Starlette())

    async def run() -> None:
        async with host.lifecycle.router.lifespan_context(host.lifecycle):
            pass

    with pytest.raises(SavedHostStartupError) as failure:
        asyncio.run(run())
    assert "private" not in str(failure.value)
    assert asyncio.run(request(host))[0]["status"] == 503
