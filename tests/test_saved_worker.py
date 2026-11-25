"""Isolated worker startup, classified scan failure and bounded job selection."""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from pulseiq import saved_worker as worker
from pulseiq.datasets.malware import ClamdInstreamScanner
from pulseiq.datasets.scanning import DatasetScanHandler
from pulseiq.jobs import ImportJobClaim, ImportJobRunner, JobExecutionError, JobRunReport
from pulseiq.production_config import ProductionConfigurationError
from pulseiq.saved_worker_config import load_saved_worker_config


def environment():
    return {
        "PULSEIQ_ENVIRONMENT": "production",
        "PULSEIQ_WORKER_DATABASE_URL": "postgresql://pulseiq_worker@db.internal/pulseiq?sslmode=verify-full",
        "PULSEIQ_QUARANTINE_BUCKET": "pulseiq-quarantine",
        "PULSEIQ_ORIGINALS_BUCKET": "pulseiq-originals",
        "PULSEIQ_NORMALIZED_BUCKET": "pulseiq-normalized",
        "PULSEIQ_AWS_REGION": "eu-west-1",
        "PULSEIQ_EXPECTED_BUCKET_OWNER": "123456789012",
        "PULSEIQ_CLAMD_SOCKET": str(Path(Path.cwd().anchor) / "pulseiq-clamd.sock"),
    }


def test_worker_needs_no_web_or_provider_keys_and_repr_has_no_dsn():
    config = load_saved_worker_config(environment())
    assert config.aws_region == "eu-west-1" and "postgresql" not in repr(config)
    assert "database_url" not in repr(config)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("PULSEIQ_ENVIRONMENT", "development"),
        ("PULSEIQ_WORKER_DATABASE_URL", "postgresql://pulseiq_app@db.internal/pulseiq?sslmode=verify-full"),
        ("PULSEIQ_WORKER_DATABASE_URL", "postgresql://pulseiq_worker@db.internal/pulseiq?sslmode=require"),
        (
            "PULSEIQ_WORKER_DATABASE_URL",
            "postgresql://pulseiq_worker@db.internal/pulseiq?sslmode=verify-full&options=x",
        ),
        ("PULSEIQ_ORIGINALS_BUCKET", ""),
        ("PULSEIQ_QUARANTINE_BUCKET", "Wrong/Bucket"),
        ("PULSEIQ_AWS_REGION", "unknown"),
        ("PULSEIQ_EXPECTED_BUCKET_OWNER", "123"),
        ("PULSEIQ_CLAMD_SOCKET", "relative.sock"),
        ("PULSEIQ_CLAMD_SOCKET", "\x00bad"),
        ("PULSEIQ_CLAMD_SOCKET", "x" * 101),
    ],
)
def test_invalid_worker_settings_fail_by_field_name_only(name, value):
    values = environment()
    values[name] = value
    with pytest.raises(ProductionConfigurationError) as failure:
        load_saved_worker_config(values)
    assert name in failure.value.invalid_fields and "postgresql" not in str(failure.value)


def test_clamd_connect_failure_closes_socket_and_sets_timeout_first(monkeypatch):
    events = []

    class Socket:
        def settimeout(self, seconds):
            events.append(("timeout", seconds))

        def connect(self, path):
            events.append(("connect", path))
            raise OSError("unavailable scanner")

        def close(self):
            events.append(("close",))

    monkeypatch.setattr(worker.socket, "socket", lambda *args: Socket())
    monkeypatch.setattr(worker.socket, "AF_UNIX", 1, raising=False)
    with pytest.raises(OSError):
        worker.clamd_socket_factory("/run/clamd.sock")()
    assert events == [("timeout", 5), ("connect", "/run/clamd.sock"), ("close",)]


