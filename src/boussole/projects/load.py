"""Charger de vrais projets, avec leurs actions et leurs obstacles, depuis un fichier JSON.

python -m boussole.projects.load /chemin/projets.json --by zaki [--write]

Sans `--write`, la commande dit seulement ce qu'elle ferait. Relancée, elle n'ajoute que ce
qui manque et ne modifie jamais ce qui est déjà saisi. Le fichier contient des données
réelles : il ne va jamais dans le dépôt.
"""

import argparse
import sys
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from boussole.core.enums import WorkStatus
from boussole.platform.guardrails.policy import Approval
from boussole.projects.assistant import ProjectAssistant
from boussole.projects.obstacles import NewObstacle


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class TaskIn(_Strict):
    title: str = Field(min_length=1, max_length=300)
    status: WorkStatus = WorkStatus.TODO
    start: date | None = None
    due: date | None = None
    done: date | None = None

    @property
    def dated(self) -> bool:
        return any((self.start, self.due, self.done))


class ObstacleIn(_Strict):
    title: str = Field(min_length=1, max_length=300)
    holder: str = Field(min_length=1, max_length=120)
    blocked_person: str = Field(min_length=1, max_length=120)
    stops_work: bool = False
    note: str = ""


class CostIn(_Strict):
    label: str = Field(min_length=1, max_length=120)
    planned: Decimal = Field(default=Decimal(0), ge=0, decimal_places=2)
    actual: Decimal = Field(default=Decimal(0), ge=0, decimal_places=2)


class HoursIn(_Strict):
    note: str = Field(min_length=1, max_length=200)
    hours: Decimal = Field(gt=0, decimal_places=2)
    on: date


class ProjectIn(_Strict):
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    tasks: list[TaskIn] = []
    obstacles: list[ObstacleIn] = []
    costs: list[CostIn] = []
    hours: list[HoursIn] = []


class ProjectsFile(_Strict):
    projects: list[ProjectIn]


def load_projects(
    assistant: ProjectAssistant, data: ProjectsFile, by: Approval, write: bool
) -> Counter[str]:
    """Compte ce qui manque; ne l'ajoute que si `write` est vrai."""
    added: Counter[str] = Counter()
    known = {p.name: p.id for p in assistant.projects.all()}
    for item in data.projects:
        project_id = known.get(item.name)
        todo = _missing(assistant, item, project_id)
        added.update(
            projets=int(project_id is None),
            actions=len(todo.tasks),
            dates=len(todo.dates),
            obstacles=len(todo.obstacles),
            coûts=len(todo.costs),
            temps=len(todo.hours),
        )
        if not write:
            continue
        if project_id is None:
            project_id = assistant.projects.create(item.name, item.description)
            known[item.name] = project_id
        _write(assistant, project_id, todo, by)
    return added


@dataclass(frozen=True)
class _Todo:
    tasks: list[TaskIn]
    dates: list[tuple[uuid.UUID, TaskIn]]  # actions déjà là, sans aucune date
    obstacles: list[ObstacleIn]
    costs: list[CostIn]
    hours: list[HoursIn]


def _missing(assistant: ProjectAssistant, item: ProjectIn, project_id: uuid.UUID | None) -> _Todo:
    """Reconnus par leur titre exact : une donnée déjà saisie n'est jamais modifiée."""
    if project_id is None:
        return _Todo(item.tasks, [], item.obstacles, item.costs, item.hours)
    projects = assistant.projects
    present = {t.title: t for t in projects.tasks.list(project_id)}
    obstacles = {o.title for o in projects.obstacles.all(project_id)}
    costs = {c.label for c in projects.costs.lines(project_id)}
    notes = {t.note for t in projects.time.lines(project_id)}
    return _Todo(
        [t for t in item.tasks if t.title not in present],
        [
            (found.id, t)
            for t in item.tasks
            if t.dated and (found := present.get(t.title)) and not found.dated
        ],
        [o for o in item.obstacles if o.title not in obstacles],
        [c for c in item.costs if c.label not in costs],
        [h for h in item.hours if h.note not in notes],
    )


def _write(assistant: ProjectAssistant, project_id: uuid.UUID, todo: _Todo, by: Approval) -> None:
    dates = list(todo.dates)
    for t in todo.tasks:
        task_id = assistant.tasks.add(project_id, t.title, by, t.due, t.status)
        if t.start or t.done:
            dates.append((task_id, t))
    for task_id, t in dates:
        assistant.tasks.plan(task_id, t.start, t.due, by, t.done)
    for o in todo.obstacles:
        new = NewObstacle(
            project_id, o.title, o.holder, o.blocked_person, o.stops_work, note=o.note
        )
        assistant.obstacles.report(new, by)
    for c in todo.costs:
        assistant.costs.add(project_id, c.label, c.planned, c.actual, by)
    for h in todo.hours:
        assistant.time.add(project_id, h.on, h.hours, h.note, by)


def main(argv: list[str] | None = None) -> int:
    from boussole.api.services import OBSERVER, build_services
    from boussole.config import load_config

    parser = argparse.ArgumentParser(description="Charger de vrais projets")
    parser.add_argument("file", type=Path)
    parser.add_argument("--by", required=True, help="compte de la personne qui signe")
    parser.add_argument("--write", action="store_true", help="écrire pour de bon")
    args = parser.parse_args(argv)
    data = ProjectsFile.model_validate_json(args.file.read_text(encoding="utf-8"))
    config = load_config()
    services = build_services(config)
    if services.projects is None:
        raise RuntimeError("Projets indisponibles")
    by = Approval(args.by, services.roles.get(args.by, OBSERVER))
    if by.role == OBSERVER:
        parser.error(f"« {args.by} » n'a pas de rôle dans Z12 PM : rien n'est chargé.")
    added = load_projects(services.projects, data, by, args.write)
    verb = "Ajouté" if args.write else "À ajouter (essai, rien n'est écrit)"
    counts = ", ".join(f"{n} {what}" for what, n in added.items() if n) or "rien, tout est déjà là"
    print(f"{verb} : {counts}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
