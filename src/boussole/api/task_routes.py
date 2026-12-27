"""Kanban : les actions à faire d'un projet, ou de tous les projets (ADR 0012)."""

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from boussole.api.forms import parse_date, signer
from boussole.api.project_routes import assistant_for, render
from boussole.core.enums import WorkStatus
from boussole.platform.audit.log import MissingSigningKeyError
from boussole.projects.tasks import TaskRefusedError

router = APIRouter(prefix="/kanban")
_REFUSALS = (ValueError, TaskRefusedError, MissingSigningKeyError)


@router.get("", response_class=HTMLResponse)
def kanban_page(request: Request, project: str = "") -> HTMLResponse:
    return _page(request, project)


@router.post("")
def add(
    request: Request,
    project_id: Annotated[uuid.UUID, Form()],
    title: Annotated[str, Form()] = "",
    due: Annotated[str, Form()] = "",
    back: Annotated[str, Form()] = "",
) -> Response:
    assistant = assistant_for(request)
    try:
        assistant.projects.get(project_id)
    except KeyError:
        raise HTTPException(404, "Projet inconnu") from None
    try:
        assistant.tasks.add(project_id, title, signer(request), parse_date(due))
    except _REFUSALS as exc:
        return _page(request, str(project_id), error=str(exc), draft={"title": title, "due": due})
    return _return(project_id, back)


@router.post("/{task_id}")
def move(
    request: Request,
    task_id: uuid.UUID,
    seen: Annotated[WorkStatus, Form()],
    to: Annotated[WorkStatus, Form()],
    back: Annotated[str, Form()] = "",
) -> Response:
    desk = assistant_for(request).tasks
    try:
        project_id = desk.tasks.get(task_id).project_id
    except KeyError:
        raise HTTPException(404, "Action inconnue") from None
    try:
        desk.move(task_id, seen, to, signer(request))
    except _REFUSALS as exc:
        return _page(request, "" if back == "all" else str(project_id), error=str(exc))
    return _return(project_id, back)


@router.post("/{task_id}/plan")
def plan(
    request: Request,
    task_id: uuid.UUID,
    start: Annotated[str, Form()] = "",
    due: Annotated[str, Form()] = "",
) -> Response:
    desk = assistant_for(request).tasks
    try:
        project_id = desk.tasks.get(task_id).project_id
    except KeyError:
        raise HTTPException(404, "Action inconnue") from None
    try:
        desk.plan(task_id, parse_date(start), parse_date(due), signer(request))
    except _REFUSALS as exc:
        return _page(request, str(project_id), error=str(exc))
    return _return(project_id, "project")


def _return(project_id: uuid.UUID, back: str) -> RedirectResponse:
    """Revenir au tableau d'où vient le clic; jamais une adresse fournie par le formulaire."""
    pages = {"all": "/kanban", "project": f"/projects/{project_id}#kanban"}
    return RedirectResponse(pages.get(back, f"/kanban?project={project_id}"), status_code=303)


def _page(request: Request, project: str, **extra: object) -> HTMLResponse:
    projects = assistant_for(request).projects
    selected = next((p for p in projects.all() if str(p.id) == project), None)
    if project and selected is None:
        raise HTTPException(404, "Projet inconnu")
    return render(
        request,
        "kanban.html",
        columns=projects.tasks.board(selected.id if selected else None),
        projects=sorted(projects.all(), key=lambda p: p.name.casefold()),
        selected=selected,
        today=date.today(),
        **{"draft": {}, **extra},
    )