def test_unavailable_scanner_never_marks_job_succeeded_or_promotes_source():
    now = datetime.now(UTC)
    org, workspace, dataset, version = (str(uuid4()) for _ in range(4))
    claim = ImportJobClaim(
        str(uuid4()),
        org,
        workspace,
        version,
        "dataset.scan",
        {
            "dataset_version_id": version,
            "object_key": f"quarantine/{org}/{workspace}/{dataset}/{version}/original.csv",
            "expected_bytes": "1",
            "expected_sha256": "a" * 64,
        },
        1,
        str(uuid4()),
        now + timedelta(minutes=5),
    )
    calls = []

    class Repository:
        def claim_job(self, **kwargs):
            return claim

        def record_failure(self, **kwargs):
            calls.append(kwargs)

        def mark_succeeded(self, **kwargs):
            pytest.fail("Scanner failure must never succeed")

    def unavailable():
        raise OSError("private daemon failure")

    storage = SimpleNamespace(
        read_chunks=lambda key: iter([b"x"]), promote_clean=lambda **kwargs: pytest.fail("No promotion")
    )
    report = ImportJobRunner(
        Repository(),
        DatasetScanHandler(storage, ClamdInstreamScanner(unavailable, maximum_bytes=10)),
        clock=lambda: now,
    ).run(claim.job_id)
    assert report.outcome == "retry_scheduled"
    assert len(calls) == 1 and calls[0]["error_code"] == "scanner_unavailable"
    assert "private" not in str(calls)


def resource_fakes(monkeypatch, *, redis_fail=False, s3_fail=False, pool_fail=False):
    events = []

    class Pool:
        def __init__(self, url, **kwargs):
            assert kwargs["open"] is False and kwargs["max_size"] == 2
            events.append("pool-new")

        def open(self):
            events.append("pool-open")

        def wait(self, **kwargs):
            if pool_fail:
                raise RuntimeError("private-database")

        def close(self, **kwargs):
            events.append("pool-close")

    class S3:
        def close(self):
            events.append("s3-close")

    class Session:
        def client(self, service, **kwargs):
            assert service == "s3" and kwargs["verify"] is True
            assert kwargs["config"].proxies == {} and kwargs["config"].ignore_configured_endpoint_urls
            assert kwargs["config"].retries["total_max_attempts"] == 2
            if s3_fail:
                raise RuntimeError("private-storage-credential")
            return S3()

    monkeypatch.setattr(worker, "ConnectionPool", Pool)
    monkeypatch.setattr(worker, "verify_worker_role", lambda pool: events.append("verified"))
    monkeypatch.setattr(worker.boto3, "Session", Session)
    return events


def test_worker_full_resource_lifetime_closes_clients_and_removes_safe_log_filter(monkeypatch):
    events = resource_fakes(monkeypatch)
    logger = worker.logging.getLogger("psycopg.pool")
    before = tuple(logger.filters)
    with worker.open_saved_worker(load_saved_worker_config(environment())) as runtime:
        assert runtime.runner is not None and "s3-close" not in events
    assert events == ["pool-new", "pool-open", "verified", "s3-close", "pool-close"]
    assert tuple(logger.filters) == before


@pytest.mark.parametrize("failure", ["s3_fail", "pool_fail"])
def test_partial_startup_cleans_pool_and_hides_secrets(monkeypatch, failure):
    events = resource_fakes(monkeypatch, **{failure: True})
    with (
        pytest.raises(worker.SavedWorkerError) as error,
        worker.open_saved_worker(load_saved_worker_config(environment())),
    ):
        pytest.fail("Must not yield")
    assert events[-1] == "pool-close" and "private" not in str(error.value)
    assert error.value.__suppress_context__


def test_job_router_never_executes_unknown_handlers():
    with pytest.raises(JobExecutionError) as error:
        worker._JobRouter({}).execute(SimpleNamespace(job_type="unknown"))
    assert error.value.code == "unsupported_job_type" and not error.value.retryable


