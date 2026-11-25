"""Explicit optional saving commands; browser data never bypasses quarantine."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from .datasets.mapping import ConfirmSchemaMapping
from .datasets.upload_contracts import BeginDatasetUpload, CompleteDatasetUpload
from .identity import AuthenticatedActor


@dataclass(frozen=True, slots=True)
class IntakeScope:
    organization_id: str
    workspace_id: str


class IntakeError(ValueError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__("Saved intake could not be completed.")


class IntakeOperations(Protocol):
    def check_access(self, actor: AuthenticatedActor, scope: IntakeScope) -> None: ...
    def begin(self, command: BeginDatasetUpload) -> dict[str, Any]: ...
    def complete(self, command: CompleteDatasetUpload) -> dict[str, Any]: ...
    def confirm(self, command: ConfirmSchemaMapping) -> dict[str, Any]: ...
    def status(self, actor: AuthenticatedActor, scope: IntakeScope, version_id: str | None) -> dict[str, Any]: ...
