"""Vue d'ensemble : l'état de chaque projet et ce qui n'attend pas (ADR 0011).

Tout est calculé à partir des données; l'état porte toujours sa raison, et une donnée
absente s'affiche « manquant », jamais zéro.
"""

import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum

from boussole.projects.obstacles import ObstacleView
from boussole.projects.repository import Dashboard, ProjectRepository, ProjectView


class Health(StrEnum):
    BLOCKED = "bloqué"
    LATE = "en retard"
    WATCH = "à surveiller"
    MISSING = "données manquantes"
    GOOD = "va bien"


_ORDER = list(Health)


@dataclass(frozen=True)
class ProjectLine:
    project: ProjectView
    board: Dashboard
    health: Health
    reason: str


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
    decisions_pending: int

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
    def without_budget(self) -> int:
        return sum(not line.board.budget_planned_cad for line in self.lines)


def build_overview(projects: ProjectRepository, today: date) -> Overview:
    obstacles = projects.obstacles.active()
    stopped = {o.project_id: o for o in reversed(obstacles) if o.stops_work}
    lines, pending = [], []
    for project in projects.all():
        board = projects.dashboard(project.id, today)
        health, reason = _health(board, stopped.get(project.id))
        lines.append(ProjectLine(project, board, health, reason))
        decision = projects.pending_decision(project.id)
        if decision is not None:
            pending.append(
                UrgentItem(
                    project.name,
                    decision.title,
                    "Valider ou refuser la proposition",
                    None,
                    None,
                    None,
                    f"/projects/{project.id}",
                )
            )
    lines.sort(key=lambda line: _ORDER.index(line.health))
    urgent = [_urgent(o) for o in obstacles if o.urgent] + pending
    return Overview(tuple(lines), tuple(urgent), len(obstacles), len(pending))


def _health(board: Dashboard, stopped: ObstacleView | None) -> tuple[Health, str]:
    """Du plus grave au moins grave; la première règle vraie donne l'état et sa raison."""
    if stopped is not None:
        return Health.BLOCKED, f"{stopped.title}, chez {stopped.holder}"
    late = board.tasks_overdue + board.deliverables_overdue
    if late:
        return Health.LATE, (
            f"{board.tasks_overdue} tâche(s) et {board.deliverables_overdue} livrable(s) en retard"
        )
    watch = _watch(board)
    if watch:
        return Health.WATCH, watch
    missing = _missing(board)
    if missing:
        return Health.MISSING, f"À saisir : {', '.join(missing)}"
    return Health.GOOD, "Aucun retard, obstacle ou risque critique"


def _watch(board: Dashboard) -> str:
    if board.obstacles_open:
        return f"{board.obstacles_open} obstacle(s) en cours"
    if board.top_risks:
        return f"Risque critique : {board.top_risks[0].title}"
    if (board.budget_consumed_pct or 0) > 100:
        return f"Budget dépassé ({board.budget_consumed_pct} %)"
    return ""


def _missing(board: Dashboard) -> list[str]:
    checks = {
        "livrables": board.deliverables_total,
        "tâches": board.tasks_total,
        "budget": board.budget_planned_cad,
    }
    return [name for name, value in checks.items() if not value]


def _urgent(o: ObstacleView) -> UrgentItem:
    needed = f"{o.holder} doit agir" if o.status.value == "open" else f"{o.holder} doit confirmer"
    return UrgentItem(
        o.project_name, o.title, needed, o.days_held, o.needed_by, o.amount_cad, url_of(o.id)
    )


def url_of(obstacle_id: uuid.UUID) -> str:
    return f"/obstacles/{obstacle_id}"