def test_candidate_selection_transaction_ends_before_runner_work():
    identifier, events = str(uuid4()), []

    class Pool:
        @contextmanager
        def connection(self):
            events.append("open")
            yield self
            events.append("close")

        def execute(self, sql, parameters):
            assert "leased_until<=%s" in sql and "attempts<5" in sql
            assert parameters[-1] == 1
            return self

        def fetchall(self):
            return [(identifier,)]

    assert worker.candidate_jobs(Pool(), at=datetime.now(UTC)) == (identifier,)
    assert events == ["open", "close"]
    with pytest.raises(ValueError):
        worker.candidate_jobs(Pool(), at=datetime.now(UTC), limit=11)


def test_cli_check_config_and_unknown_failure_are_secret_safe(monkeypatch, capsys):
    monkeypatch.setattr(worker.os, "environ", environment())
    assert worker.main(["check-config"]) == 0
    assert "not verified" in capsys.readouterr().out

    @contextmanager
    def broken(config):
        raise RuntimeError("private-provider-credential")
        yield

    monkeypatch.setattr(worker, "open_saved_worker", broken)
    assert worker.main(["run-once"]) == 1
    assert "private" not in capsys.readouterr().err
    monkeypatch.setattr(worker.os, "environ", {})
    assert worker.main(["check-config"]) == 1


def test_cli_one_job_and_default_batch_use_only_durable_job_ids(monkeypatch, capsys):
    identifier, calls = str(uuid4()), []
    monkeypatch.setattr(worker.os, "environ", environment())

    class Runner:
        def run(self, job):
            calls.append(job)
            return JobRunReport(job, "not_claimed")

    @contextmanager
    def runtime(config):
        yield SimpleNamespace(pool="pool", runner=Runner())

    monkeypatch.setattr(worker, "open_saved_worker", runtime)
    monkeypatch.setattr(worker, "candidate_jobs", lambda pool, **kwargs: (identifier,) if kwargs["limit"] == 1 else ())
    assert worker.main(["run-once"]) == 0 and calls == [identifier]
    assert worker.main(["run-job", identifier]) == 0 and calls == [identifier, identifier]
    assert "not_claimed" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        worker.main(["run-job", "bad"])
    with pytest.raises(SystemExit):
        worker.main(["run-once", "--limit", "50"])


def test_unsupported_local_socket_platform_fails_without_network(monkeypatch):
    monkeypatch.delattr(worker.socket, "AF_UNIX", raising=False)
    with pytest.raises(OSError, match="unavailable"):
        worker.clamd_socket_factory("/run/clamd.sock")()


@pytest.mark.parametrize("problem", ["owner", "privilege", "missing_table", "no_forced_rls", "missing_update"])
def test_runtime_role_guard_rejects_unsafe_actual_roles_and_schema(problem):
    role = ("pulseiq_worker", "pulseiq_worker", *([False] * 9))
    tables = [
        (name, True, True, True, True, True, True)
        for name in (
            "import_jobs",
            "dataset_versions",
            "dataset_artifacts",
            "schema_mapping_versions",
            "validation_runs",
        )
    ]
    if problem == "owner":
        role = ("pulseiq_worker", "database_owner", *([False] * 9))
    elif problem == "privilege":
        role = ("pulseiq_worker", "pulseiq_worker", True, *([False] * 8))
    elif problem == "missing_table":
        tables.pop()
    elif problem == "no_forced_rls":
        tables[0] = ("import_jobs", True, False, True, True, True, True)
    elif problem == "missing_update":
        tables[0] = ("import_jobs", True, True, True, True, True, False)

    class Pool:
        @contextmanager
        def connection(self):
            yield self

        def execute(self, *args):
            return self

        def fetchone(self):
            return role

        def fetchall(self):
            return tables

    with pytest.raises(worker.SavedWorkerError):
        worker.verify_worker_role(Pool())


def test_pool_log_filter_strips_exception_and_arguments():
    record = worker.logging.LogRecord("psycopg.pool", 30, "pool.py", 1, "connection failed %s", ("private-DSN",), None)
    record.exc_text = "private-driver-error"
    assert worker._SafePoolLogFilter().filter(record)
    assert "private" not in record.getMessage() and record.exc_text is None
