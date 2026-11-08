"""Durable login transactions on an isolated pre-tenant authentication pool."""

from __future__ import annotations

from datetime import datetime

from psycopg import Connection
from psycopg.rows import TupleRow
from psycopg_pool import ConnectionPool

from .contracts import SessionRecord, SessionStatus
from .oidc import (
    AuthenticationEvent,
    OidcLoginError,
    OidcLoginTransaction,
    OidcTransactionStatus,
    OidcVerifiedIdentity,
)


class PostgresOidcLoginRepository:
    """The host supplies a dedicated pulseiq_auth pool, never the tenant pool.

    Identity bindings are provisioned by an operator, not by this adapter.
    Terminal transactions erase nonce/PKCE secrets; codes/tokens are never stored.
    """

    def __init__(self, pool: ConnectionPool[Connection[TupleRow]]) -> None:
        self._pool = pool

    def save_transaction(self, transaction: OidcLoginTransaction) -> None:
        if transaction.status is not OidcTransactionStatus.PENDING or transaction.revision != 1:
            raise ValueError("Only a fresh login transaction can be saved.")
        with self._pool.connection() as connection, connection.transaction():
            connection.execute(
                """
                INSERT INTO pulseiq.oidc_login_transactions
                    (transaction_id, state_digest, nonce, code_verifier, created_at, expires_at, status, revision)
                VALUES (%s, decode(%s, 'hex'), %s, %s, %s, %s, 'pending', 1)
                """,
                (
                    transaction.transaction_id,
                    transaction.state_digest.removeprefix("sha256:"),
                    transaction.nonce,
                    transaction.code_verifier,
                    transaction.created_at,
                    transaction.expires_at,
                ),
                prepare=True,
            )

    def find_pending(self, *, state_digest: str, active_at: datetime) -> OidcLoginTransaction | None:
        if active_at.tzinfo is None:
            raise ValueError("Login evaluation time must be aware.")
        with self._pool.connection() as connection, connection.transaction():
            row = connection.execute(
                """
                SELECT transaction_id::text, encode(state_digest, 'hex'), nonce, code_verifier,
                       created_at, expires_at, revision
                FROM pulseiq.oidc_login_transactions
                WHERE state_digest = decode(%s, 'hex') AND status = 'pending'
                  AND created_at <= %s AND expires_at > %s
                """,
                (state_digest.removeprefix("sha256:"), active_at, active_at),
                prepare=True,
            ).fetchone()
        if row is None:
            return None
        return OidcLoginTransaction(
            str(row[0]), f"sha256:{row[1]}", str(row[2]), str(row[3]), row[4], row[5], revision=int(row[6])
        )

    def resolve_actor(self, *, issuer: str, subject: str) -> str | None:
        with self._pool.connection() as connection, connection.transaction():
            return self._actor(connection, issuer, subject)

    @staticmethod
    def _actor(connection: Connection[TupleRow], issuer: str, subject: str) -> str | None:
        row = connection.execute(
            "SELECT actor_id::text FROM pulseiq.oidc_identity_bindings WHERE issuer = %s AND subject = %s AND active",
            (issuer, subject),
            prepare=True,
        ).fetchone()
        return str(row[0]) if row is not None else None

    def complete_login(
        self,
        transaction: OidcLoginTransaction,
        session: SessionRecord,
        event: AuthenticationEvent,
        *,
        identity: OidcVerifiedIdentity,
        expected_revision: int,
    ) -> None:
        if (
            transaction.status is not OidcTransactionStatus.CONSUMED
            or session.status is not SessionStatus.ACTIVE
            or session.revision != 1
            or event.transaction_id != transaction.transaction_id
            or event.session_id != session.session_id
            or event.actor_id != session.actor_id
            or event.outcome != "succeeded"
            or event.action != "oidc.login"
            or event.occurred_at != transaction.completed_at
            or session.authenticated_at != transaction.completed_at
        ):
            raise ValueError("Login result does not match its authentication event.")
        with self._pool.connection() as connection, connection.transaction():
            # Repeat exact identity mapping at commit; never trust only a prior lookup.
            if self._actor(connection, identity.issuer, identity.subject) != session.actor_id:
                raise OidcLoginError("identity_not_provisioned")
            self._finish(connection, transaction, expected_revision)
            connection.execute(
                """
                INSERT INTO pulseiq.sessions
                    (session_id, actor_id, authenticated_at, expires_at, status, revision)
                VALUES (%s, %s, %s, %s, 'active', 1)
                """,
                (session.session_id, session.actor_id, session.authenticated_at, session.expires_at),
                prepare=True,
            )
            self._event(connection, event)

    def fail_login(
        self, transaction: OidcLoginTransaction, event: AuthenticationEvent, *, expected_revision: int
    ) -> None:
        if (
            transaction.status is not OidcTransactionStatus.FAILED
            or event.transaction_id != transaction.transaction_id
            or event.outcome != "failed"
            or event.actor_id is not None
            or event.session_id is not None
            or event.action != "oidc.login"
            or event.occurred_at != transaction.completed_at
            or event.reason_code != transaction.failure_code
        ):
            raise ValueError("Failed login does not match its authentication event.")
        with self._pool.connection() as connection, connection.transaction():
            self._finish(connection, transaction, expected_revision)
            self._event(connection, event)

    @staticmethod
    def _finish(connection: Connection[TupleRow], transaction: OidcLoginTransaction, expected_revision: int) -> None:
        if transaction.revision != expected_revision + 1:
            raise ValueError("Login transition revision is invalid.")
        result = connection.execute(
            """
            UPDATE pulseiq.oidc_login_transactions
            SET status = %s, revision = %s, completed_at = %s, failure_code = %s,
                nonce = NULL, code_verifier = NULL
            WHERE transaction_id = %s AND state_digest = decode(%s, 'hex')
              AND status = 'pending' AND revision = %s AND created_at = %s AND expires_at = %s
              AND nonce = %s AND code_verifier = %s AND %s BETWEEN created_at AND expires_at
            """,
            (
                transaction.status.value,
                transaction.revision,
                transaction.completed_at,
                transaction.failure_code,
                transaction.transaction_id,
                transaction.state_digest.removeprefix("sha256:"),
                expected_revision,
                transaction.created_at,
                transaction.expires_at,
                transaction.nonce,
                transaction.code_verifier,
                transaction.completed_at,
            ),
            prepare=True,
        )
        if result.rowcount != 1:
            raise OidcLoginError("login_transaction_changed")

    @staticmethod
    def _event(connection: Connection[TupleRow], event: AuthenticationEvent) -> None:
        connection.execute(
            """
            INSERT INTO pulseiq.authentication_events
                (event_id, occurred_at, action, outcome, reason_code, request_id, transaction_id, actor_id, session_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                event.event_id,
                event.occurred_at,
                event.action,
                event.outcome,
                event.reason_code,
                event.request_id,
                event.transaction_id,
                event.actor_id,
                event.session_id,
            ),
            prepare=True,
        )
