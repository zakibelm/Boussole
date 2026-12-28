"""Équipe et connexion par compte : première connexion, droits, essais répétés, usurpation."""

import re
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, update
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from boussole.api.account_routes import COOKIE
from boussole.api.app import create_app
from boussole.api.services import Services
from boussole.core.enums import MemberRole
from boussole.core.models import AgentLogEntry, Base, LoginSession, Member, Task
from boussole.platform.audit.log import create_audit_table
from boussole.platform.guardrails.policy import Approval
from boussole.platform.llm_gateway.budget import InMemoryLedger
from boussole.platform.secrets import InMemorySecretStore
from boussole.projects.assistant import ProjectAssistant
from boussole.projects.repository import ProjectRepository
from boussole.team import cli
from boussole.team.accounts import EXPIRED, TOO_MANY, WRONG, Accounts
from boussole.team.members import Profile, TeamRefusedError
from tests.answer_support import settings_repo
from tests.guardrails_support import CATALOG, make_audit, make_gate

PUBLIC = "https://pm.example"
BOSS_PASSWORD = "phare-violet-marée-41"  # noqa: S105
MARIE_PASSWORD = "tournesol-brun-rivière"  # noqa: S105
BOSS = Approval("zaki", "pmo")
FULL = {
    "first_name": "Marie",
    "last_name": "Tremblay",
    "email": "marie@exemple.com",
    "phone": "514 555-0123",
}

Sessions = sessionmaker[Session]


@pytest.fixture
def sessions() -> Sessions:
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    create_audit_table(engine)
    return sessionmaker(engine, expire_on_commit=False)


@pytest.fixture
def services(sessions: Sessions) -> Services:
    def no_model() -> None:
        raise AssertionError("aucun appel à un modèle")

    audit = make_audit(sessions)
    cli.create_admin(sessions, audit, "Zaki", BOSS_PASSWORD, BOSS_PASSWORD)
    services = Services(
        catalog=CATALOG,
        repo=settings_repo(),
        ledger=InMemoryLedger(),
        secrets=InMemorySecretStore(),
        gateway_factory=lambda key: None,  # type: ignore[arg-type,return-value]
        cap_cad=Decimal("20"),
        operator="zaki",
        projects=ProjectAssistant(ProjectRepository(sessions), make_gate(audit), no_model),  # type: ignore[arg-type]
        audit=audit,
        trust_proxy_user=True,
        roles={"zaki": "pmo"},
        accounts=Accounts(sessions, secure_cookie=True),
    )
    team = _assistant(services).team
    boss = team.members.by_login("zaki")
    assert boss is not None and not boss.must_change
    team.edit_own(boss, Profile("Zaki", "B", "zaki@exemple.com", "514 555-0100"), BOSS)
    return services


@pytest.fixture
def app(services: Services) -> FastAPI:
    return create_app(services, frozenset({PUBLIC}))


@pytest.fixture
def boss(app: FastAPI) -> TestClient:
    client = _browser(app)
    assert _login(client, "ZAKI", BOSS_PASSWORD).headers["location"] == "/projects"
    return client


def _assistant(services: Services) -> ProjectAssistant:
    assert services.projects is not None
    return services.projects


def _browser(app: FastAPI) -> TestClient:
    return TestClient(app, base_url=PUBLIC, follow_redirects=False)


def _login(client: TestClient, login: str, password: str):  # type: ignore[no-untyped-def]
    return client.post("/connexion", data={"login": login, "password": password})


def _invite(boss: TestClient, login: str = "marie", role: str = "team_member") -> tuple[str, str]:
    page = boss.post("/equipe", data={"login": login, "role": role}).text
    password = re.search(r"<code>([a-z2-9-]{19})</code>", page)
    member = re.search(r'action="/equipe/([0-9a-f-]{36})"', page)
    assert password and member, page
    return member[1], password[1]


def _settle(app: FastAPI, password: str, login: str = "marie") -> TestClient:
    client = _browser(app)
    _login(client, login, password)
    form = {"password": MARIE_PASSWORD, "again": MARIE_PASSWORD}
    assert client.post("/mot-de-passe", data=form).headers["location"] == "/ma-fiche"
    assert client.post("/ma-fiche", data=FULL).headers["location"] == "/equipe"
    return client


