"""Kanban et chargement de vrais projets : écritures signées, rien d'écrasé, rien d'inventé."""

import uuid
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from boussole.api.app import create_app
from boussole.api.services import Services
from boussole.core.enums import WorkStatus
from boussole.core.models import AgentLogEntry, Base
from boussole.platform.audit.log import create_audit_table
from boussole.platform.guardrails.policy import Approval
from boussole.platform.llm_gateway.budget import InMemoryLedger
from boussole.platform.secrets import InMemorySecretStore
from boussole.projects import load
from boussole.projects.assistant import ProjectAssistant
from boussole.projects.load import ProjectsFile, load_projects
from boussole.projects.obstacles import NewObstacle
from boussole.projects.overview import Health, build_overview
from boussole.projects.repository import ProjectRepository
from boussole.projects.tasks import TaskRefusedError
from tests.answer_support import settings_repo
from tests.guardrails_support import CATALOG, make_audit, make_gate

ZAKI = Approval("zaki", "pmo")
GUEST = Approval("visiteur", "observer")
TODO, DOING, DONE = WorkStatus.TODO, WorkStatus.IN_PROGRESS, WorkStatus.DONE
HEADERS = {"X-Remote-User": "zaki"}


@pytest.fixture
def sessions() -> sessionmaker[Session]:
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    create_audit_table(engine)
    return sessionmaker(engine, expire_on_commit=False)


@pytest.fixture
def services(sessions: sessionmaker[Session]) -> Services:
    def no_model() -> None:
        raise AssertionError("aucun appel à un modèle")

    audit = make_audit(sessions)
    return Services(
        catalog=CATALOG,
        repo=settings_repo(),
        ledger=InMemoryLedger(),
        secrets=InMemorySecretStore(),
        gateway_factory=lambda key: None,  # type: ignore[arg-type,return-value]
        cap_cad=Decimal("20"),
        operator="local",
        projects=ProjectAssistant(ProjectRepository(sessions), make_gate(audit), no_model),  # type: ignore[arg-type]
        audit=audit,
        trust_proxy_user=True,
        roles={"zaki": "pmo"},
    )


@pytest.fixture
def assistant(services: Services) -> ProjectAssistant:
    assert services.projects is not None
    return services.projects


@pytest.fixture
def client(services: Services) -> TestClient:
    return TestClient(create_app(services), headers=HEADERS)


@pytest.fixture
def project_id(assistant: ProjectAssistant) -> uuid.UUID:
    return assistant.projects.create("Chantier", "")


def _titles(assistant: ProjectAssistant, status: WorkStatus) -> list[str]:
    return [t.title for t in assistant.projects.tasks.list() if t.status is status]


def test_a_card_moves_and_progress_follows(
    assistant: ProjectAssistant, project_id: uuid.UUID
) -> None:
    ids = [assistant.tasks.add(project_id, t, ZAKI) for t in ("A", "B", "C", "D")]
    assistant.tasks.move(ids[0], TODO, DOING, ZAKI)
    assistant.tasks.move(ids[0], DOING, DONE, ZAKI)
    assistant.tasks.move(ids[3], TODO, WorkStatus.CANCELLED, ZAKI)
    board = assistant.projects.dashboard(project_id, date.today())
    assert (board.tasks_done, board.tasks_kept, board.progress_pct) == (1, 3, 33)
    line = build_overview(assistant.projects, date.today()).lines[0]
    assert (line.health, line.next_action) == (Health.RUNNING, "B")


def test_the_nearest_date_comes_first(assistant: ProjectAssistant, project_id: uuid.UUID) -> None:
    soon = date.today() + timedelta(days=2)
    for title, due in (("sans date 1", None), ("sans date 2", None), ("bientôt", soon)):
        assistant.tasks.add(project_id, title, ZAKI, due)
    assert _titles(assistant, TODO) == ["bientôt", "sans date 1", "sans date 2"]


def test_two_people_do_not_overwrite_each_other(
    assistant: ProjectAssistant, project_id: uuid.UUID
) -> None:
    task_id = assistant.tasks.add(project_id, "A", ZAKI)
    assistant.tasks.move(task_id, TODO, DONE, ZAKI)
    with pytest.raises(ValueError, match="déjà été déplacée"):
        assistant.tasks.move(task_id, TODO, DOING, ZAKI)
    with pytest.raises(ValueError, match="pas possible"):
        assistant.tasks.move(task_id, DONE, WorkStatus.CANCELLED, ZAKI)
    assert _titles(assistant, DONE) == ["A"]


def test_writes_are_signed_and_logged_without_the_text(
    assistant: ProjectAssistant, project_id: uuid.UUID, sessions: sessionmaker[Session]
) -> None:
    with pytest.raises(TaskRefusedError):
        assistant.tasks.add(project_id, "Intrus", GUEST)
    task_id = assistant.tasks.add(project_id, "Appeler Tremblay", ZAKI)
    with pytest.raises(TaskRefusedError):
        assistant.tasks.move(task_id, TODO, DONE, GUEST)
    assert _titles(assistant, TODO) == ["Appeler Tremblay"]
    with sessions() as session:
        payloads = [e.payload for e in session.scalars(select(AgentLogEntry))]
    assert any(p.get("task") == str(task_id) and p.get("by") == "zaki" for p in payloads)
    assert "Tremblay" not in str(payloads) and "Intrus" not in str(payloads)


