"""Optional retained portal host; owns bounded resources and fails closed."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from contextlib import ExitStack, asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import anyio
import boto3
from botocore.config import Config
from psycopg import Connection
from psycopg.rows import TupleRow
from psycopg_pool import ConnectionPool
from redis import Redis
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.responses import HTMLResponse, JSONResponse
from starlette.types import Receive, Scope, Send

from pulseiq.activation_api import create_activation_application, postgres_activation_services
from pulseiq.auth_api import LoginBrowserBinding, create_auth_application
from pulseiq.case_api import create_case_application, postgres_case_services
from pulseiq.datasets.s3_normalization import S3DatasetNormalizationStorage
from pulseiq.http_security import HttpSecurityPolicy, create_csp_nonce, security_headers
from pulseiq.identity import BrowserSessionCodec, OidcLoginService
from pulseiq.identity.oidc_postgres import PostgresOidcLoginRepository
from pulseiq.identity.oidc_verifier import OidcHttpsTransport, Rs256OidcTokenVerifier
from pulseiq.portal import create_portal_application
from pulseiq.production_config import SavedHostConfig
from pulseiq.quality_api import EvidenceCursorCodec, create_quality_application, postgres_quality_services
from pulseiq.rate_limit import RateLimitService, RedisRateLimitStore
from pulseiq.saved_outcome_api import create_saved_outcome_application, postgres_outcome_services
from pulseiq.workspace_api import create_workspace_application, postgres_workspace_services

Pool = ConnectionPool[Connection[TupleRow]]


class _SafePoolLogFilter(logging.Filter):
    """Pool retries happen on worker threads before our outer safe exception."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = "Saved workspace database pool status changed."
        record.args = ()
        record.exc_info = None
        record.exc_text = None
        record.stack_info = None
        return True


class SavedHostStartupError(RuntimeError):
    def __init__(self) -> None:
        super().__init__("Saved workspace service could not start safely.")


@dataclass(frozen=True, slots=True)
class SavedHostResources:
    tenant_pool: Pool = field(repr=False)
    auth_pool: Pool = field(repr=False)
    redis: Any = field(repr=False)
    storage: S3DatasetNormalizationStorage | None = field(default=None, repr=False)


def verify_runtime_role(pool: Pool, expected: str) -> None:
    """Read-only verification; never assume configured usernames imply safe roles."""
    with pool.connection() as connection:
        role = connection.execute(
            """SELECT current_user, session_user, rolsuper, rolbypassrls,
                      rolcreatedb, rolcreaterole, rolinherit, rolreplication,
                      EXISTS(SELECT 1 FROM pg_auth_members WHERE member = r.oid),
                      EXISTS(SELECT 1 FROM pg_namespace WHERE nspowner = r.oid),
                      EXISTS(SELECT 1 FROM pg_class WHERE relowner = r.oid)
                 FROM pg_roles r WHERE rolname = current_user"""
        ).fetchone()
        if role is None or role[:2] != (expected, expected) or any(role[2:]):
            raise SavedHostStartupError()
        required = (
            ("oidc_identity_bindings", "oidc_login_transactions", "authentication_events", "sessions")
            if expected == "pulseiq_auth"
            else ("workspaces", "memberships", "sessions", "dataset_activations", "dataset_active_pointers")
        )
        rows = connection.execute(
            """SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity,
                      has_schema_privilege(current_user, n.oid, 'USAGE'),
                      has_table_privilege(current_user, c.oid,
                        CASE WHEN c.relname = 'authentication_events' THEN 'INSERT' ELSE 'SELECT' END)
                 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'pulseiq' AND c.relname = ANY(%s)
                  AND c.relkind = 'r'""",
            (list(required),),
        ).fetchall()
        if {row[0] for row in rows} != set(required) or any(not all(row[1:]) for row in rows):
            raise SavedHostStartupError()


@contextmanager
def open_saved_host_resources(config: SavedHostConfig) -> Iterator[SavedHostResources]:
    """Dedicated pools, bounded readiness and cleanup even on partial startup."""
    try:
        with ExitStack() as cleanup:
            pool_logger = logging.getLogger("psycopg.pool")
            safe_logs = _SafePoolLogFilter()
            pool_logger.addFilter(safe_logs)
            cleanup.callback(pool_logger.removeFilter, safe_logs)
            pools: list[Pool] = []
            for url, size, role in (
                (config.security.database_url, 4, "pulseiq_app"),
                (config.auth_database_url, 2, "pulseiq_auth"),
            ):
                pool: Pool = ConnectionPool(
                    url,
                    min_size=1,
                    max_size=size,
                    open=False,
                    timeout=5,
                    max_waiting=32,
                    kwargs={"connect_timeout": 5, "options": "-c statement_timeout=5000"},
                )
                cleanup.callback(pool.close, timeout=5)
                pool.open()
                pool.wait(timeout=10)
                verify_runtime_role(pool, role)
                pools.append(pool)
            client = Redis.from_url(
                config.security.redis_url,
                socket_timeout=5,
                socket_connect_timeout=5,
                max_connections=8,
                decode_responses=False,
            )
            cleanup.callback(client.close)
            if client.ping() is not True:
                raise SavedHostStartupError()
            s3 = boto3.Session().client(
                "s3",
                region_name=config.aws_region,
                config=Config(
                    connect_timeout=5,
                    read_timeout=5,
                    max_pool_connections=8,
                    retries={"mode": "standard", "total_max_attempts": 2},
                    ignore_configured_endpoint_urls=True,
                    proxies={},
                ),
            )
            cleanup.callback(s3.close)
            storage = S3DatasetNormalizationStorage(
                s3,
                originals_bucket=config.security.quarantine_bucket,
                normalized_bucket=config.normalized_bucket,
                expected_bucket_owner=config.expected_bucket_owner,
                maximum_parquet_bytes=32 * 1024 * 1024,
            )
            yield SavedHostResources(pools[0], pools[1], client, storage)
    except Exception:
        raise SavedHostStartupError() from None