def test_first_sign_in_changes_password_then_fills_the_profile(
    app: FastAPI, boss: TestClient, sessions: Sessions
) -> None:
    member_id, temporary = _invite(boss)
    assert temporary not in boss.get(f"/equipe/{member_id}").text  # montré une seule fois
    marie = _browser(app)
    answer = _login(marie, "marie", temporary)
    cookie = answer.headers["set-cookie"]
    assert all(part in cookie for part in ("HttpOnly", "Secure", "SameSite=lax", "Path=/"))
    for path in ("/projects", "/equipe", "/settings", f"/equipe/{member_id}"):
        assert marie.get(path).headers["location"] == "/mot-de-passe", path
    short = marie.post("/mot-de-passe", data={"password": "court", "again": "court"})
    assert "au moins 12" in short.text
    same = marie.post("/mot-de-passe", data={"password": temporary, "again": temporary})
    assert "différent de l&#39;ancien" in same.text
    before = marie.cookies[COOKIE]
    form = {"password": MARIE_PASSWORD, "again": MARIE_PASSWORD}
    assert marie.post("/mot-de-passe", data=form).headers["location"] == "/ma-fiche"
    assert marie.cookies[COOKIE] != before
    assert marie.get("/projects").headers["location"] == "/ma-fiche"
    assert "quatre champs" in marie.post("/ma-fiche", data={**FULL, "phone": ""}).text
    assert "Courriel invalide" in marie.post("/ma-fiche", data={**FULL, "email": "x"}).text
    assert marie.post("/ma-fiche", data=FULL).headers["location"] == "/equipe"
    assert "marie@exemple.com" in marie.get("/equipe").text
    assert _login(_browser(app), "marie", temporary).status_code == 401
    with sessions() as session:
        saved = session.scalars(select(Member.password_hash)).all()
        journal = str([e.payload for e in session.scalars(select(AgentLogEntry))])
        tokens = session.scalars(select(LoginSession.token_hash)).all()
    assert all(h.startswith("scrypt$") for h in saved)
    for secret in (temporary, MARIE_PASSWORD, *FULL.values()):
        assert secret not in journal + str(saved)
    assert marie.cookies[COOKIE] not in tokens


def test_no_page_without_a_session_even_with_the_proxy_header(app: FastAPI) -> None:
    stranger = _browser(app)
    for path in ("/", "/projects", "/equipe", "/settings", "/inconnue", "/mot-de-passe"):
        for headers in ({}, {"X-Remote-User": "zaki"}):
            answer = stranger.get(path, headers=headers)
            assert (answer.status_code, answer.headers["location"]) == (303, "/connexion"), path
    sent = stranger.post("/projects", data={"name": "Intrus"}, headers={"X-Remote-User": "zaki"})
    assert sent.headers["location"] == "/connexion"
    stranger.cookies.set(COOKIE, "faux-jeton")
    assert stranger.get("/projects").headers["location"] == "/connexion"
    assert stranger.get("/connexion").status_code == 200
    assert stranger.get("/static/z12pm.css").status_code == 200
    assert stranger.get("/health").text == "ok"


def test_the_header_never_changes_who_is_signed_in(app: FastAPI, boss: TestClient) -> None:
    marie = _settle(app, _invite(boss)[1])
    forged = {"X-Remote-User": "zaki"}
    refused = marie.post("/equipe", data={"login": "ami", "role": "pmo"}, headers=forged)
    assert "ne peut pas valider" in refused.text
    assert marie.post("/settings/api-key", data={"api_key": "x"}, headers=forged).status_code == 403


def test_a_member_only_changes_their_own_profile(
    app: FastAPI, boss: TestClient, services: Services
) -> None:
    team = _assistant(services).team
    marie = _settle(app, _invite(boss)[1])
    other, _ = _invite(boss, "luc")
    attempts = [
        (f"/equipe/{other}", FULL),
        (f"/equipe/{other}/acces", {"role": "pmo", "active": "1"}),
        (f"/equipe/{other}/mot-de-passe", {}),
        (f"/equipe/{other}/retirer", {"confirm_login": "luc"}),
    ]
    for url, data in attempts:
        page = marie.post(url, data=data)
        assert "ne peut pas valider" in page.text and "<code>" not in page.text, url
    luc = team.members.get(uuid.UUID(other))
    assert luc.role is MemberRole.TEAM_MEMBER and luc.must_change and not luc.profile.email
    assert "Ajouter un membre" not in marie.get("/equipe").text
    with pytest.raises(TeamRefusedError):
        team.edit_own(luc, Profile(**FULL), Approval("marie", "team_member"))


