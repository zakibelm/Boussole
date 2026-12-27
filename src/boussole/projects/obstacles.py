"""Obstacles : ce qui bloque, chez qui, depuis quand (ADR 0011).

Le détenteur est celui dont on attend l'action. Quand il a fini, l'obstacle n'est pas
clos : la personne qui était bloquée confirme que le travail a repris.
"""

import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from boussole.core.enums import ObstacleStatus, ObstacleStep
from boussole.core.models import Obstacle, ObstacleEvent, Project
from boussole.platform.guardrails.gate import ActionGate
from boussole.platform.guardrails.policy import ActionRequest, Approval

ACTION = "update_obstacle"
AGENT = "domain.risk"  # le domaine dont relève l'obstacle, dans le journal d'audit
LONG_WAIT_DAYS = 7  # au-delà, chez le même détenteur, l'obstacle devient urgent
# Rôles qui peuvent confirmer à la place de la personne bloquée, en disant pourquoi
DELEGATES = frozenset({"project_manager", "pmo"})

STATUS_LABELS = {
    ObstacleStatus.OPEN: "en cours",
    ObstacleStatus.TO_CONFIRM: "à confirmer",
    ObstacleStatus.RESOLVED: "réglé",
}
STEP_LABELS = {
    ObstacleStep.REPORTED: "Signalé",
    ObstacleStep.HANDED: "Transmis",
    ObstacleStep.RETURNED: "Retourné",
    ObstacleStep.RELEASED: "Annoncé débloqué",
    ObstacleStep.CONFIRMED: "Fin confirmée",
    ObstacleStep.REOPENED: "Toujours bloqué",
    ObstacleStep.COMMENTED: "Commentaire",
}


class ObstacleRefusedError(PermissionError):
    """La personne n'a pas le droit de faire cette étape."""


class StaleObstacleError(ValueError):
    """L'obstacle a changé depuis l'affichage de la page."""


@dataclass(frozen=True)
class NewObstacle:
    project_id: uuid.UUID
    title: str
    holder: str
    blocked_person: str
    stops_work: bool = False
    needed_by: date | None = None
    amount_cad: Decimal | None = None
    note: str = ""


@dataclass(frozen=True)
class Move:
    """Une étape demandée par une personne, sur la version qu'elle a lue."""

    step: ObstacleStep
    revision: int
    note: str = ""
    holder: str = ""


@dataclass(frozen=True)
class EventView:
    at: datetime
    step: ObstacleStep
    author: str
    holder: str
    note: str

    @property
    def label(self) -> str:
        return STEP_LABELS[self.step]


@dataclass(frozen=True)
class ObstacleView:
    id: uuid.UUID
    project_id: uuid.UUID
    project_name: str
    title: str
    status: ObstacleStatus
    stops_work: bool
    blocked_person: str
    holder: str
    holder_since: datetime
    reported_at: datetime
    needed_by: date | None
    amount_cad: Decimal | None
    confirmed_by: str | None
    revision: int
    now: datetime

    @property
    def status_label(self) -> str:
        return STATUS_LABELS[self.status]

    @property
    def active(self) -> bool:
        return self.status is not ObstacleStatus.RESOLVED

    @property
    def days_held(self) -> int:
        return (self.now - self.holder_since).days

    @property
    def overdue(self) -> bool:
        return self.active and self.needed_by is not None and self.needed_by < self.now.date()

    @property
    def urgent(self) -> bool:
        waiting = self.days_held >= LONG_WAIT_DAYS
        return self.active and (self.stops_work or self.overdue or waiting)

    def fact(self) -> str:
        """Une ligne pour les agents, comme donnée."""
        stop = ", arrête le travail" if self.stops_work else ""
        return f"{self.title} ({self.status_label}, chez {self.holder}, {self.days_held} j{stop})"


@dataclass(frozen=True)
class HolderLoad:
    holder: str
    count: int
    oldest_days: int


