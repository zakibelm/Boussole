"""Obstacles : un détenteur à la fois, la personne bloquée confirme, l'histoire reste."""

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from boussole.api.app import create_app
from boussole.api.services import Services
from boussole.core.enums import ObstacleStatus, ObstacleStep, WorkStatus
from boussole.core.models import AgentLogEntry, Base, BudgetLine, Deliverable, Task
from boussole.platform.audit.log import create_audit_table
from boussole.platform.guardrails.policy import Approval
from boussole.platform.llm_gateway.budget import InMemoryLedger
from boussole.platform.secrets import InMemorySecretStore
from boussole.projects.assistant import ProjectAssistant
from boussole.projects.demo import seed_demo
from boussole.projects.obstacles import (
    Move,
    NewObstacle,
    ObstacleDesk,
    ObstacleRefusedError,
    ObstacleRepository,
    StaleObstacleError,
    load_by_holder,
)
from boussole.projects.overview import Health, build_overview
from boussole.projects.repository import ProjectRepository
from tests.answer_support import settings_repo
from tests.guardrails_support import CATALOG, make_audit, make_gate

S = ObstacleStep
MARIE = Approval("marie", "team_member")
LUC = Approval("luc", "team_member")
ZAKI = Approval("Zakaria", "pmo")


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 1, 9, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def forward(self, days: int) -> None:
        self.now += timedelta(days=days)


@pytest.fixture
def sessions() -> sessionmaker[Session]:
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    create_audit_table(engine)
    return sessionmaker(engine, expire_on_commit=False)


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def desk(sessions: sessionmaker[Session], clock: Clock) -> ObstacleDesk:
    return ObstacleDesk(ObstacleRepository(sessions, clock), make_gate(make_audit(sessions)))


@pytest.fixture
def project_id(sessions: sessionmaker[Session]) -> uuid.UUID:
    return ProjectRepository(sessions).create("Chantier", "")


def _report(desk: ObstacleDesk, project_id: uuid.UUID, holder: str = "Achats") -> uuid.UUID:
    return desk.report(NewObstacle(project_id, "Brique en retard", holder, "marie"), MARIE)


def _move(
    desk: ObstacleDesk,
    oid: uuid.UUID,
    step: ObstacleStep,
    by: Approval = LUC,
    note: str = "",
    holder: str = "",
) -> None:
    desk.move(oid, Move(step, desk.obstacles.get(oid).revision, note, holder), by)


def test_full_cycle_from_report_to_confirmation(
    desk: ObstacleDesk, project_id: uuid.UUID, clock: Clock
) -> None:
    oid = _report(desk, project_id)
    clock.forward(2)
    _move(desk, oid, S.HANDED, holder="Finance", note="Paiement requis")
    assert desk.obstacles.get(oid).days_held == 0
    clock.forward(3)
    assert desk.obstacles.get(oid).days_held == 3
    _move(desk, oid, S.RETURNED, note="Facture absente")
    assert desk.obstacles.get(oid).holder == "Achats"
    _move(desk, oid, S.HANDED, holder="Finance")
    _move(desk, oid, S.RELEASED, note="Payé")
    waiting = desk.obstacles.get(oid)
    assert (waiting.status, waiting.holder) == (ObstacleStatus.TO_CONFIRM, "marie")
    assert waiting.active
    _move(desk, oid, S.CONFIRMED, MARIE)
    done = desk.obstacles.get(oid)
    assert (done.status, done.confirmed_by, done.active) == (
        ObstacleStatus.RESOLVED,
        "marie",
        False,
    )
    steps = [e.step for e in desk.obstacles.history(oid)]
    assert steps == [S.REPORTED, S.HANDED, S.RETURNED, S.HANDED, S.RELEASED, S.CONFIRMED]


def test_only_the_blocked_person_confirms(desk: ObstacleDesk, project_id: uuid.UUID) -> None:
    oid = _report(desk, project_id)
    _move(desk, oid, S.RELEASED)
    with pytest.raises(ObstacleRefusedError, match="marie"):
        _move(desk, oid, S.CONFIRMED, LUC, note="C'est bon")
    with pytest.raises(ValueError, match="comment tu le sais"):
        _move(desk, oid, S.CONFIRMED, ZAKI)
    assert desk.obstacles.get(oid).status is ObstacleStatus.TO_CONFIRM
    _move(desk, oid, S.CONFIRMED, ZAKI, note="Vu sur place avec Marie")
    assert desk.obstacles.get(oid).confirmed_by == "Zakaria"


def test_an_obstacle_cannot_be_confirmed_before_release(
    desk: ObstacleDesk, project_id: uuid.UUID
) -> None:
    oid = _report(desk, project_id)
    with pytest.raises(ValueError, match="Étape impossible"):
        _move(desk, oid, S.CONFIRMED, MARIE)
    with pytest.raises(ValueError, match="Étape impossible"):
        _move(desk, oid, S.REPORTED, MARIE)


