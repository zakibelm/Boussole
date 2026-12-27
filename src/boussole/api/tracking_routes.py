"""Suivi visuel : Gantt, coûts et temps investi (ADR 0014 et 0015)."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from boussole.api.forms import parse_amount, parse_date, parse_hours, signer
from boussole.api.project_routes import assistant_for, project_view, render
from boussole.platform.audit.log import MissingSigningKeyError
from boussole.projects.costs import CostRefusedError
from boussole.projects.overview import build_overview
from boussole.projects.time_spent import TimeRefusedError
from boussole.projects.timeline import portfolio_gantt

router = APIRouter()
_REFUSALS = (ValueError, CostRefusedError, TimeRefusedError, MissingSigningKeyError)


@router.get("/gantt", response_class=HTMLResponse)
def gantt_page(request: Request) -> HTMLResponse:
    tasks = assistant_for(request).projects.tasks.list()
    return render(request, "gantt.html", gantt=portfolio_gantt(tasks, date.today()))


@router.get("/costs", response_class=HTMLResponse)
def costs_page(request: Request) -> HTMLResponse:
    lines = build_overview(assistant_for(request).projects, date.today()).lines
    boards = [line.board for line in lines]
    amounts = [a for b in boards for a in (b.budget_planned_cad, b.budget_actual_cad)]
    return render(
        request,
        "costs.html",
        lines=sorted(lines, key=lambda x: (-x.board.budget_actual_cad, x.project.name.casefold())),
        planned=sum((b.budget_planned_cad for b in boards), Decimal(0)),
        actual=sum((b.budget_actual_cad for b in boards), Decimal(0)),
        without=sum(not b.has_costs for b in boards),
        top=max(amounts, default=Decimal(0)),
    )


@router.post("/projects/{project_id}/costs")
def add_cost(
    request: Request,
    project_id: uuid.UUID,
    label: Annotated[str, Form()] = "",
    planned: Annotated[str, Form()] = "",
    actual: Annotated[str, Form()] = "",
) -> Response:
    assistant = assistant_for(request)
    try:
        assistant.projects.get(project_id)
    except KeyError:
        raise HTTPException(404, "Projet inconnu") from None
    try:
        assistant.costs.add(project_id, label, _money(planned), _money(actual), signer(request))
    except _REFUSALS as exc:
        return project_view(request, project_id, error=str(exc))
    return _back(project_id)


@router.post("/costs/{line_id}")
def change_cost(
    request: Request,
    line_id: uuid.UUID,
    step: Annotated[str, Form()] = "update",
    planned: Annotated[str, Form()] = "",
    actual: Annotated[str, Form()] = "",
) -> Response:
    desk = assistant_for(request).costs
    try:
        project_id = desk.costs.get(line_id).project_id
    except KeyError:
        raise HTTPException(404, "Coût inconnu") from None
    try:
        if step == "remove":
            desk.remove(line_id, signer(request))
        else:
            desk.update(line_id, _money(planned), _money(actual), signer(request))
    except _REFUSALS as exc:
        return project_view(request, project_id, error=str(exc))
    return _back(project_id)


@router.post("/projects/{project_id}/time")
def add_time(
    request: Request,
    project_id: uuid.UUID,
    hours: Annotated[str, Form()] = "",
    note: Annotated[str, Form()] = "",
    spent_on: Annotated[str, Form()] = "",
) -> Response:
    assistant = assistant_for(request)
    try:
        assistant.projects.get(project_id)
    except KeyError:
        raise HTTPException(404, "Projet inconnu") from None
    try:
        day = parse_date(spent_on) or date.today()
        assistant.time.add(project_id, day, parse_hours(hours), note, signer(request))
    except _REFUSALS as exc:
        return project_view(request, project_id, error=str(exc))
    return _back(project_id, "temps")


@router.post("/time/{line_id}/remove")
def remove_time(request: Request, line_id: uuid.UUID) -> Response:
    desk = assistant_for(request).time
    try:
        project_id = desk.time.get(line_id).project_id
    except KeyError:
        raise HTTPException(404, "Temps inconnu") from None
    try:
        desk.remove(line_id, signer(request))
    except _REFUSALS as exc:
        return project_view(request, project_id, error=str(exc))
    return _back(project_id, "temps")


def _money(raw: str) -> Decimal:
    return parse_amount(raw) or Decimal(0)


def _back(project_id: uuid.UUID, section: str = "couts") -> RedirectResponse:
    return RedirectResponse(f"/projects/{project_id}#{section}", status_code=303)
