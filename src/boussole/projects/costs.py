"""Coûts d'un projet, en dollars canadiens : prévu et réel, saisis par une personne (ADR 0014)."""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from boussole.core.models import BudgetLine
from boussole.platform.guardrails.gate import ActionGate
from boussole.platform.guardrails.policy import ActionRequest, Approval

ACTION = "change_budget"
AGENT = "domain.finance"
LABEL_MAX = 120


class CostRefusedError(PermissionError):
    """La personne n'a pas le droit de modifier les coûts."""


@dataclass(frozen=True)
class CostLine:
    id: uuid.UUID
    project_id: uuid.UUID
    label: str
    planned_cad: Decimal
    actual_cad: Decimal

    @property
    def over(self) -> bool:
        return self.actual_cad > self.planned_cad > 0


class CostRepository:
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    def lines(self, project_id: uuid.UUID) -> list[CostLine]:
        query = select(BudgetLine).where(BudgetLine.project_id == project_id)
        with self._sessions() as session:
            rows = session.scalars(query.order_by(BudgetLine.created_at, BudgetLine.category))
            return [_line(r) for r in rows]

    def get(self, line_id: uuid.UUID) -> CostLine:
        with self._sessions() as session:
            row = session.get(BudgetLine, line_id)
            if row is None:
                raise KeyError(line_id)
            return _line(row)

    def add(
        self, project_id: uuid.UUID, label: str, planned: Decimal, actual: Decimal
    ) -> uuid.UUID:
        with self._sessions.begin() as session:
            row = BudgetLine(
                project_id=project_id, category=label, planned_cad=planned, actual_cad=actual
            )
            session.add(row)
            session.flush()
            return row.id

    def update(self, line_id: uuid.UUID, planned: Decimal, actual: Decimal) -> uuid.UUID:
        with self._sessions.begin() as session:
            row = session.get_one(BudgetLine, line_id)
            row.planned_cad, row.actual_cad = planned, actual
        return line_id

    def remove(self, line_id: uuid.UUID) -> uuid.UUID:
        with self._sessions.begin() as session:
            session.delete(session.get_one(BudgetLine, line_id))
        return line_id


class CostDesk:
    def __init__(self, costs: CostRepository, gate: ActionGate) -> None:
        self.costs = costs
        self._gate = gate

    def add(
        self, project_id: uuid.UUID, label: str, planned: Decimal, actual: Decimal, by: Approval
    ) -> uuid.UUID:
        label = label.strip()
        if not label or len(label) > LABEL_MAX:
            raise ValueError(f"Nomme le coût, en {LABEL_MAX} caractères au plus.")
        if not (planned or actual):
            raise ValueError("Écris au moins un montant, prévu ou réel.")
        return self._signed(
            project_id, "add", by, lambda: self.costs.add(project_id, label, planned, actual)
        )

    def update(self, line_id: uuid.UUID, planned: Decimal, actual: Decimal, by: Approval) -> None:
        project_id = self.costs.get(line_id).project_id
        self._signed(project_id, "update", by, lambda: self.costs.update(line_id, planned, actual))

    def remove(self, line_id: uuid.UUID, by: Approval) -> None:
        project_id = self.costs.get(line_id).project_id
        self._signed(project_id, "remove", by, lambda: self.costs.remove(line_id))

    def _signed(
        self, project_id: uuid.UUID, step: str, by: Approval, effect: Callable[[], uuid.UUID]
    ) -> uuid.UUID:
        cid = uuid.uuid4()
        request = ActionRequest(ACTION, AGENT, project_id, project_id)
        result = self._gate.act(request, effect, cid, by)
        if not result.executed or result.value is None:
            raise CostRefusedError(result.decision.reason)
        self._gate.record(
            request, cid, {"cost": str(result.value), "step": step, "by": by.approver}
        )
        return result.value


def _line(row: BudgetLine) -> CostLine:
    return CostLine(row.id, row.project_id, row.category, row.planned_cad, row.actual_cad)
