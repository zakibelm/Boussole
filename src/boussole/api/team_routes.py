"""Page Équipe : qui est là, comment le joindre, ce qui est fait et pas encore fait (ADR 0017)."""

import uuid
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from boussole.api.forms import signer
from boussole.api.project_routes import assistant_for, render
from boussole.api.services import OBSERVER, Services
from boussole.core.enums import MemberRole, WorkStatus
from boussole.platform.audit.log import MissingSigningKeyError
from boussole.projects.tasks import TaskView
from boussole.team.members import ROLE_LABELS, TEMPORARY_DAYS, Profile, TeamDesk, TeamRefusedError

router = APIRouter(prefix="/equipe")
_REFUSALS = (ValueError, TeamRefusedError, MissingSigningKeyError)


@router.get("", response_class=HTMLResponse)
def team_page(request: Request) -> HTMLResponse:
    return _team(request)


@router.post("")
def add(
    request: Request,
    login: Annotated[str, Form()] = "",
    role: Annotated[MemberRole, Form()] = MemberRole.TEAM_MEMBER,
    first_name: Annotated[str, Form()] = "",
    last_name: Annotated[str, Form()] = "",
) -> Response:
    profile = Profile(first_name, last_name)
    try:
        member_id, password = _desk(request).add(login, role, profile, signer(request))
    except _REFUSALS as exc:
        return _team(request, error=str(exc))
    return _member(request, member_id, password=password)


@router.get("/{member_id}", response_class=HTMLResponse)
def member_page(request: Request, member_id: uuid.UUID) -> HTMLResponse:
    return _member(request, member_id)


@router.post("/{member_id}")
def edit(
    request: Request,
    member_id: uuid.UUID,
    first_name: Annotated[str, Form()] = "",
    last_name: Annotated[str, Form()] = "",
    email: Annotated[str, Form()] = "",
    phone: Annotated[str, Form()] = "",
) -> Response:
    _known(request, member_id)
    try:
        profile = Profile(first_name, last_name, email, phone)
        _desk(request).edit(member_id, profile, signer(request))
    except _REFUSALS as exc:
        return _member(request, member_id, error=str(exc))
    return _back(member_id)


@router.post("/{member_id}/acces")
def access(
    request: Request,
    member_id: uuid.UUID,
    role: Annotated[MemberRole, Form()],
    active: Annotated[bool, Form()] = False,
) -> Response:
    _known(request, member_id)
    try:
        _desk(request).set_access(member_id, role, active, signer(request))
    except _REFUSALS as exc:
        return _member(request, member_id, error=str(exc))
    return _back(member_id)


@router.post("/{member_id}/mot-de-passe", response_class=HTMLResponse)
def reset_password(request: Request, member_id: uuid.UUID) -> HTMLResponse:
    _known(request, member_id)
    try:
        password = _desk(request).reset_password(member_id, signer(request))
    except _REFUSALS as exc:
        return _member(request, member_id, error=str(exc))
    return _member(request, member_id, password=password)


@router.post("/{member_id}/retirer")
def remove(
    request: Request, member_id: uuid.UUID, confirm_login: Annotated[str, Form()] = ""
) -> Response:
    _known(request, member_id)
    try:
        _desk(request).remove(member_id, confirm_login, signer(request))
    except _REFUSALS as exc:
        return _member(request, member_id, error=str(exc))
    return RedirectResponse("/equipe", status_code=303)


def _desk(request: Request) -> TeamDesk:
    return assistant_for(request).team


def _known(request: Request, member_id: uuid.UUID) -> None:
    try:
        _desk(request).members.get(member_id)
    except KeyError:
        raise HTTPException(404, "Membre inconnu") from None


def _split(tasks: list[TaskView]) -> tuple[list[TaskView], list[TaskView]]:
    """Fait, puis pas encore fait; les actions retirées ne comptent pas."""
    done = [t for t in tasks if t.status is WorkStatus.DONE]
    left = [t for t in tasks if t.status not in (WorkStatus.DONE, WorkStatus.CANCELLED)]
    return done, left


def _context(request: Request) -> dict[str, Any]:
    services: Services = request.app.state.services
    role = services.role_for(request)
    return {
        "admin": role == MemberRole.PMO,
        "reachable": role != OBSERVER,  # un compte sans rôle ne lit pas les coordonnées
        "roles": ROLE_LABELS,
        "me": services.operator_for(request),
        "today": date.today(),
    }


def _team(request: Request, **extra: Any) -> HTMLResponse:
    assistant = assistant_for(request)
    tasks = assistant.projects.tasks.list()
    team = [
        (m, *_split([t for t in tasks if t.member_id == m.id]))
        for m in assistant.team.members.list()
    ]
    free = len(_split([t for t in tasks if t.member_id is None])[1])
    return render(request, "equipe.html", team=team, free=free, **_context(request), **extra)


def _member(request: Request, member_id: uuid.UUID, **extra: Any) -> HTMLResponse:
    assistant = assistant_for(request)
    try:
        member = assistant.team.members.get(member_id)
    except KeyError:
        raise HTTPException(404, "Membre inconnu") from None
    done, left = _split([t for t in assistant.projects.tasks.list() if t.member_id == member_id])
    page = render(
        request,
        "membre.html",
        member=member,
        done=done,
        left=left,
        days=TEMPORARY_DAYS,
        **_context(request),
        **extra,
    )
    page.headers["Cache-Control"] = "no-store"
    return page


def _back(member_id: uuid.UUID) -> RedirectResponse:
    return RedirectResponse(f"/equipe/{member_id}", status_code=303)
