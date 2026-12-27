"""Actions à faire et Kanban : chaque écriture est signée par une personne et journalisée
(ADR 0012)."""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from boussole.core.enums import WorkStatus
from boussole.core.models import Project, Task
from boussole.platform.guardrails.gate import ActionGate
from boussole.platform.guardrails.policy import ActionRequest, Approval

ACTION = "edit_task"
AGENT = "domain.schedule"  # le domaine dont relèvent les tâches, dans le journal d'audit
TITLE_MAX = 300
COLUMNS = {
    WorkStatus.TODO: "À faire",
    WorkStatus.IN_PROGRESS: "En cours",
    WorkStatus.WAITING: "En attente",
    WorkStatus.DONE: "Terminé",
}
# Boutons d'une carte : où elle peut aller depuis sa colonne
MOVES: dict[WorkStatus, tuple[tuple[WorkStatus, str], ...]] = {
    WorkStatus.TODO: (
        (WorkStatus.IN_PROGRESS, "Commencer"),
        (WorkStatus.WAITING, "En attente"),
        (WorkStatus.DONE, "Terminer"),
        (WorkStatus.CANCELLED, "Retirer"),
    ),
    WorkStatus.IN_PROGRESS: (
        (WorkStatus.DONE, "Terminer"),
        (WorkStatus.WAITING, "En attente"),
        (WorkStatus.TODO, "Remettre à faire"),
    ),
    WorkStatus.WAITING: (
        (WorkStatus.IN_PROGRESS, "Reprendre"),
        (WorkStatus.DONE, "Terminer"),
    ),
    WorkStatus.DONE: ((WorkStatus.IN_PROGRESS, "Rouvrir"),),
}


class TaskRefusedError(PermissionError):
    """La personne n'a pas le droit de modifier les actions."""


@dataclass(frozen=True)
class TaskView:
    id: uuid.UUID
    project_id: uuid.UUID
    project_name: str
    title: str
    status: WorkStatus
    due_date: date | None
    start_date: date | None = None
    done_date: date | None = None

    @property
    def moves(self) -> tuple[tuple[WorkStatus, str], ...]:
        return MOVES.get(self.status, ())

    @property
    def dated(self) -> bool:
        return any((self.start_date, self.due_date, self.done_date))

    def is_late(self, today: date) -> bool:
        unfinished = self.status not in (WorkStatus.DONE, WorkStatus.CANCELLED)
        return unfinished and self.due_date is not None and self.due_date < today


@dataclass(frozen=True)
class Column:
    status: WorkStatus
    label: str
    tasks: tuple[TaskView, ...]


class TaskRepository:
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    def add(
        self,
        project_id: uuid.UUID,
        title: str,
        due_date: date | None = None,
        status: WorkStatus = WorkStatus.TODO,
    ) -> uuid.UUID:
        with self._sessions.begin() as session:
            task = Task(
                project_id=project_id,
                title=title,
                due_date=due_date,
                status=status,
                created_at=datetime.now(UTC),  # à la microseconde : garde l'ordre de saisie
            )
            session.add(task)
            session.flush()
            return task.id

    def get(self, task_id: uuid.UUID) -> TaskView:
        with self._sessions() as session:
            task = session.get(Task, task_id)
            if task is None:
                raise KeyError(task_id)
            project = session.get_one(Project, task.project_id)
            return _view(task, project.name)

    def move(self, task_id: uuid.UUID, seen: WorkStatus, to: WorkStatus) -> None:
        """`seen` : la colonne affichée quand la personne a cliqué."""
        with self._sessions.begin() as session:
            task = session.get(Task, task_id, with_for_update=True)
            if task is None:
                raise KeyError(task_id)
            if task.status is not seen:
                raise ValueError("Cette action a déjà été déplacée. Voici le tableau à jour.")
            if to not in {status for status, _ in MOVES.get(seen, ())}:
                raise ValueError("Ce déplacement n'est pas possible.")
            task.status = to
            today = date.today()
            if to is WorkStatus.IN_PROGRESS and task.start_date is None:
                task.start_date = today
            task.done_date = today if to is WorkStatus.DONE else None

    def plan(
        self, task_id: uuid.UUID, start: date | None, due: date | None, done: date | None = None
    ) -> uuid.UUID:
        with self._sessions.begin() as session:
            task = session.get_one(Task, task_id)
            task.start_date, task.due_date = start, due
            if done is not None and task.status is WorkStatus.DONE:
                task.done_date = done
        return task_id

    def list(self, project_id: uuid.UUID | None = None) -> list[TaskView]:
        """Les dates les plus proches d'abord, puis l'ordre de saisie."""
        query = select(Task, Project.name).join(Project, Project.id == Task.project_id)
        if project_id is not None:
            query = query.where(Task.project_id == project_id)
        with self._sessions() as session:
            rows = session.execute(query.order_by(Task.created_at)).all()
        views = [_view(task, name) for task, name in rows]
        return sorted(views, key=lambda t: t.due_date or date.max)

    def board(self, project_id: uuid.UUID | None = None) -> tuple[Column, ...]:
        tasks = self.list(project_id)
        return tuple(
            Column(status, label, tuple(t for t in tasks if t.status is status))
            for status, label in COLUMNS.items()
        )


class TaskDesk:
    """Écritures : le journal garde le repère et la colonne, jamais le texte saisi."""

    def __init__(self, tasks: TaskRepository, gate: ActionGate) -> None:
        self.tasks = tasks
        self._gate = gate

    def add(
        self,
        project_id: uuid.UUID,
        title: str,
        by: Approval,
        due_date: date | None = None,
        status: WorkStatus = WorkStatus.TODO,
    ) -> uuid.UUID:
        title = title.strip()
        if not title:
            raise ValueError("Écris l'action à faire.")
        if len(title) > TITLE_MAX:
            raise ValueError(f"Action trop longue : {TITLE_MAX} caractères au plus.")
        return self._signed(
            project_id, by, status, lambda: self.tasks.add(project_id, title, due_date, status)
        )

    def move(self, task_id: uuid.UUID, seen: WorkStatus, to: WorkStatus, by: Approval) -> None:
        def effect() -> uuid.UUID:
            self.tasks.move(task_id, seen, to)
            return task_id

        self._signed(self.tasks.get(task_id).project_id, by, to, effect)

    def plan(
        self,
        task_id: uuid.UUID,
        start: date | None,
        due: date | None,
        by: Approval,
        done: date | None = None,
    ) -> None:
        end = done or due
        if start and end and end < start:
            raise ValueError("La fin doit venir après le début.")
        task = self.tasks.get(task_id)
        self._signed(
            task.project_id, by, task.status, lambda: self.tasks.plan(task_id, start, due, done)
        )

    def _signed(
        self,
        project_id: uuid.UUID,
        by: Approval,
        status: WorkStatus,
        effect: Callable[[], uuid.UUID],
    ) -> uuid.UUID:
        cid = uuid.uuid4()
        request = ActionRequest(ACTION, AGENT, project_id, project_id)
        result = self._gate.act(request, effect, cid, by)
        if not result.executed or result.value is None:
            raise TaskRefusedError(result.decision.reason)
        self._gate.record(
            request, cid, {"task": str(result.value), "status": status.value, "by": by.approver}
        )
        return result.value


def _view(task: Task, project_name: str) -> TaskView:
    return TaskView(
        task.id,
        task.project_id,
        project_name,
        task.title,
        task.status,
        task.due_date,
        task.start_date,
        task.done_date,
    )
