"""Suivi visuel : dates, Gantt, coûts et rapport, calculés sur les données saisies."""

import uuid
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from boussole.core.database import add_missing_columns, make_engine
from boussole.core.enums import WorkStatus
from boussole.core.models import Base
from boussole.platform.guardrails.policy import Approval
from boussole.projects.assistant import ProjectAssistant
from boussole.projects.costs import CostRefusedError
from boussole.projects.load import ProjectsFile, load_projects
from boussole.projects.tasks import TaskView
from boussole.projects.timeline import portfolio_gantt, rhythm, span, task_gantt, upcoming
from tests.integration.test_kanban import (  # noqa: F401
    DOING,
    DONE,
    TODO,
    ZAKI,
    assistant,
    client,
    project_id,
    services,
    sessions,
)

DAY = timedelta(days=1)
TODAY = date(2026, 12, 27)
WAITING = WorkStatus.WAITING


def _task(status: WorkStatus, start: int | None, due: int | None, done: int | None) -> TaskView:
    def day(offset: int | None) -> date | None:
        return None if offset is None else TODAY + offset * DAY

    pid = uuid.UUID(int=1)
    return TaskView(uuid.uuid4(), pid, "P", "T", status, day(due), day(start), day(done))


@pytest.mark.parametrize(
    ("task", "expected"),
    [
        (_task(TODO, None, None, None), None),
        (_task(TODO, None, 5, None), (5, 5)),
        (_task(DOING, -3, None, None), (-3, 0)),
        (_task(DOING, -9, -2, None), (-9, 0)),  # en retard : la barre continue
        (_task(WAITING, -3, 4, None), (-3, 4)),
        (_task(DONE, -9, -1, -4), (-9, -4)),
        (_task(DONE, None, None, None), None),
        (_task(DONE, 0, None, -4), (-4, -4)),
    ],
)
def test_bars_follow_known_dates_only(task: TaskView, expected: tuple[int, int] | None) -> None:
    found = span(task, TODAY)
    assert found == (None if expected is None else tuple(TODAY + n * DAY for n in expected))


def test_gantt_places_bars_and_counts_what_has_no_date() -> None:
    tasks = [_task(DONE, -9, None, -5), _task(TODO, None, None, None), _task(TODO, 0, 10, None)]
    g = task_gantt(tasks, TODAY)
    assert (len(g.bars), g.undated) == (2, 1)
    assert (g.bars[0].left_pct, g.bars[0].width_pct) == (0, 25)
    assert all(b.left_pct + b.width_pct <= 100.01 for b in g.bars) and g.today_pct == 45
    whole = portfolio_gantt(tasks, TODAY)
    assert (whole.bars[0].start, whole.bars[0].end) == (TODAY - 9 * DAY, TODAY + 10 * DAY)
    assert task_gantt([], TODAY).bars == ()


def test_rhythm_and_deadlines() -> None:
    tasks = [
        _task(DONE, None, None, 0),
        _task(DONE, None, None, -7),
        _task(DONE, None, None, -8),
        _task(TODO, None, 14, None),
        _task(TODO, None, 15, None),
        _task(WAITING, None, -1, None),
    ]
    assert [w.done for w in rhythm(tasks, TODAY)][-2:] == [2, 1]
    assert [t.due_date for t in upcoming(tasks, TODAY)] == [TODAY - DAY, TODAY + 14 * DAY]


def test_moving_a_card_records_the_real_dates(
    assistant: ProjectAssistant,  # noqa: F811
    project_id: uuid.UUID,  # noqa: F811
) -> None:
    tasks, today = assistant.projects.tasks, date.today()
    task_id = assistant.tasks.add(project_id, "A", ZAKI)
    assistant.tasks.move(task_id, TODO, DOING, ZAKI)
    assistant.tasks.move(task_id, DOING, WAITING, ZAKI)
    assert (tasks.get(task_id).start_date, tasks.get(task_id).done_date) == (today, None)
    assistant.tasks.move(task_id, WAITING, DONE, ZAKI)
    assert tasks.get(task_id).done_date == today
    assistant.tasks.move(task_id, DONE, DOING, ZAKI)
    assert tasks.get(task_id).done_date is None
    with pytest.raises(ValueError, match="après le début"):
        assistant.tasks.plan(task_id, today, today - DAY, ZAKI)


def test_costs_are_reserved_and_added_up(
    assistant: ProjectAssistant,  # noqa: F811
    project_id: uuid.UUID,  # noqa: F811
) -> None:
    with pytest.raises(CostRefusedError):
        assistant.costs.add(
            project_id, "Serveur", Decimal(1), Decimal(1), Approval("x", "observer")
        )
    line = assistant.costs.add(project_id, "Serveur", Decimal(100), Decimal(0), ZAKI)
    assistant.costs.update(line, Decimal(100), Decimal(130), ZAKI)
    board = assistant.projects.dashboard(project_id, TODAY)
    assert (board.budget_actual_cad, board.budget_consumed_pct) == (Decimal(130), 130)
    assert assistant.projects.costs.get(line).over
    assistant.costs.remove(line, ZAKI)
    assert not assistant.projects.dashboard(project_id, TODAY).has_costs


