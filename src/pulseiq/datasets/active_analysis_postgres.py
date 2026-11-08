"""Request-role context reads; no worker-role bypass of tenant RLS."""

from pulseiq.identity import AuthenticatedActor
from pulseiq.postgres import DatabaseScope, PostgresRequestRepository

from .activation_service import ActivationScope
from .active_analysis import ActiveAnalysisError
from .validation import ValidationContext
from .validation_postgres import read_validation_context


class PostgresAnalysisContextReader(PostgresRequestRepository):
    def get_context(
        self, actor: AuthenticatedActor, scope: ActivationScope, *, dataset_version_id: str, mapping_version_id: str
    ) -> ValidationContext | None:
        if DatabaseScope(actor.actor_id, scope.organization_id, scope.workspace_id) != self._scope:
            raise ActiveAnalysisError("analysis_scope_conflict")
        with self._transaction() as connection:
            context = read_validation_context(
                connection,
                dataset_version_id=dataset_version_id,
                mapping_version_id=mapping_version_id,
                organization_id=scope.organization_id,
                workspace_id=scope.workspace_id,
            )
        if context is not None and context.mapping.dataset_id != scope.dataset_id:
            raise ActiveAnalysisError("analysis_scope_conflict")
        return context