def test_kanban_pages(
    client: TestClient, assistant: ProjectAssistant, project_id: uuid.UUID
) -> None:
    url = f"/projects/{project_id}"
    form = {"project_id": str(project_id), "title": "<b>Déployer</b>"}
    added = client.post("/kanban", data=form, follow_redirects=False)
    assert added.headers["location"] == f"{url}#kanban"
    task = assistant.projects.tasks.list(project_id)[0]
    page = client.get(url).text
    assert "&lt;b&gt;Déployer" in page and "<b>Déployer" not in page and "Déplacer vers" in page
    move = {"seen": "todo", "to": "done"}
    assert client.post(f"/kanban/{task.id}", data=move).status_code == 200
    assert "déjà été déplacée" in client.post(f"/kanban/{task.id}", data=move).text
    listing = client.get("/projects").text
    assert "100 %" in listing and "terminé" in listing and "va bien" not in listing


def test_the_general_kanban_shows_projects_not_actions(
    client: TestClient, assistant: ProjectAssistant, project_id: uuid.UUID
) -> None:
    def column() -> str:
        columns = build_overview(assistant.projects, date.today()).columns
        return next(label for label, lines in columns if lines)

    first = assistant.tasks.add(project_id, "A", ZAKI)
    second = assistant.tasks.add(project_id, "B", ZAKI)
    page = client.get("/kanban").text
    assert f'href="/projects/{project_id}"' in page and "0 faite(s), 2 restante(s)" in page
    assert "<form" not in page and "Déplacer" not in page
    assert column() == "À faire"
    assistant.tasks.move(first, TODO, DONE, ZAKI)
    assert column() == "En cours"
    assistant.tasks.move(second, TODO, WorkStatus.WAITING, ZAKI)
    assert column() == "En attente"
    assistant.tasks.move(second, WorkStatus.WAITING, DONE, ZAKI)
    assert column() == "Terminé"
    third = assistant.tasks.add(project_id, "C", ZAKI)
    assistant.tasks.move(third, TODO, DOING, ZAKI)
    new = NewObstacle(project_id, "Grue en panne", "Location", "zaki", True)
    assistant.obstacles.report(new, ZAKI)
    assert column() == "En attente" and "Grue en panne" in client.get("/kanban").text


def test_bad_input_is_explained_and_kept(client: TestClient, project_id: uuid.UUID) -> None:
    form = {"project_id": str(project_id), "title": "Livrer", "due": "demain"}
    page = client.post("/kanban", data=form).text
    assert "Date invalide" in page and 'value="Livrer"' in page
    assert (
        "Écris l&#39;action" in client.post("/kanban", data={**form, "title": " ", "due": ""}).text
    )
    assert (
        "trop longue" in client.post("/kanban", data={**form, "due": "", "title": "x" * 301}).text
    )


def test_unknown_or_unauthorised_requests(
    client: TestClient, assistant: ProjectAssistant, project_id: uuid.UUID
) -> None:
    other = str(uuid.uuid4())
    assert client.post("/kanban", data={"project_id": other, "title": "A"}).status_code == 404
    move = {"seen": "todo", "to": "done"}
    assert client.post(f"/kanban/{other}", data=move).status_code == 404
    form = {"project_id": str(project_id), "title": "Intrus"}
    page = client.post("/kanban", data=form, headers={"X-Remote-User": "visiteur"}).text
    assert "ne peut pas valider" in page and assistant.projects.tasks.list() == []


# --- Chargement ------------------------------------------------------------------

DATA = {
    "projects": [
        {
            "name": "Chantier",
            "description": "Fondations finies.",
            "tasks": [
                {"title": "Couler la dalle", "status": "done"},
                {"title": "Monter les murs", "due": "2030-01-15"},
            ],
            "obstacles": [
                {
                    "title": "Grue en panne",
                    "holder": "Location",
                    "blocked_person": "zaki",
                    "stops_work": True,
                }
            ],
        }
    ]
}


def test_loading_twice_adds_nothing_and_keeps_edits(assistant: ProjectAssistant) -> None:
    data = ProjectsFile.model_validate(DATA)
    trial = load_projects(assistant, data, ZAKI, write=False)
    assert (trial["projets"], trial["actions"], trial["obstacles"]) == (1, 2, 1)
    assert assistant.projects.all() == []
    assert load_projects(assistant, data, ZAKI, write=True) == trial
    walls = next(t for t in assistant.projects.tasks.list() if t.title == "Monter les murs")
    assistant.tasks.move(walls.id, TODO, DOING, ZAKI)
    assert load_projects(assistant, data, ZAKI, write=True).total() == 0
    assert _titles(assistant, DOING) == ["Monter les murs"]
    line = build_overview(assistant.projects, date.today()).lines[0]
    assert (line.health, line.reason) == (Health.BLOCKED, "Grue en panne, chez Location")


def test_loading_refuses_unknown_fields_and_unauthorised_people(
    assistant: ProjectAssistant,
) -> None:
    with pytest.raises(ValidationError):
        ProjectsFile.model_validate({"projects": [{"name": "A", "avancement": 80}]})
    with pytest.raises(TaskRefusedError):
        load_projects(assistant, ProjectsFile.model_validate(DATA), GUEST, write=True)


def test_command_is_a_trial_by_default(
    services: Services,
    assistant: ProjectAssistant,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr("boussole.api.services.build_services", lambda config: services)
    path = tmp_path / "projets.json"
    path.write_text(ProjectsFile.model_validate(DATA).model_dump_json(), encoding="utf-8")
    assert load.main([str(path), "--by", "zaki"]) == 0
    assert "rien n'est écrit" in capsys.readouterr().out and assistant.projects.all() == []
    load.main([str(path), "--by", "zaki", "--write"])
    assert "Ajouté : 1 projets, 2 actions, 1 obstacles" in capsys.readouterr().out
    load.main([str(path), "--by", "zaki", "--write"])
    assert "tout est déjà là" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        load.main([str(path), "--by", "visiteur", "--write"])