def compose_saved_portal(
    config: SavedHostConfig, resources: SavedHostResources, clock: Callable[[], datetime]
) -> Starlette:
    security_config = config.security
    sessions = BrowserSessionCodec(
        security_config.browser_session_key(), policy=security_config.browser_session_policy()
    )
    security = HttpSecurityPolicy(security_config.app_origin, security_config.allowed_origins)
    limits = RateLimitService(
        RedisRateLimitStore(resources.redis), subject_pepper=security_config.rate_limit_pepper, clock=clock
    )
    cursors = EvidenceCursorCodec(config.cursor_signing_key, clock=clock)
    provider = security_config.oidc_provider_policy()
    login = OidcLoginService(
        provider,
        PostgresOidcLoginRepository(resources.auth_pool),
        Rs256OidcTokenVerifier(
            provider,
            OidcHttpsTransport(provider),
            mfa_amr_values=config.mfa_amr_values,
            client_secret=config.oidc_client_secret,
        ),
        sessions,
        clock=clock,
    )
    shared: dict[str, Any] = {"sessions": sessions, "limits": limits, "security": security, "clock": clock}
    return create_portal_application(
        auth=create_auth_application(
            login=login,
            provider=provider,
            binding=LoginBrowserBinding(config.login_binding_key),
            limits=limits,
            security=security,
            clock=clock,
        ),
        workspaces=create_workspace_application(
            services=postgres_workspace_services(resources.tenant_pool, clock=clock),
            cursors=cursors,
            cases_enabled=True,
            activation_enabled=True,
            **shared,
        ),
        quality=create_quality_application(
            services=postgres_quality_services(resources.tenant_pool, clock=clock),
            cursors=cursors,
            cases_enabled=True,
            **shared,
        ),
        cases=create_case_application(
            services=postgres_case_services(resources.tenant_pool, clock=clock),
            cursors=cursors,
            outcomes_enabled=resources.storage is not None,
            **shared,
        ),
        outcomes=(
            create_saved_outcome_application(
                services=postgres_outcome_services(resources.tenant_pool, storage=resources.storage, clock=clock),
                **shared,
            )
            if resources.storage is not None
            else None
        ),
        activation=create_activation_application(
            services=postgres_activation_services(resources.tenant_pool, clock=clock), **shared
        ),
    )


class SavedHost:
    """ASGI boundary exposes no protected route until all dependencies are ready."""

    def __init__(
        self,
        config: SavedHostConfig,
        *,
        resources: Any = open_saved_host_resources,
        compose: Callable[
            [SavedHostConfig, SavedHostResources, Callable[[], datetime]], Starlette
        ] = compose_saved_portal,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._portal: Starlette | None = None
        self._security = HttpSecurityPolicy(config.security.app_origin, config.security.allowed_origins)
        self._host = urlsplit(config.security.app_origin).netloc.encode("ascii")

        @asynccontextmanager
        async def lifespan(app: Starlette) -> Any:
            manager = resources(config)
            opened = False
            try:
                bound = await run_in_threadpool(manager.__enter__)
                opened = True
                self._portal = await run_in_threadpool(compose, config, bound, clock)
                yield
            except Exception:
                raise SavedHostStartupError() from None
            finally:
                self._portal = None
                if opened:
                    try:
                        with anyio.CancelScope(shield=True):
                            await run_in_threadpool(manager.__exit__, None, None, None)
                    except Exception:
                        raise SavedHostStartupError() from None

        self.lifecycle = Starlette(debug=False, lifespan=lifespan)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self.lifecycle(scope, receive, send)
        elif scope["type"] == "http" and [v.lower() for k, v in scope.get("headers", []) if k.lower() == b"host"] != [
            self._host
        ]:
            await JSONResponse(
                {"error": "invalid_host"}, 400, headers=security_headers(self._security, csp_nonce=create_csp_nonce())
            )(scope, receive, send)
        elif scope["type"] == "http" and scope.get("path") in {"/health/live", "/health/ready"}:
            ready = scope["path"] == "/health/live" or self._portal is not None
            await JSONResponse(
                {"status": "ok" if ready else "unavailable"},
                200 if ready else 503,
                headers=security_headers(self._security, csp_nonce=create_csp_nonce()),
            )(scope, receive, send)
        elif self._portal is None:
            if scope["type"] == "http":
                await JSONResponse(
                    {"error": "saved_service_unavailable"},
                    503,
                    headers=security_headers(self._security, csp_nonce=create_csp_nonce()),
                )(scope, receive, send)
            elif scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1013})
        elif scope["type"] == "http" and scope.get("path") == "/saved":
            await HTMLResponse(
                '<!doctype html><html lang="en"><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width, initial-scale=1">'
                "<title>Saved workspaces · PulseIQ Africa</title><main><h1>Saved workspaces</h1>"
                "<p>Sign in to return to your provisioned workspace.</p>"
                "<p>Signing in does not transfer or save data from a temporary session. "
                "Saving requires a separate explicit action.</p>"
                '<form method="post" action="/auth/login"><button type="submit">'
                "Continue to secure sign-in</button></form></main></html>",
                headers=security_headers(self._security, csp_nonce=create_csp_nonce()),
            )(scope, receive, send)
        else:
            await self._portal(scope, receive, send)


def create_saved_application(config: SavedHostConfig) -> SavedHost:
    return SavedHost(config)