def test_the_project_page_is_the_report(
    client: TestClient,  # noqa: F811
    assistant: ProjectAssistant,  # noqa: F811
    project_id: uuid.UUID,  # noqa: F811
) -> None:
    url = f"/projects/{project_id}"
    task_id = assistant.tasks.add(project_id, "Poser <b>", ZAKI)
    late = {"start": "2026-01-01", "due": "2026-01-05"}
    assert "2026-01-01 au 2026-01-05" in client.post(f"/kanban/{task_id}/plan", data=late).text
    bad = {"start": "2026-01-05", "due": "2026-01-01"}
    assert "après le début" in client.post(f"/kanban/{task_id}/plan", data=bad).text
    page = client.post(f"{url}/costs", data={"label": "Béton", "planned": "1 200,50"}).text
    assert "Béton" in page and 'value="1200.50"' in page
    line = assistant.projects.costs.lines(project_id)[0]
    client.post(f"/costs/{line.id}", data={"step": "update", "planned": "10", "actual": "15"})
    assert "dépassé" in client.get(url).text
    assert "Montant invalide" in client.post(f"/costs/{line.id}", data={"planned": "abc"}).text
    assert "Nomme le coût" in client.post(f"{url}/costs", data={"planned": "3"}).text
    form = {"note": "Coffrage", "hours": "2,5", "spent_on": "2026-01-03"}
    assert "2,5 h" in client.post(f"{url}/time", data=form).text
    report = client.get(url).text
    for part in ("Rapport du projet", "Béton", "2,5 h", "en retard", "restante(s)", "2026-01-01"):
        assert part in report
    assert (
        "Poser &lt;b&gt;" in report
        and "nombre d&#39;heures"
        in client.post(f"{url}/time", data={"note": "A", "hours": "-3"}).text
    )
    assert "Dis à quoi" in client.post(f"{url}/time", data={"hours": "1"}).text
    entry = assistant.projects.time.lines(project_id)[0]
    assert "Aucun temps saisi" in client.post(f"/time/{entry.id}/remove").text
    assert client.post(f"/time/{entry.id}/remove").status_code == 404
    assert "Chantier" in client.get("/gantt").text and "Béton" not in client.get("/costs").text
    assert "Échéances" in client.get("/projects").text
    client.post(f"/costs/{line.id}", data={"step": "remove"})
    assert "Aucune dépense saisie" in client.get(url).text


def test_unknown_or_unauthorised(
    client: TestClient,  # noqa: F811
    project_id: uuid.UUID,  # noqa: F811
) -> None:
    other = uuid.uuid4()
    for url in (
        f"/projects/{other}/costs",
        f"/projects/{other}/time",
        f"/costs/{other}",
        f"/kanban/{other}/plan",
    ):
        assert client.post(url, data={"label": "A", "planned": "1"}).status_code == 404
    guest = {"X-Remote-User": "visiteur"}
    form = {"label": "Intrus", "planned": "1"}
    refused = client.post(f"/projects/{project_id}/costs", data=form, headers=guest).text
    timed = client.post(
        f"/projects/{project_id}/time", data={"note": "A", "hours": "1"}, headers=guest
    )
    assert "ne peut pas valider" in timed.text
    assert "ne peut pas valider" in refused and "Aucune dépense saisie" in refused


def test_loading_completes_missing_dates_without_replacing(
    assistant: ProjectAssistant,  # noqa: F811
    project_id: uuid.UUID,  # noqa: F811
) -> None:
    first = assistant.tasks.add(project_id, "A", ZAKI, status=DONE)
    second = assistant.tasks.add(project_id, "B", ZAKI, TODAY)
    tasks = [
        {"title": "A", "status": "done", "start": "2026-12-01", "done": "2026-12-03"},
        {"title": "B", "start": "2026-12-01"},
    ]
    costs = [{"label": "Serveur", "planned": "62.76", "actual": "62.76"}]
    hours = [{"note": "Estimation", "hours": 12, "on": "2026-12-27"}]
    data = ProjectsFile.model_validate(
        {"projects": [{"name": "Chantier", "tasks": tasks, "costs": costs, "hours": hours}]}
    )
    added = load_projects(assistant, data, ZAKI, write=True)
    assert (added["dates"], added["coûts"], added["temps"], added["actions"]) == (1, 1, 1, 0)
    repo = assistant.projects.tasks
    assert repo.get(first).done_date == date(2026, 12, 3)
    assert (repo.get(second).start_date, repo.get(second).due_date) == (None, TODAY)
    assert load_projects(assistant, data, ZAKI, write=True).total() == 0


def test_an_older_database_receives_the_new_columns(tmp_path: Path) -> None:
    engine = make_engine(f"sqlite:///{tmp_path / 'ancienne.db'}")
    Base.metadata.create_all(engine)
    with engine.begin() as c:
        c.execute(text("ALTER TABLE tasks DROP COLUMN start_date"))
        c.execute(text("ALTER TABLE tasks DROP COLUMN done_date"))
        c.execute(
            text("INSERT INTO tasks (id, project_id, title, status) VALUES ('1', '2', 'A', 'todo')")
        )
    add_missing_columns(engine)
    add_missing_columns(engine)
    assert {"start_date", "done_date"} <= {c["name"] for c in inspect(engine).get_columns("tasks")}
    with engine.begin() as c:
        assert c.scalar(text("SELECT title FROM tasks")) == "A"
        c.execute(text("ALTER TABLE budget_lines DROP COLUMN actual_cad"))
    with pytest.raises(RuntimeError, match="Migration requise"):
        add_missing_columns(engine)