def test_still_blocked_goes_back_to_the_last_holder(
    desk: ObstacleDesk, project_id: uuid.UUID
) -> None:
    oid = _report(desk, project_id)
    _move(desk, oid, S.HANDED, holder="Finance")
    _move(desk, oid, S.RELEASED)
    with pytest.raises(ValueError, match="bloque encore"):
        _move(desk, oid, S.REOPENED, MARIE)
    _move(desk, oid, S.REOPENED, MARIE, note="Rien reçu")
    assert desk.obstacles.get(oid).holder == "Finance"
    _move(desk, oid, S.RELEASED)
    _move(desk, oid, S.CONFIRMED, MARIE)
    _move(desk, oid, S.REOPENED, MARIE, note="Livraison incomplète")
    again = desk.obstacles.get(oid)
    assert (again.status, again.holder, again.confirmed_by) == (
        ObstacleStatus.OPEN,
        "Finance",
        None,
    )


def test_returns_walk_back_the_chain(desk: ObstacleDesk, project_id: uuid.UUID) -> None:
    oid = _report(desk, project_id, "A")
    with pytest.raises(ValueError, match="Personne ne te l'a transmis"):
        _move(desk, oid, S.RETURNED, note="Pas moi")
    _move(desk, oid, S.HANDED, holder="B")
    _move(desk, oid, S.HANDED, holder="C")
    with pytest.raises(ValueError, match="raison"):
        _move(desk, oid, S.RETURNED)
    _move(desk, oid, S.RETURNED, note="Non")
    assert desk.obstacles.get(oid).holder == "B"
    _move(desk, oid, S.RETURNED, note="Non plus")
    assert desk.obstacles.get(oid).holder == "A"


def test_a_comment_does_not_reset_the_wait(
    desk: ObstacleDesk, project_id: uuid.UUID, clock: Clock
) -> None:
    oid = _report(desk, project_id)
    clock.forward(7)
    _move(desk, oid, S.COMMENTED, note="Relancé")
    o = desk.obstacles.get(oid)
    assert o.days_held == 7 and o.urgent


def test_a_stale_page_is_refused(desk: ObstacleDesk, project_id: uuid.UUID) -> None:
    oid = _report(desk, project_id)
    _move(desk, oid, S.COMMENTED, note="Premier")
    with pytest.raises(StaleObstacleError):
        desk.move(oid, Move(S.HANDED, 1, "", "Finance"), LUC)
    assert desk.obstacles.get(oid).holder == "Achats"


def test_an_observer_writes_nothing_and_the_log_has_no_text(
    desk: ObstacleDesk, project_id: uuid.UUID, sessions: sessionmaker[Session]
) -> None:
    guest = Approval("visiteur", "observer")
    with pytest.raises(ObstacleRefusedError):
        desk.report(NewObstacle(project_id, "Intrus", "X", ""), guest)
    assert desk.obstacles.all() == []
    oid = _report(desk, project_id)
    with pytest.raises(ObstacleRefusedError):
        _move(desk, oid, S.COMMENTED, guest, note="Intrus")
    with sessions() as session:
        entries = list(session.scalars(select(AgentLogEntry)))
    assert any(e.payload.get("obstacle") == str(oid) for e in entries)
    assert "Brique" not in str([e.payload for e in entries])


def test_one_spelling_per_holder(desk: ObstacleDesk, project_id: uuid.UUID) -> None:
    _report(desk, project_id, "Finance")
    _report(desk, project_id, " finance ")
    loads = load_by_holder(desk.obstacles.all())
    assert [(x.holder, x.count) for x in loads] == [("Finance", 2)]


# --- Vue d'ensemble ------------------------------------------------------------


def test_health_gives_the_worst_state_and_its_reason(sessions: sessionmaker[Session]) -> None:
    repo, today = ProjectRepository(sessions), datetime.now(UTC).date()

    def health(pid: uuid.UUID) -> tuple[Health, str]:
        line = next(x for x in build_overview(repo, today).lines if x.project.id == pid)
        return line.health, line.reason

    pid = repo.create("P", "")
    assert health(pid) == (Health.MISSING, "À saisir : livrables, tâches, budget")
    with sessions.begin() as session:
        session.add(Task(project_id=pid, title="T", status=WorkStatus.DONE))
        session.add(Deliverable(project_id=pid, name="L", due_date=today + timedelta(days=1)))
        line = BudgetLine(project_id=pid, category="X", planned_cad=Decimal(100))
        session.add(line)
    assert health(pid)[0] is Health.GOOD
    with sessions.begin() as session:
        session.get_one(BudgetLine, line.id).actual_cad = Decimal(150)
    assert health(pid) == (Health.WATCH, "Budget dépassé (150 %)")
    with sessions.begin() as session:
        session.add(Deliverable(project_id=pid, name="M", due_date=today - timedelta(days=1)))
    assert health(pid)[0] is Health.LATE
    repo.obstacles.report(NewObstacle(pid, "Grue en panne", "Location", "", True), "marie")
    assert health(pid) == (Health.BLOCKED, "Grue en panne, chez Location")