def test_expired_temporary_password_and_expired_session(
    app: FastAPI, boss: TestClient, sessions: Sessions
) -> None:
    _, temporary = _invite(boss)
    past = datetime.now(UTC) - timedelta(minutes=1)
    with sessions.begin() as session:
        session.execute(update(Member).values(temporary_until=past).where(Member.login == "marie"))
    assert EXPIRED.replace("'", "&#39;") in _login(_browser(app), "marie", temporary).text
    assert WRONG in _login(_browser(app), "marie", "autre").text
    with sessions.begin() as session:
        session.execute(update(LoginSession).values(expires_at=past))
    assert boss.get("/projects").headers["location"] == "/connexion"


def test_wrong_logins_look_the_same_and_are_limited(app: FastAPI, boss: TestClient) -> None:
    client = _browser(app)
    known, unknown = _login(client, "zaki", "x"), _login(client, "nexiste", "x")
    strip = re.compile(r'value="\w+"')
    assert known.status_code == unknown.status_code == 401 and WRONG in known.text
    assert strip.sub("", known.text) == strip.sub("", unknown.text)
    for _ in range(4):
        _login(client, "zaki", "x")
    blocked = _login(client, "zaki", BOSS_PASSWORD)
    assert TOO_MANY.replace("'", "&#39;") in blocked.text and "set-cookie" not in blocked.headers
    # L'adresse ajoutée par nginx compte; celle inventée par le client, non.
    forged = {"X-Forwarded-For": "9.9.9.9, testclient"}
    data = {"login": "zaki", "password": BOSS_PASSWORD}
    assert client.post("/connexion", data=data, headers=forged).status_code == 401
    elsewhere = {"X-Forwarded-For": "testclient, 9.9.9.9"}
    assert client.post("/connexion", data=data, headers=elsewhere).status_code == 303
    assert boss.get("/projects").status_code == 200


def test_another_site_cannot_submit_and_sign_out_closes_the_session(
    app: FastAPI, boss: TestClient
) -> None:
    evil = {"Origin": "https://pirate.example"}
    for url in ("/equipe", "/connexion", "/deconnexion", "/mot-de-passe", "/ma-fiche"):
        assert boss.post(url, headers=evil).status_code == 403, url
    token = boss.cookies[COOKIE]
    assert boss.post("/deconnexion").headers["location"] == "/connexion"
    replay = _browser(app)
    replay.cookies.set(COOKIE, token)
    assert replay.get("/projects").headers["location"] == "/connexion"


def test_closing_resetting_and_the_last_admin(app: FastAPI, boss: TestClient) -> None:
    member_id, temporary = _invite(boss)
    marie = _settle(app, temporary)
    reset = boss.post(f"/equipe/{member_id}/mot-de-passe").text
    assert "<code>" in reset and marie.get("/projects").headers["location"] == "/connexion"
    boss.post(f"/equipe/{member_id}/acces", data={"role": "team_member"})  # case décochée
    again = re.search(r"<code>([^<]+)", reset)
    assert again and WRONG in _login(_browser(app), "marie", again[1]).text
    page = boss.get("/equipe").text
    own = next(i for i in re.findall(r'href="/equipe/([0-9a-f-]{36})"', page) if i != member_id)
    mine = boss.post(f"/equipe/{own}/acces", data={"role": "team_member", "active": "1"})
    assert "ton propre compte" in mine.text
    assert boss.post(f"/equipe/{own}/retirer", data={"confirm_login": "zaki"}).status_code == 200
    assert boss.get("/projects").status_code == 200
    assert "déjà pris" in boss.post("/equipe", data={"login": "Marie"}).text
    assert "Identifiant invalide" in boss.post("/equipe", data={"login": "a@b.ca"}).text
    assert boss.post(f"/equipe/{uuid.uuid4()}").status_code == 404


def test_last_admin_stays(services: Services) -> None:
    team = _assistant(services).team
    boss = team.members.by_login("zaki")
    assert boss is not None
    other = Approval("autre", "pmo")
    with pytest.raises(ValueError, match="dernier admin"):
        team.remove(boss.id, "zaki", other)
    with pytest.raises(ValueError, match="dernier admin"):
        team.set_access(boss.id, MemberRole.TEAM_MEMBER, True, other)


