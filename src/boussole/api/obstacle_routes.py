"""Pages Obstacles : qui bloque quoi, depuis quand, et l'histoire de chaque obstacle."""

import re
import uuid
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from boussole.api.forms import parse_date, signer
from boussole.api.project_routes import assistant_for, render
from boussole.core.enums import ObstacleStatus, ObstacleStep
from boussole.platform.audit.log import MissingSigningKeyError
from boussole.projects.obstacles import (
    Move,
    NewObstacle,
    ObstacleRefusedError,
    load_by_holder,
)

router = APIRouter(prefix="/obstacles")
_REFUSALS = (ValueError, ObstacleRefusedError, MissingSigningKeyError)
_AMOUNT = re.compile(r"\d{1,11}([.,]\d{1,2})?")


@router.get("", response_class=HTMLResponse)
def obstacles_page(
    request: Request, project: str = "", holder: str = "", show: str = "active"
) -> HTMLResponse:
    return _list(request, project, holder, show)


@router.post("")
def report(
    request: Request,
    project_id: Annotated[uuid.UUID, Form()],
    title: Annotated[str, Form()] = "",
    holder: Annotated[str, Form()] = "",
    blocked_person: Annotated[str, Form()] = "",
    stops_work: Annotated[bool, Form()] = False,
    needed_by: Annotated[str, Form()] = "",
    amount: Annotated[str, Form()] = "",
    note: Annotated[str, Form()] = "",
) -> Response:
    assistant = assistant_for(request)
    try:
        assistant.projects.get(project_id)
    except KeyError:
        raise HTTPException(404, "Projet inconnu") from None
    try:
        new = NewObstacle(
            project_id,
            title,
            holder,
            blocked_person,
            stops_work,
            parse_date(needed_by),
            _amount(amount),
            note,
        )
        obstacle_id = assistant.obstacles.report(new, signer(request))
    except _REFUSALS as exc:
        draft = {
            "title": title,
            "holder": holder,
            "blocked_person": blocked_person,
            "stops_work": stops_work,
            "needed_by": needed_by,
            "amount": amount,
            "note": note,
        }
        return _list(request, str(project_id), "", "active", error=str(exc), draft=draft)
    return RedirectResponse(f"/obstacles/{obstacle_id}", status_code=303)


@router.get("/{obstacle_id}", response_class=HTMLResponse)
def obstacle_page(request: Request, obstacle_id: uuid.UUID) -> HTMLResponse:
    return _detail(request, obstacle_id)


@router.post("/{obstacle_id}")
def move(
    request: Request,
    obstacle_id: uuid.UUID,
    step: Annotated[ObstacleStep, Form()],
    revision: Annotated[int, Form()],
    note: Annotated[str, Form()] = "",
    holder: Annotated[str, Form()] = "",
) -> Response:
    try:
        assistant_for(request).obstacles.move(
            obstacle_id, Move(step, revision, note, holder), signer(request)
        )
    except KeyError:
        raise HTTPException(404, "Obstacle inconnu") from None
    except _REFUSALS as exc:
        return _detail(request, obstacle_id, error=str(exc), note=note, to=holder)
    return RedirectResponse(f"/obstacles/{obstacle_id}", status_code=303)


def _list(request: Request, project: str, holder: str, show: str, **extra: object) -> HTMLResponse:
    projects = assistant_for(request).projects
    scoped = [o for o in projects.obstacles.all() if project in ("", str(o.project_id))]
    shown = [
        o
        for o in scoped
        if (not holder or o.holder == holder) and (show == "all" or o.active != (show == "done"))
    ]
    return render(
        request,
        "obstacles.html",
        obstacles=shown,
        loads=load_by_holder(scoped),
        projects=projects.all(),
        holders=projects.obstacles.holders(),
        selected={"project": project, "holder": holder, "show": show},
        **{"draft": {}, **extra},
    )


def _detail(request: Request, obstacle_id: uuid.UUID, **extra: object) -> HTMLResponse:
    repo = assistant_for(request).projects.obstacles
    try:
        obstacle = repo.get(obstacle_id)
    except KeyError:
        raise HTTPException(404, "Obstacle inconnu") from None
    person = signer(request)
    return render(
        request,
        "obstacle.html",
        o=obstacle,
        history=repo.history(obstacle_id),
        holders=repo.holders(),
        is_open=obstacle.status is ObstacleStatus.OPEN,
        to_confirm=obstacle.status is ObstacleStatus.TO_CONFIRM,
        is_blocked_person=person.approver.casefold() == obstacle.blocked_person.casefold(),
        **extra,
    )


def _amount(raw: str) -> Decimal | None:
    """« 12 500,50 » : espaces et virgule acceptés, jamais de montant négatif."""
    compact = re.sub(r"[\s$]", "", raw)
    if not compact:
        return None
    if not _AMOUNT.fullmatch(compact):
        raise ValueError("Montant invalide : écris un nombre en dollars, par exemple 12 500,50.")
    return Decimal(compact.replace(",", "."))
