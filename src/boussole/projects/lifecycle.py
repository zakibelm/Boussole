"""Corriger ou supprimer un projet : signé par une personne et journalisé (ADR 0013)."""

import uuid
from collections.abc import Callable

from boussole.platform.guardrails.gate import ActionGate
from boussole.platform.guardrails.policy import ActionRequest, Approval
from boussole.projects.repository import ProjectRepository

EDIT = "edit_project"
REMOVE = "delete_data"
AGENT = "closing"  # le domaine dont relève la vie du projet, dans le journal d'audit


class ProjectRefusedError(PermissionError):
    """La personne n'a pas le droit de modifier ou de supprimer le projet."""


class ProjectDesk:
    def __init__(self, projects: ProjectRepository, gate: ActionGate) -> None:
        self._projects = projects
        self._gate = gate

    def edit(self, project_id: uuid.UUID, name: str, description: str, by: Approval) -> None:
        self._signed(
            EDIT, project_id, by, lambda: self._projects.edit(project_id, name, description)
        )

    def remove(self, project_id: uuid.UUID, typed_name: str, by: Approval) -> None:
        """Le nom retapé évite de supprimer le mauvais projet."""
        if typed_name.strip() != self._projects.get(project_id).name:
            raise ValueError("Pour supprimer, écris le nom exact du projet.")
        self._signed(REMOVE, project_id, by, lambda: self._projects.remove(project_id, by.approver))

    def _signed(
        self, action: str, project_id: uuid.UUID, by: Approval, effect: Callable[[], None]
    ) -> None:
        cid = uuid.uuid4()
        request = ActionRequest(action, AGENT, project_id, project_id)
        result = self._gate.act(request, effect, cid, by)
        if not result.executed:
            raise ProjectRefusedError(result.decision.reason)
        self._gate.record(request, cid, {"project": str(project_id), "by": by.approver})