def test_missing_budget_is_never_zero(sessions: sessionmaker[Session]) -> None:
    repo = ProjectRepository(sessions)
    repo.create("Sans budget", "")
    assert build_overview(repo, date.today()).budget_pct is None
    seed_demo(sessions, date.today())
    overview = build_overview(repo, date.today())
    assert (overview.budget_pct, overview.without_budget) == (46, 1)
    assert (overview.obstacles_open, overview.in_trouble) == (3, 1)


def test_agents_see_the_open_obstacles(sessions: sessionmaker[Session]) -> None:
    pid = seed_demo(sessions, datetime.now(UTC).date())
    facts = ProjectRepository(sessions).dashboard(pid, date.today()).summary()
    assert "Obstacles en cours : 3" in facts and "chez Ancien hébergeur, 9 j" in facts


# --- Pages ---------------------------------------------------------------------


@pytest.fixture
def client(sessions: sessionmaker[Session]) -> TestClient:
    def no_model() -> None:
        raise AssertionError("aucun appel à un modèle")

    audit = make_audit(sessions)
    services = Services(
        catalog=CATALOG,
        repo=settings_repo(),
        ledger=InMemoryLedger(),
        secrets=InMemorySecretStore(),
        gateway_factory=lambda key: None,  # type: ignore[arg-type,return-value]
        cap_cad=Decimal("20"),
        operator="Zakaria",
        projects=ProjectAssistant(ProjectRepository(sessions), make_gate(audit), no_model),  # type: ignore[arg-type]
        audit=audit,
        trust_proxy_user=True,
        roles={"marie": "team_member", "luc": "team_member"},
    )
    return TestClient(create_app(services))


def _as(name: str) -> dict[str, str]:
    return {"X-Remote-User": name}


def test_cycle_on_the_pages(client: TestClient, project_id: uuid.UUID) -> None:
    form = {
        "project_id": str(project_id),
        "title": "<b>Brique</b>",
        "holder": "Achats",
        "stops_work": "true",
        "amount": "12 500,50",
        "needed_by": "2020-01-01",
    }
    page = client.post("/obstacles", data=form, headers=_as("marie"))
    assert page.status_code == 200 and "&lt;b&gt;Brique" in page.text
    assert "12\u202f500,50\u00a0$" in page.text and "(dépassé)" in page.text
    url = page.url.path
    home = client.get("/projects").text
    assert "Achats doit agir" in home and "bloqué" in home
    assert "Achats" in client.get(f"/projects/{project_id}").text

    page = client.post(url, data={"step": "released", "revision": 1}, headers=_as("luc"))
    assert "Confirmer pour marie" in page.text
    refused = client.post(url, data={"step": "confirmed", "revision": 2}, headers=_as("luc"))
    assert "marie peut confirmer" in refused.text
    stale = client.post(
        url, data={"step": "commented", "revision": 1, "note": "Mon texte"}, headers=_as("luc")
    )
    assert "entre-temps" in stale.text and "Mon texte" in stale.text
    done = client.post(url, data={"step": "confirmed", "revision": 2}, headers=_as("marie"))
    assert "a confirmé la fin" in done.text
    assert "Brique" not in client.get("/obstacles").text
    assert "Brique" in client.get("/obstacles?show=done").text


def test_filters(client: TestClient, sessions: sessionmaker[Session]) -> None:
    pid = seed_demo(sessions, date.today())
    page = client.get("/obstacles", params={"project": str(pid), "holder": "Finance"}).text
    assert "Facture de l&#39;intégrateur" in page and "Textes du libre-service" not in page


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("amount", "-5", "Montant invalide"),
        ("amount", "NaN", "Montant invalide"),
        ("needed_by", "demain", "Date invalide"),
        ("holder", " ", "de qui on attend"),
    ],
)
def test_bad_input_is_explained_and_kept(
    client: TestClient, project_id: uuid.UUID, field: str, value: str, message: str
) -> None:
    form = {"project_id": str(project_id), "title": "Brique", "holder": "Achats", field: value}
    page = client.post("/obstacles", data=form, headers=_as("marie")).text
    assert message in page and 'value="Brique"' in page


def test_unknown_obstacle_or_project(client: TestClient) -> None:
    unknown = uuid.uuid4()
    assert client.get(f"/obstacles/{unknown}").status_code == 404
    move = {"step": "commented", "revision": 1, "note": "x"}
    assert client.post(f"/obstacles/{unknown}", data=move).status_code == 404
    form = {"project_id": str(unknown), "title": "x", "holder": "y"}
    assert client.post("/obstacles", data=form).status_code == 404