class ObstacleRepository:
    def __init__(
        self, sessions: sessionmaker[Session], clock: Callable[[], datetime] | None = None
    ) -> None:
        self._sessions = sessions
        self._clock = clock or (lambda: datetime.now(UTC))

    def all(self, project_id: uuid.UUID | None = None) -> list[ObstacleView]:
        """Du plus pressant au moins pressant : arrêt du travail, puis attente la plus longue."""
        query = select(Obstacle, Project.name).join(Project, Project.id == Obstacle.project_id)
        if project_id is not None:
            query = query.where(Obstacle.project_id == project_id)
        with self._sessions() as session:
            views = [self._view(row, name) for row, name in session.execute(query)]
        return sorted(views, key=lambda o: (not o.active, not o.stops_work, o.holder_since))

    def active(self, project_id: uuid.UUID | None = None) -> list[ObstacleView]:
        return [o for o in self.all(project_id) if o.active]

    def get(self, obstacle_id: uuid.UUID) -> ObstacleView:
        with self._sessions() as session:
            row = _row(session, obstacle_id)
            return self._view(row, session.get_one(Project, row.project_id).name)

    def history(self, obstacle_id: uuid.UUID) -> list[EventView]:
        with self._sessions() as session:
            return [
                EventView(_utc(e.at), e.step, e.author, e.holder, e.note or "")
                for e in _events(session, obstacle_id)
            ]

    def holders(self) -> list[str]:
        """Détenteurs déjà employés, pour les proposer à la saisie."""
        with self._sessions() as session:
            return _known_holders(session)

    def report(self, new: NewObstacle, author: str) -> uuid.UUID:
        title, holder = new.title.strip(), new.holder.strip()
        if not title or not holder:
            raise ValueError("Dis ce qui bloque et de qui on attend l'action.")
        now = self._clock()
        with self._sessions.begin() as session:
            holder = _same_spelling(session, holder)
            row = Obstacle(
                project_id=new.project_id,
                title=title[:300],
                stops_work=new.stops_work,
                blocked_person=(new.blocked_person.strip() or author)[:120],
                holder=holder,
                holder_since=now,
                reported_at=now,
                needed_by=new.needed_by,
                amount_cad=new.amount_cad,
                revision=1,
            )
            session.add(row)
            session.flush()
            _append(session, row, ObstacleStep.REPORTED, author, new.note, now)
            return row.id

    def move(self, obstacle_id: uuid.UUID, move: Move, author: str, role: str) -> None:
        now = self._clock()
        with self._sessions.begin() as session:
            row = _row(session, obstacle_id, lock=True)
            if row.revision != move.revision:
                raise StaleObstacleError(
                    "Quelqu'un a modifié cet obstacle entre-temps. Relis l'historique, puis "
                    "renvoie : ton texte est conservé."
                )
            holder = _next_holder(session, row, move, author, role)
            if holder != row.holder or move.step in _RESTART:
                row.holder, row.holder_since = holder, now
            row.status = _NEXT_STATUS.get(move.step, row.status)
            row.confirmed_by = author if move.step is ObstacleStep.CONFIRMED else None
            row.revision += 1
            _append(session, row, move.step, author, move.note, now)

    def _view(self, row: Obstacle, project_name: str) -> ObstacleView:
        return ObstacleView(
            id=row.id,
            project_id=row.project_id,
            project_name=project_name,
            title=row.title,
            status=row.status,
            stops_work=row.stops_work,
            blocked_person=row.blocked_person,
            holder=row.holder,
            holder_since=_utc(row.holder_since),
            reported_at=_utc(row.reported_at),
            needed_by=row.needed_by,
            amount_cad=row.amount_cad,
            confirmed_by=row.confirmed_by,
            revision=row.revision,
            now=self._clock(),
        )


class ObstacleDesk:
    """Écritures d'obstacles : signées par une personne, journalisées avant leur effet."""

    def __init__(self, obstacles: ObstacleRepository, gate: ActionGate) -> None:
        self.obstacles = obstacles
        self._gate = gate

    def report(self, new: NewObstacle, by: Approval) -> uuid.UUID:
        found: list[uuid.UUID] = []
        self._signed(
            new.project_id,
            by,
            ObstacleStep.REPORTED,
            lambda: found.append(self.obstacles.report(new, by.approver)),
            found,
        )
        return found[0]

    def move(self, obstacle_id: uuid.UUID, move: Move, by: Approval) -> None:
        project_id = self.obstacles.get(obstacle_id).project_id
        self._signed(
            project_id,
            by,
            move.step,
            lambda: self.obstacles.move(obstacle_id, move, by.approver, by.role),
            [obstacle_id],
        )

    def _signed(
        self,
        project_id: uuid.UUID,
        by: Approval,
        step: ObstacleStep,
        effect: Callable[[], None],
        target: list[uuid.UUID],
    ) -> None:
        cid = uuid.uuid4()
        request = ActionRequest(ACTION, AGENT, project_id, project_id)
        result = self._gate.act(request, effect, cid, by)
        if not result.executed:
            raise ObstacleRefusedError(result.decision.reason)
        # Le journal garde le repère et l'étape, jamais le texte saisi (minimisation).
        self._gate.record(
            request, cid, {"obstacle": str(target[0]), "step": step.value, "by": by.approver}
        )


def load_by_holder(obstacles: Iterable[ObstacleView]) -> list[HolderLoad]:
    """Combien d'obstacles en cours attendent chez chacun, le plus chargé d'abord."""
    held: dict[str, list[int]] = {}
    for o in obstacles:
        if o.active:
            held.setdefault(o.holder, []).append(o.days_held)
    loads = [HolderLoad(h, len(days), max(days)) for h, days in held.items()]
    return sorted(loads, key=lambda x: (-x.count, -x.oldest_days, x.holder))


