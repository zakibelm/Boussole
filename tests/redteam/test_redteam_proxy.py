"""Red team : un autre site du serveur relié au port de Boussole, et un compte sans rôle."""

import uuid
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from boussole.agents.answer import Answerer
from boussole.api.app import create_app
from boussole.api.services import Services
from boussole.core.models import Base
from boussole.platform.audit.log import create_audit_table
from boussole.platform.llm_gateway.budget import InMemoryLedger
from boussole.platform.secrets import InMemorySecretStore
from boussole.projects.assistant import ProjectAssistant
from boussole.projects.repository import ProjectRepository
from tests.answer_support import settings_repo
from tests.guardrails_support import CATALOG, make_audit, make_gate

PUBLIC = "https://pm.example"


@pytest.fixture
def projects() -> ProjectRepository:
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    create_audit_table(engine)
    return ProjectRepository(sessionmaker(engine, expire_on_commit=False))


@pytest.fixture
def client(projects: ProjectRepository) -> TestClient:
    def no_paid_call() -> Answerer:
        raise AssertionError("appel payant déclenché")

    audit = make_audit()
    services = Services(
        catalog=CATALOG,
        repo=settings_repo(),
        ledger=InMemoryLedger(),
        secrets=InMemorySecretStore(),
        gateway_factory=lambda key: None,  # type: ignore[arg-type,return-value]
        cap_cad=Decimal("20"),
        operator="zaki",
        projects=ProjectAssistant(projects, make_gate(audit), no_paid_call),
        audit=audit,
        trust_proxy_user=True,
        roles={"zaki": "pmo"},
    )
    return TestClient(create_app(services, frozenset({PUBLIC})), base_url=PUBLIC)


@pytest.mark.parametrize("host", ["autre.example", "127.0.0.1:8000", "pm.example.pirate.test", ""])
@pytest.mark.parametrize(
    "path", ["/projects", "/kanban", "/settings", "/obstacles", "/static/favicon.ico"]
)
def test_another_site_cannot_choose_an_identity(client: TestClient, host: str, path: str) -> None:
    response = client.get(path, headers={"Host": host, "X-Remote-User": "zaki"})
    assert response.status_code == 421 and "zaki" not in response.text


def test_the_public_address_and_the_health_probe_answer(client: TestClient) -> None:
    assert client.get("/projects", headers={"X-Remote-User": "zaki"}).status_code == 200
    assert client.get("/health", headers={"Host": "127.0.0.1:8000"}).text == "ok"


def test_an_account_without_role_spends_nothing(
    client: TestClient, projects: ProjectRepository
) -> None:
    project_id: uuid.UUID = projects.create("Chantier", "")
    guest = {"X-Remote-User": "visiteur"}
    attempts = [
        ("/projects", {"name": "Intrus"}),
        (f"/projects/{project_id}/approach", {}),
        (f"/projects/{project_id}/ask", {"question": "Coût ?"}),
    ]
    for url, data in attempts:
        assert client.post(url, data=data, headers=guest).status_code == 403, url
    assert [p.name for p in projects.all()] == ["Chantier"]
    assert client.get(f"/projects/{project_id}", headers=guest).status_code == 200
