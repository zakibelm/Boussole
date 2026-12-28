"""Kanban : une carte par projet, puis les actions dans la page du projet (ADR 0015)."""

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from boussole.api.forms import parse_date, signer
from boussole.api.project_routes import assistant_for, project_view, render
from boussole.core.enums import WorkStatus
from boussole.platform.audit.log import MissingSigningKeyError
from boussole.projects.overview import build_overview
from boussole.projects.tasks import TaskRefusedError

router = APIRouter(prefix="/kanban")
_REFUSALS = (ValueError, TaskRefusedError, MissingSigningKeyError)


@router.get("", response_class=HTMLResponse)
def kanban_page(request: Request) -> HTMLResponse:
    overview = build_overview(assistant_for(request).projects, date.today())
    return render(request, "kanban.html", overview=overview)


@router.post("")
def add(
    request: Request,
    project_id: Annotated[uuid.UUID, Form()],
    title: Annotated[str, Form()] = "",
    due: Annotated[str, Form()] = "",
) -> Response:
    assistant = assistant_for(request)
    try:
        assistant.projects.get(project_id)
    except KeyError:
        raise HTTPException(404, "Projet inconnu") from None
    try:
        assistant.tasks.add(project_id, title, signer(request), parse_date(due))
    except _REFUSALS as exc:
        return project_view(request, project_id, error=str(exc), draft=title)
    return _back(project_id)


@router.post("/{task_id}")
def move(
    request: Request,
    task_id: uuid.UUID,
    seen: Annotated[WorkStatus, Form()],
    to: Annotated[WorkStatus, Form()],
) -> Response:
    project_id = _project_of(request, task_id)
    try:
        assistant_for(request).tasks.move(task_id, seen, to, signer(request))
    except _REFUSALS as exc:
        return project_view(request, project_id, error=str(exc))
    return _back(project_id)


@router.post("/{task_id}/plan")
def plan(
    request: Request,
    task_id: uuid.UUID,
    start: Annotated[str, Form()] = "",
    due: Annotated[str, Form()] = "",
) -> Response:
    project_id = _project_of(request, task_id)
    try:
        assistant_for(request).tasks.plan(
            task_id, parse_date(start), parse_date(due), signer(request)
        )
    except _REFUSALS as exc:
        return project_view(request, project_id, error=str(exc))
    return _back(project_id)


@router.post("/{task_id}/responsable")
def assign(request: Request, task_id: uuid.UUID, member: Annotated[str, Form()] = "") -> Response:
    project_id = _project_of(request, task_id)
    try:
        chosen = uuid.UUID(member) if member else None
        assistant_for(request).tasks.assign(task_id, chosen, signer(request))
    except _REFUSALS as exc:
        return project_view(request, project_id, error=str(exc))
    return _back(project_id)


def _project_of(request: Request, task_id: uuid.UUID) -> uuid.UUID:
    try:
        return assistant_for(request).projects.tasks.get(task_id).project_id
    except KeyError:
        raise HTTPException(404, "Action inconnue") from None


def _back(project_id: uuid.UUID) -> RedirectResponse:
    return RedirectResponse(f"/projects/{project_id}#kanban", status_code=303)
