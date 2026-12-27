"""Corriger et supprimer un projet : le contenu disparaît, la preuve reste."""

import uuid
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from boussole.core.models import AgentLogEntry, Base, ObstacleEvent, Project, RemovedProject
from boussole.platform.guardrails.policy import Approval
from boussole.projects.assistant import ProjectAssistant
from boussole.projects.demo import NAME, seed_demo
from boussole.projects.lifecycle import ProjectRefusedError
from boussole.projects.overview import build_overview
from tests.integration.test_kanban import (  # noqa: F401
    ZAKI,
    assistant,
    client,
    project_id,
    services,
    sessions,
)

Sessions = sessionmaker[Session]


def _rows(sessions: Sessions, project_id: uuid.UUID) -> dict[str, int]:  # noqa: F811
    found = {}
    with sessions() as session:
        for table in Base.metadata.sorted_tables:
            if "project_id" in table.c:
                query = select(func.count()).where(table.c.project_id == project_id)
                found[table.name] = session.scalar(query) or 0
        found["obstacle_events"] = session.scalar(select(func.count(ObstacleEvent.id))) or 0
    return {name: n for name, n in found.items() if n}


def test_removal_erases_the_content_and_keeps_the_proof(
    assistant: ProjectAssistant,  # noqa: F811
    sessions: Sessions,  # noqa: F811
    project_id: uuid.UUID,  # noqa: F811
) -> None:
    kept = assistant.tasks.add(project_id, "À garder", ZAKI)
    demo = seed_demo(sessions, date.today())
    assistant.tasks.add(demo, "Une de plus", ZAKI)
    assert _rows(sessions, demo)["tasks"] == 9
    assistant.lifecycle.remove(demo, NAME, ZAKI)
    assert set(_rows(sessions, demo)) == {"agent_log", "removed_projects"}
    assert [p.id for p in assistant.projects.all()] == [project_id]
    assert [t.id for t in assistant.projects.tasks.list()] == [kept]
    with pytest.raises(KeyError):
        assistant.projects.get(demo)
    overview = build_overview(assistant.projects, date.today())
    assert (overview.obstacles_open, overview.budget_pct) == (0, None)
    with sessions() as session:
        assert session.get_one(Project, demo).description is None
        assert session.get_one(RemovedProject, demo).removed_by == "zaki"
        last = session.scalars(select(AgentLogEntry).order_by(AgentLogEntry.id.desc())).first()
    assert last is not None and last.action == "delete_data" and "Horizon" not in str(last.payload)


@pytest.mark.parametrize("role", ["observer", "team_member", "project_manager"])
def test_only_the_pmo_removes(
    assistant: ProjectAssistant,  # noqa: F811
    project_id: uuid.UUID,  # noqa: F811
    role: str,
) -> None:
    with pytest.raises(ProjectRefusedError):
        assistant.lifecycle.remove(project_id, "Chantier", Approval("luc", role))
    assert assistant.projects.get(project_id).name == "Chantier"


def test_removal_from_the_page_needs_the_exact_name(
    client: TestClient,  # noqa: F811
    project_id: uuid.UUID,  # noqa: F811
) -> None:
    url = f"/projects/{project_id}"
    assert "nom exact" in client.post(f"{url}/remove", data={"confirm_name": "chantier"}).text
    guest = {"X-Remote-User": "visiteur"}
    refused = client.post(f"{url}/remove", data={"confirm_name": "Chantier"}, headers=guest)
    assert "ne peut pas valider" in refused.text
    assert "Supprimer ce projet" not in client.get(url, headers=guest).text
    assert "Supprimer ce projet" in client.get(url).text
    assert "Chantier" not in client.post(f"{url}/remove", data={"confirm_name": "Chantier"}).text
    assert client.get(url).status_code == 404
    form = {"project_id": str(project_id), "title": "Trop tard"}
    assert client.post("/kanban", data=form).status_code == 404
    assert client.post(f"{url}/remove", data={"confirm_name": "Chantier"}).status_code == 404


def test_name_and_description_can_be_corrected(
    client: TestClient,  # noqa: F811
    project_id: uuid.UUID,  # noqa: F811
) -> None:
    url = f"/projects/{project_id}"
    page = client.post(f"{url}/edit", data={"name": "Pont", "description": "Livré."}).text
    assert "<h1>Pont</h1>" in page and "Livré." in page
    assert "doit avoir un nom" in client.post(f"{url}/edit", data={"name": " "}).text
    guest = {"X-Remote-User": "visiteur"}
    refused = client.post(f"{url}/edit", data={"name": "Intrus"}, headers=guest).text
    assert "ne peut pas valider" in refused and "<h1>Pont</h1>" in refused
    assert client.post(f"/projects/{uuid.uuid4()}/edit", data={"name": "A"}).status_code == 404
