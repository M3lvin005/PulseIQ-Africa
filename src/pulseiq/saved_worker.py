"""Bounded isolated scan/validation worker; run under an external hard deadline.

Each job has a five-minute durable lease. A supervisor must terminate each worker
invocation within four minutes; a killed job recovers through the existing lease.
Socket timeouts are per operation, not a whole-job deadline. No daemon, scanner,
database schema, role, provider credential or web session is created here.
The current storage adapters request AES256; KMS-only bucket policies are unsupported.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import socket
import sys
from collections.abc import Callable, Iterator, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import boto3
from botocore.config import Config
from psycopg import Connection
from psycopg.rows import TupleRow
from psycopg_pool import ConnectionPool

from .datasets.artifacts_postgres import PostgresNormalizedArtifactRepository
from .datasets.malware import ClamdInstreamScanner, SocketConnection
from .datasets.normalization import DatasetNormalizationHandler, DatasetScanPipelineHandler
from .datasets.s3_normalization import S3DatasetNormalizationStorage
from .datasets.s3_storage import S3DatasetScanStorage
from .datasets.scanning import DatasetScanHandler
from .datasets.validation import DatasetValidationHandler
from .datasets.validation_postgres import PostgresDatasetValidationRepository
from .jobs import ImportJobClaim, ImportJobRunner, JobExecutionError, PostgresImportJobRepository
from .jobs.ports import ImportJobHandler
from .production_config import ProductionConfigurationError
from .saved_worker_config import SavedWorkerConfig, load_saved_worker_config

Pool = ConnectionPool[Connection[TupleRow]]


class SavedWorkerError(RuntimeError):
    def __init__(self) -> None:
        super().__init__("The saved-data worker could not complete safely. Check service health and job history.")


class _SafePoolLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg, record.args = "Saved-data worker database pool status changed.", ()
        record.exc_info = record.exc_text = record.stack_info = None
        return True


def verify_worker_role(pool: Pool) -> None:
    """Require the actual isolated worker login, safe privileges and RLS/grants."""
    with pool.connection() as connection:
        row = connection.execute(
            """SELECT current_user,session_user,rolsuper,rolbypassrls,rolcreatedb,rolcreaterole,
               rolinherit,rolreplication,
               EXISTS(SELECT 1 FROM pg_auth_members WHERE member=r.oid),
               EXISTS(SELECT 1 FROM pg_namespace WHERE nspowner=r.oid),
               EXISTS(SELECT 1 FROM pg_class WHERE relowner=r.oid)
               FROM pg_roles r WHERE rolname=current_user"""
        ).fetchone()
        if row is None or row[:2] != ("pulseiq_worker", "pulseiq_worker") or any(row[2:]):
            raise SavedWorkerError()
        required = {
            "import_jobs",
            "dataset_versions",
            "dataset_artifacts",
            "schema_mapping_versions",
            "validation_runs",
        }
        rows = connection.execute(
            """SELECT c.relname,c.relrowsecurity,c.relforcerowsecurity,
               has_schema_privilege(current_user,n.oid,'USAGE'),
               has_table_privilege(current_user,c.oid,'SELECT'),
               has_table_privilege(current_user,c.oid,'INSERT'),
               CASE WHEN c.relname='dataset_versions' THEN
                 has_column_privilege(current_user,c.oid,'status','UPDATE') AND
                 has_column_privilege(current_user,c.oid,'revision','UPDATE') AND
                 has_column_privilege(current_user,c.oid,'failure_code','UPDATE')
               ELSE has_table_privilege(current_user,c.oid,'UPDATE') END
               FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
               WHERE n.nspname='pulseiq' AND c.relkind='r' AND c.relname=ANY(%s)""",
            (list(required),),
        ).fetchall()
        if {item[0] for item in rows} != required:
            raise SavedWorkerError()
        for table, rls, forced, usage, select, insert, update in rows:
            if (
                not all((rls, forced, usage, select))
                or (table in {"import_jobs", "dataset_versions"} and not update)
                or (table in {"dataset_artifacts", "validation_runs"} and not insert)
            ):
                raise SavedWorkerError()


def clamd_socket_factory(path: str) -> Callable[[], SocketConnection]:
    def connect() -> SocketConnection:
        connection: socket.socket | None = None
        try:
            if not hasattr(socket, "AF_UNIX"):
                raise OSError("Local scanner sockets are unavailable on this host.")
            connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            connection.settimeout(5)
            connection.connect(path)
            return connection
        except OSError:
            if connection is not None:
                connection.close()
            raise

    return connect


class _JobRouter:
    def __init__(self, handlers: dict[str, ImportJobHandler]) -> None:
        self._handlers = handlers

    def execute(self, claim: ImportJobClaim) -> None:
        handler = self._handlers.get(claim.job_type)
        if handler is None:
            raise JobExecutionError("unsupported_job_type", retryable=False)
        handler.execute(claim)


@dataclass(frozen=True, slots=True)
class SavedWorkerRuntime:
    pool: Pool = field(repr=False)
    runner: ImportJobRunner = field(repr=False)


@contextmanager
def open_saved_worker(
    config: SavedWorkerConfig,
    *,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    object_client_factory: Callable[[SavedWorkerConfig], Any] | None = None,
) -> Iterator[SavedWorkerRuntime]:
    try:
        with ExitStack() as cleanup:
            logger, safe_logs = logging.getLogger("psycopg.pool"), _SafePoolLogFilter()
            logger.addFilter(safe_logs)
            cleanup.callback(logger.removeFilter, safe_logs)
            pool: Pool = ConnectionPool(
                config.database_url,
                min_size=1,
                max_size=2,
                open=False,
                timeout=5,
                max_waiting=4,
                kwargs={"connect_timeout": 5, "options": "-c statement_timeout=5000 -c lock_timeout=5000"},
            )
            cleanup.callback(pool.close, timeout=5)
            pool.open()
            pool.wait(timeout=10)
            verify_worker_role(pool)
            s3 = (
                object_client_factory(config)
                if object_client_factory
                else boto3.Session().client(
                    "s3",
                    region_name=config.aws_region,
                    verify=True,
                    config=Config(
                        connect_timeout=5,
                        read_timeout=5,
                        max_pool_connections=4,
                        proxies={},
                        retries={"mode": "standard", "total_max_attempts": 2},
                        ignore_configured_endpoint_urls=True,
                    ),
                )
            )
            cleanup.callback(s3.close)
            scan_storage = S3DatasetScanStorage(
                s3,
                quarantine_bucket=config.quarantine_bucket,
                originals_bucket=config.originals_bucket,
                expected_bucket_owner=config.expected_bucket_owner,
            )
            normalized_storage = S3DatasetNormalizationStorage(
                s3,
                originals_bucket=config.originals_bucket,
                normalized_bucket=config.normalized_bucket,
                expected_bucket_owner=config.expected_bucket_owner,
                maximum_parquet_bytes=32 * 1024 * 1024,
            )
            scanner = ClamdInstreamScanner(clamd_socket_factory(config.clamd_socket), maximum_bytes=10 * 1024 * 1024)
            router = _JobRouter(
                {
                    "dataset.scan": DatasetScanPipelineHandler(
                        DatasetScanHandler(scan_storage, scanner),
                        DatasetNormalizationHandler(
                            normalized_storage, PostgresNormalizedArtifactRepository(pool), clock=clock
                        ),
                    ),
                    "dataset.validate": DatasetValidationHandler(
                        normalized_storage,
                        PostgresDatasetValidationRepository(pool),
                        clock=clock,
                    ),
                }
            )
            repository = PostgresImportJobRepository(pool, execution_token_factory=lambda: str(uuid4()))
            yield SavedWorkerRuntime(pool, ImportJobRunner(repository, router, clock=clock))
    except Exception:
        raise SavedWorkerError() from None


def candidate_jobs(pool: Pool, *, at: datetime, limit: int = 1) -> tuple[str, ...]:
    if type(limit) is not int or not 1 <= limit <= 10 or at.tzinfo is None:
        raise ValueError("Select a bounded worker batch with an aware clock.")
    # This transaction ends before object/scanner I/O. The existing runner claims
    # each UUID with a token; competing pollers may safely see not_claimed.
    with pool.connection() as connection:
        rows = connection.execute(
            """SELECT job_id::text FROM pulseiq.import_jobs
               WHERE job_type IN ('dataset.scan','dataset.validate') AND available_at<=%s
                 AND ((status IN ('queued','retry_queued') AND attempts<5)
                    OR (status='running' AND leased_until<=%s))
               ORDER BY available_at,created_at,job_id LIMIT %s""",
            (at, at, limit),
        ).fetchall()
    return tuple(str(UUID(row[0])) for row in rows)


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PulseIQ isolated worker; external hard timeout required")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check-config")
    once = commands.add_parser("run-once", help="Select due jobs; supervise each process under a hard deadline")
    once.add_argument("--limit", type=int, default=1)
    single = commands.add_parser("run-job", help="Run one canonical job UUID under a four-minute supervisor timeout")
    single.add_argument("job_id")
    options = parser.parse_args(arguments)
    if options.command == "run-once" and not 1 <= options.limit <= 10:
        parser.error("Worker limit must be between 1 and 10.")
    if options.command == "run-job":
        try:
            if str(UUID(options.job_id)) != options.job_id:
                raise ValueError
        except ValueError:
            parser.error("Select a canonical job UUID.")
    try:
        config = load_saved_worker_config(os.environ)
        if options.command == "check-config":
            print("Worker configuration is structurally valid; scanner, storage and supervisor are not verified.")
            return 0
        with open_saved_worker(config) as runtime:
            jobs = (
                (options.job_id,)
                if options.command == "run-job"
                else candidate_jobs(
                    runtime.pool,
                    at=datetime.now(UTC),
                    limit=options.limit,
                )
            )
            results = [asdict(runtime.runner.run(job)) for job in jobs]
            print(json.dumps({"jobs": results}, sort_keys=True))
        return 0
    except ProductionConfigurationError as error:
        print(str(error), file=sys.stderr)
    except Exception:
        print(str(SavedWorkerError()), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
