"""Gantt, rythme et échéances, calculés à partir des dates des actions (ADR 0014).

Une action sans date n'est jamais placée au hasard : elle est comptée à part.
"""

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from boussole.core.enums import WorkStatus
from boussole.projects.tasks import TaskView

SOON_DAYS = 14
RHYTHM_WEEKS = 8
_MONTHS = [
    "janv.",
    "févr.",
    "mars",
    "avr.",
    "mai",
    "juin",
    "juill.",
    "août",
    "sept.",
    "oct.",
    "nov.",
    "déc.",
]


@dataclass(frozen=True)
class Bar:
    label: str
    url: str
    status: WorkStatus | None  # None : barre d'un projet entier
    start: date
    end: date
    left_pct: float
    width_pct: float
    late: bool

    @property
    def period(self) -> str:
        return str(self.start) if self.start == self.end else f"{self.start} au {self.end}"


@dataclass(frozen=True)
class Tick:
    label: str
    left_pct: float


@dataclass(frozen=True)
class Gantt:
    bars: tuple[Bar, ...]
    ticks: tuple[Tick, ...]
    today_pct: float
    undated: int


@dataclass(frozen=True)
class Week:
    label: str
    done: int
    height_pct: int


def span(task: TaskView, today: date) -> tuple[date, date] | None:
    """Du début connu à la fin réelle ou prévue; une action en cours va au moins à aujourd'hui."""
    end = task.done_date if task.status is WorkStatus.DONE else task.due_date
    running = task.status in (WorkStatus.IN_PROGRESS, WorkStatus.WAITING)
    if running and task.start_date is not None:
        end = max(end or today, today)
    start = task.start_date or end
    end = end or start
    if start is None or end is None:
        return None
    return min(start, end), end


def task_gantt(tasks: Iterable[TaskView], today: date) -> Gantt:
    rows = [(t, span(t, today)) for t in tasks if t.status is not WorkStatus.CANCELLED]
    dated = sorted(((t, s) for t, s in rows if s), key=lambda row: row[1])
    items = [(t.title, "", t.status, s, t.is_late(today)) for t, s in dated]
    return _gantt(items, today, len(rows) - len(dated))


def portfolio_gantt(tasks: Iterable[TaskView], today: date) -> Gantt:
    """Une barre par projet : de sa première date connue à sa dernière."""
    grouped: dict[uuid.UUID, list[TaskView]] = {}
    for task in tasks:
        if task.status is not WorkStatus.CANCELLED:
            grouped.setdefault(task.project_id, []).append(task)
    items, undated = [], 0
    for project_id, group in grouped.items():
        spans = [s for t in group if (s := span(t, today))]
        if not spans:
            undated += 1
            continue
        whole = min(s[0] for s in spans), max(s[1] for s in spans)
        late = any(t.is_late(today) for t in group)
        items.append((group[0].project_name, f"/projects/{project_id}#gantt", None, whole, late))
    items.sort(key=lambda item: (item[3], item[0]))
    return _gantt(items, today, undated)


def first_day(tasks: Iterable[TaskView], today: date) -> date | None:
    """Première date connue du projet, jamais dans le futur."""
    starts = [s[0] for t in tasks if (s := span(t, today)) and s[0] <= today]
    return min(starts, default=None)


def rhythm(tasks: Iterable[TaskView], today: date) -> tuple[Week, ...]:
    """Actions terminées par semaine, sur les dernières semaines."""
    monday = today - timedelta(days=today.weekday())
    starts = [monday - timedelta(weeks=n) for n in range(RHYTHM_WEEKS - 1, -1, -1)]
    done = [t.done_date for t in tasks if t.status is WorkStatus.DONE and t.done_date]
    counts = [sum(s <= d < s + timedelta(weeks=1) for d in done) for s in starts]
    top = max(counts) or 1
    return tuple(
        Week(_day(s), n, round(n / top * 100)) for s, n in zip(starts, counts, strict=True)
    )


def upcoming(tasks: Iterable[TaskView], today: date) -> list[TaskView]:
    """En retard ou attendues dans les deux semaines, la plus proche d'abord."""
    limit = today + timedelta(days=SOON_DAYS)
    open_ = (t for t in tasks if t.status not in (WorkStatus.DONE, WorkStatus.CANCELLED))
    return sorted(
        (t for t in open_ if t.due_date and t.due_date <= limit), key=lambda t: t.due_date or limit
    )


_Item = tuple[str, str, WorkStatus | None, tuple[date, date], bool]


def _gantt(items: Sequence[_Item], today: date, undated: int) -> Gantt:
    if not items:
        return Gantt((), (), 0, undated)
    first = min([today, *(s[0] for _, _, _, s, _ in items)])
    last = max([today, *(s[1] for _, _, _, s, _ in items)])
    days = (last - first).days + 1

    def pct(moment: date) -> float:
        return round((moment - first).days / days * 100, 2)

    bars = tuple(
        Bar(
            label,
            url,
            status,
            start,
            end,
            pct(start),
            round(((end - start).days + 1) / days * 100, 2),
            late,
        )
        for label, url, status, (start, end), late in items
    )
    return Gantt(bars, _ticks(first, days), pct(today), undated)


def _ticks(first: date, days: int) -> tuple[Tick, ...]:
    """Au plus sept repères, à pas régulier."""
    step = max(1, -(-days // 6))
    return tuple(
        Tick(_day(first + timedelta(days=n)), round(n / days * 100, 2))
        for n in range(0, days, step)
    )


def _day(moment: date) -> str:
    return f"{moment.day} {_MONTHS[moment.month - 1]}"
