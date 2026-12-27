"""Temps investi dans un projet, en heures, saisi par une personne (ADR 0015)."""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from boussole.core.models import TimeEntry
from boussole.platform.guardrails.gate import ActionGate
from boussole.platform.guardrails.policy import ActionRequest, Approval

ACTION = "log_time"
AGENT = "domain.schedule"
NOTE_MAX = 200
HOURS_MAX = Decimal(10_000)


class TimeRefusedError(PermissionError):
    """La personne n'a pas le droit de saisir du temps."""


@dataclass(frozen=True)
class TimeLine:
    id: uuid.UUID
    project_id: uuid.UUID
    spent_on: date
    hours: Decimal
    note: str


class TimeRepository:
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    def lines(self, project_id: uuid.UUID) -> list[TimeLine]:
        query = select(TimeEntry).where(TimeEntry.project_id == project_id)
        with self._sessions() as session:
            rows = session.scalars(query.order_by(TimeEntry.spent_on.desc(), TimeEntry.created_at))
            return [_line(r) for r in rows]

    def get(self, line_id: uuid.UUID) -> TimeLine:
        with self._sessions() as session:
            row = session.get(TimeEntry, line_id)
            if row is None:
                raise KeyError(line_id)
            return _line(row)

    def add(self, project_id: uuid.UUID, spent_on: date, hours: Decimal, note: str) -> uuid.UUID:
        with self._sessions.begin() as session:
            row = TimeEntry(project_id=project_id, spent_on=spent_on, hours=hours, note=note)
            session.add(row)
            session.flush()
            return row.id

    def remove(self, line_id: uuid.UUID) -> uuid.UUID:
        with self._sessions.begin() as session:
            session.delete(session.get_one(TimeEntry, line_id))
        return line_id


class TimeDesk:
    def __init__(self, time: TimeRepository, gate: ActionGate) -> None:
        self.time = time
        self._gate = gate

    def add(
        self, project_id: uuid.UUID, spent_on: date, hours: Decimal, note: str, by: Approval
    ) -> uuid.UUID:
        note = note.strip()
        if not 0 < hours <= HOURS_MAX:
            raise ValueError("Écris un nombre d'heures, par exemple 2,5.")
        if not note or len(note) > NOTE_MAX:
            raise ValueError(f"Dis à quoi le temps a servi, en {NOTE_MAX} caractères au plus.")
        return self._signed(
            project_id, "add", by, lambda: self.time.add(project_id, spent_on, hours, note)
        )

    def remove(self, line_id: uuid.UUID, by: Approval) -> None:
        project_id = self.time.get(line_id).project_id
        self._signed(project_id, "remove", by, lambda: self.time.remove(line_id))

    def _signed(
        self, project_id: uuid.UUID, step: str, by: Approval, effect: Callable[[], uuid.UUID]
    ) -> uuid.UUID:
        cid = uuid.uuid4()
        request = ActionRequest(ACTION, AGENT, project_id, project_id)
        result = self._gate.act(request, effect, cid, by)
        if not result.executed or result.value is None:
            raise TimeRefusedError(result.decision.reason)
        self._gate.record(
            request, cid, {"time": str(result.value), "step": step, "by": by.approver}
        )
        return result.value


def _line(row: TimeEntry) -> TimeLine:
    return TimeLine(row.id, row.project_id, row.spent_on, row.hours, row.note)