_NEXT_STATUS = {
    ObstacleStep.RELEASED: ObstacleStatus.TO_CONFIRM,
    ObstacleStep.CONFIRMED: ObstacleStatus.RESOLVED,
    ObstacleStep.REOPENED: ObstacleStatus.OPEN,
}
_ALLOWED_FROM = {
    ObstacleStep.HANDED: {ObstacleStatus.OPEN},
    ObstacleStep.RETURNED: {ObstacleStatus.OPEN},
    ObstacleStep.RELEASED: {ObstacleStatus.OPEN},
    ObstacleStep.CONFIRMED: {ObstacleStatus.TO_CONFIRM},
    ObstacleStep.REOPENED: {ObstacleStatus.TO_CONFIRM, ObstacleStatus.RESOLVED},
    ObstacleStep.COMMENTED: set(ObstacleStatus),
}
_NEEDS_REASON = {
    ObstacleStep.RETURNED: "Un retour demande une raison.",
    ObstacleStep.REOPENED: "Dis ce qui bloque encore.",
    ObstacleStep.COMMENTED: "Écris un commentaire.",
}
# Étapes qui remettent le compteur du détenteur à zéro, même s'il ne change pas
_RESTART = frozenset({ObstacleStep.RELEASED, ObstacleStep.REOPENED})


def _next_holder(session: Session, row: Obstacle, move: Move, author: str, role: str) -> str:
    """Vérifie que l'étape est permise et dit chez qui l'obstacle se trouve ensuite."""
    if row.status not in _ALLOWED_FROM.get(move.step, set()):
        raise ValueError(f"Étape impossible : l'obstacle est « {STATUS_LABELS[row.status]} ».")
    if move.step in _NEEDS_REASON and not move.note.strip():
        raise ValueError(_NEEDS_REASON[move.step])
    if move.step is ObstacleStep.CONFIRMED:
        _check_can_confirm(row, move, author, role)
    if move.step is ObstacleStep.HANDED:
        return _handed_to(session, row, move)
    if move.step is ObstacleStep.RETURNED:
        return _sender(session, row)
    if move.step is ObstacleStep.RELEASED:
        return row.blocked_person
    if move.step is ObstacleStep.REOPENED:
        return _last_working_holder(session, row)
    return row.holder


def _check_can_confirm(row: Obstacle, move: Move, author: str, role: str) -> None:
    if author.casefold() == row.blocked_person.casefold():
        return
    if role not in DELEGATES:
        raise ObstacleRefusedError(f"Seul·e {row.blocked_person} peut confirmer la fin.")
    if not move.note.strip():
        raise ValueError(
            f"Tu confirmes à la place de {row.blocked_person} : dis comment tu le sais."
        )


def _handed_to(session: Session, row: Obstacle, move: Move) -> str:
    if not move.holder.strip():
        raise ValueError("Dis à qui tu transmets l'obstacle.")
    holder = _same_spelling(session, move.holder.strip())
    if holder == row.holder:
        raise ValueError(f"L'obstacle est déjà chez {holder}.")
    return holder


def _sender(session: Session, row: Obstacle) -> str:
    """Le détenteur d'avant l'arrivée chez le détenteur actuel. Un retour défait une
    transmission : renvoyer deux fois de suite remonte la chaîne, sans aller-retour."""
    chain: list[str] = []
    for event in _events(session, row.id):
        if event.step is ObstacleStep.RETURNED:
            chain.pop()
        elif event.step in (ObstacleStep.REPORTED, ObstacleStep.HANDED):
            chain.append(event.holder)
    if len(chain) < 2:
        raise ValueError("Personne ne te l'a transmis : transmets-le plutôt à quelqu'un.")
    return chain[-2]


def _last_working_holder(session: Session, row: Obstacle) -> str:
    working = {
        ObstacleStep.REPORTED,
        ObstacleStep.HANDED,
        ObstacleStep.RETURNED,
        ObstacleStep.REOPENED,
    }
    return [e.holder for e in _events(session, row.id) if e.step in working][-1]


def _row(session: Session, obstacle_id: uuid.UUID, lock: bool = False) -> Obstacle:
    row = session.get(Obstacle, obstacle_id, with_for_update=lock or None)
    if row is None:
        raise KeyError(obstacle_id)
    return row


def _events(session: Session, obstacle_id: uuid.UUID) -> list[ObstacleEvent]:
    query = select(ObstacleEvent).where(ObstacleEvent.obstacle_id == obstacle_id)
    return list(session.scalars(query.order_by(ObstacleEvent.position)))


def _append(
    session: Session, row: Obstacle, step: ObstacleStep, author: str, note: str, at: datetime
) -> None:
    session.add(
        ObstacleEvent(
            obstacle_id=row.id,
            position=row.revision,
            at=at,
            step=step,
            author=author[:120],
            holder=row.holder,
            note=note.strip() or None,
        )
    )


def _known_holders(session: Session) -> list[str]:
    return sorted(set(session.scalars(select(ObstacleEvent.holder).distinct())))


def _same_spelling(session: Session, holder: str) -> str:
    """« finance » et « Finance » sont le même détenteur : garder la première graphie."""
    holder = holder[:120]
    known = {h.casefold(): h for h in _known_holders(session)}
    return known.get(holder.casefold(), holder)


def _utc(moment: datetime) -> datetime:
    """SQLite rend des dates naïves : elles ont été écrites en UTC."""
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)
