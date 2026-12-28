"""Vue d'ensemble : l'état de chaque projet et ce qui n'attend pas (ADR 0011).

Tout est calculé à partir des données; l'état porte toujours sa raison, et une donnée
absente s'affiche « manquant », jamais zéro.
"""

import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum

from boussole.core.enums import WorkStatus
from boussole.projects.obstacles import ObstacleView
from boussole.projects.repository import Dashboard, ProjectRepository, ProjectView
from boussole.projects.tasks import COLUMNS


class Health(StrEnum):
    BLOCKED = "bloqué"
    LATE = "en retard"
    WATCH = "à surveiller"
    MISSING = "données manquantes"
    RUNNING = "en cours"
    FINISHED = "terminé"


_ORDER = list(Health)


@dataclass(frozen=True)
class ProjectLine:
    project: ProjectView
    board: Dashboard
    health: Health
    reason: str
    next_action: str | None

    @property
    def stage(self) -> WorkStatus:
        """La colonne du projet dans le Kanban, déduite de ses actions."""
        count = self.board.tasks_by_status
        if self.health is Health.FINISHED:
            return WorkStatus.DONE
        moving = count.get(WorkStatus.IN_PROGRESS, 0) or count.get(WorkStatus.TODO, 0)
        if self.health is Health.BLOCKED or (count.get(WorkStatus.WAITING, 0) and not moving):
            return WorkStatus.WAITING
        started = self.board.tasks_kept - count.get(WorkStatus.TODO, 0)
        return WorkStatus.IN_PROGRESS if started else WorkStatus.TODO


@dataclass(frozen=True)
class UrgentItem:
    project_name: str
    title: str
    needed: str  # ce qu'on attend, et de qui
    since_days: int | None
    due: date | None
    amount_cad: Decimal | None
    url: str


@dataclass(frozen=True)
class Overview:
    lines: tuple[ProjectLine, ...]
    urgent: tuple[UrgentItem, ...]
    obstacles_open: int
    actions_open: int

    @property
    def columns(self) -> tuple[tuple[str, tuple[ProjectLine, ...]], ...]:
        return tuple(
            (label, tuple(line for line in self.lines if line.stage is stage))
            for stage, label in COLUMNS.items()
        )

    @property
    def in_trouble(self) -> int:
        return sum(line.health in (Health.BLOCKED, Health.LATE) for line in self.lines)

    @property
    def budget_pct(self) -> int | None:
        """Sur les seuls projets qui ont un budget saisi."""
        planned = sum(line.board.budget_planned_cad for line in self.lines)
        actual = sum(
            line.board.budget_actual_cad for line in self.lines if line.board.budget_planned_cad
        )
        return round(actual / planned * 100) if planned else None

    @property
    def actual_cad(self) -> Decimal:
        return sum((line.board.budget_actual_cad for line in self.lines), Decimal(0))

    @property
    def without_budget(self) -> int:
        return sum(not line.board.budget_planned_cad for line in self.lines)


def build_overview(projects: ProjectRepository, today: date) -> Overview:
    obstacles = projects.obstacles.active()
    stopped = {o.project_id: o for o in reversed(obstacles) if o.stops_work}
    waiting: dict[uuid.UUID, list[str]] = {}
    for column in projects.tasks.board()[:-1]:  # à faire, en cours, puis en attente
        for task in column.tasks:
            waiting.setdefault(task.project_id, []).append(task.title)
    lines = []
    for project in projects.all():
        board = projects.dashboard(project.id, today)
        health, reason = _health(board, stopped.get(project.id))
        action = next(iter(waiting.get(project.id, [])), None)
        lines.append(ProjectLine(project, board, health, reason, action))
    lines.sort(key=lambda x: (_ORDER.index(x.health), -(x.board.progress_pct or 0)))
    urgent = tuple(_urgent(o) for o in obstacles if o.urgent)
    actions_open = sum(len(titles) for titles in waiting.values())
    return Overview(tuple(lines), urgent, len(obstacles), actions_open)


def _health(board: Dashboard, stopped: ObstacleView | None) -> tuple[Health, str]:
    """Du plus grave au moins grave; la première règle vraie donne l'état et sa raison."""
    if stopped is not None:
        return Health.BLOCKED, f"{stopped.title}, chez {stopped.holder}"
    late = board.tasks_overdue + board.deliverables_overdue
    if late:
        return Health.LATE, (
            f"{board.tasks_overdue} action(s) et {board.deliverables_overdue} livrable(s) en retard"
        )
    watch = _watch(board)
    if watch:
        return Health.WATCH, watch
    if not board.tasks_kept:
        return Health.MISSING, "Aucune action saisie"
    if board.progress_pct == 100:
        return Health.FINISHED, "Toutes les actions sont terminées"
    return Health.RUNNING, "Aucun retard ni obstacle signalé"


def _watch(board: Dashboard) -> str:
    if board.obstacles_open:
        return f"{board.obstacles_open} obstacle(s) en cours"
    if board.top_risks:
        return f"Risque critique : {board.top_risks[0].title}"
    if (board.budget_consumed_pct or 0) > 100:
        return f"Budget dépassé ({board.budget_consumed_pct} %)"
    return ""


def _urgent(o: ObstacleView) -> UrgentItem:
    needed = f"{o.holder} doit agir" if o.status.value == "open" else f"{o.holder} doit confirmer"
    return UrgentItem(
        o.project_name, o.title, needed, o.days_held, o.needed_by, o.amount_cad, url_of(o.id)
    )


def url_of(obstacle_id: uuid.UUID) -> str:
    return f"/obstacles/{obstacle_id}"