def test_change_password_asks_for_the_current_one(app: FastAPI, boss: TestClient) -> None:
    new = "lanterne-grise-océan"
    form = {"current": "faux", "password": new, "again": new}
    assert "actuel est incorrect" in boss.post("/mot-de-passe", data=form).text
    different = {"current": BOSS_PASSWORD, "password": new, "again": new + "x"}
    assert "pas identiques" in boss.post("/mot-de-passe", data=different).text
    easy = {"current": BOSS_PASSWORD, "password": "zaki-zaki-zaki", "again": "zaki-zaki-zaki"}
    assert "trop facile" in boss.post("/mot-de-passe", data=easy).text
    form["current"] = BOSS_PASSWORD
    assert boss.post("/mot-de-passe", data=form).status_code == 303
    assert boss.get("/projects").status_code == 200
    assert _login(_browser(app), "zaki", new).status_code == 303


def test_actions_are_assigned_then_the_profile_is_really_erased(
    app: FastAPI, boss: TestClient, services: Services, sessions: Sessions
) -> None:
    assistant = _assistant(services)
    member_id, temporary = _invite(boss)
    marie = _settle(app, temporary)
    project_id = assistant.projects.create("Chantier", "")
    task_id = assistant.tasks.add(project_id, "Poser les coffrages", BOSS, date(2026, 1, 5))
    url = f"/kanban/{task_id}/responsable"
    assert marie.post(url, data={"member": member_id}).status_code == 303
    assert "Marie Tremblay" in boss.get(f"/projects/{project_id}").text
    assert "Poser les coffrages" in marie.get(f"/equipe/{member_id}").text
    stranger = {"member": str(uuid.uuid4())}
    assert "plus dans l&#39;équipe" in marie.post(url, data=stranger).text
    wrong = boss.post(f"/equipe/{member_id}/retirer", data={"confirm_login": "luc"})
    assert "identifiant exact" in wrong.text
    boss.post(f"/equipe/{member_id}/retirer", data={"confirm_login": "marie"})
    assert marie.get("/projects").headers["location"] == "/connexion"
    with sessions() as session:
        assert session.scalar(select(Task.member_id)) is None
        assert session.get(Member, uuid.UUID(member_id)) is None
        rows = session.scalars(select(LoginSession)).all()
        assert all(str(r.member_id) != member_id for r in rows)
    assert "Marie" not in boss.get(f"/projects/{project_id}").text


def test_accounts_off_keeps_nginx_and_closes_if_nginx_is_open(services: Services) -> None:
    services.accounts = None
    client = _browser(create_app(services, frozenset({PUBLIC})))
    zaki = {"X-Remote-User": "zaki"}
    assert client.get("/equipe", headers=zaki).status_code == 200
    assert client.get("/connexion", headers=zaki).status_code == 404
    assert "zaki@exemple.com" in client.get("/equipe", headers=zaki).text
    assert client.get("/ma-fiche", headers=zaki).status_code == 200
    guest = client.get("/equipe", headers={"X-Remote-User": "visiteur"})
    assert "Zaki B" in guest.text and "zaki@exemple.com" not in guest.text
    assert client.get("/ma-fiche", headers={"X-Remote-User": "visiteur"}).status_code == 404
    assert client.get("/projects", headers={"X-Remote-User": "sans-connexion"}).status_code == 503


def test_the_first_admin_is_created_at_the_keyboard_only(
    monkeypatch: pytest.MonkeyPatch, sessions: Sessions
) -> None:
    audit = make_audit(sessions)
    cli.create_admin(sessions, audit, "zaki", BOSS_PASSWORD, BOSS_PASSWORD)
    with pytest.raises(ValueError, match="déjà pris"):
        cli.create_admin(sessions, audit, "zaki", BOSS_PASSWORD, BOSS_PASSWORD)
    monkeypatch.setattr("sys.argv", ["cli", "create-admin"])
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    assert cli.main() == 1
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda _: "nora")
    monkeypatch.setattr("getpass.getpass", lambda _: BOSS_PASSWORD)
    monkeypatch.setattr(cli, "open_database", lambda _: sessions)
    monkeypatch.setattr(cli, "AuditLog", lambda *_: audit)
    assert cli.main() == 0
    assert cli.main() == 1
