"""Pages Projets : liste, création, avancement et Kanban de chaque projet.

Le choix d'une approche et les questions au PMO ne sont plus affichés (ADR 0012); leurs
adresses restent, avec les mêmes garde-fous.
"""

import uuid
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from boussole.agents.answer import AnswerRefusedError, MissingApiKeyError
from boussole.api.forms import signer
from boussole.api.services import OBSERVER, Services
from boussole.core.enums import Approach, WorkStatus
from boussole.platform.audit.log import MissingSigningKeyError
from boussole.platform.llm_gateway.budget import BudgetExceededError
from boussole.platform.llm_gateway.port import GatewayError
from boussole.projects.assistant import DecisionRefusedError, ProjectAssistant, Signer
from boussole.projects.lifecycle import ProjectRefusedError
from boussole.projects.overview import build_overview
from boussole.projects.tasks import TaskView
from boussole.projects.timeline import first_day, rhythm, task_gantt, upcoming

router = APIRouter(prefix="/projects")
_AI_ERRORS = (
    MissingApiKeyError,
    BudgetExceededError,
    GatewayError,
    AnswerRefusedError,
    DecisionRefusedError,
)


def assistant_for(request: Request) -> ProjectAssistant:
    services: Services = request.app.state.services
    if services.projects is None:
        raise HTTPException(503, "Projets indisponibles")
    return services.projects


def render(request: Request, name: str, **context: Any) -> HTMLResponse:
    templates: Jinja2Templates = request.app.state.templates
    services: Services = request.app.state.services
    context.setdefault("operator", services.operator_for(request))
    context.setdefault("accounts_on", services.accounts is not None)
    return templates.TemplateResponse(request, name, context)


def _error(exc: Exception) -> str:
    if isinstance(exc, MissingSigningKeyError):
        return "Clé de signature du journal absente : un humain doit la créer (init-key)."
    return str(exc)


def _require_role(request: Request) -> None:
    """Un compte sans rôle déclaré lit seulement."""
    services: Services = request.app.state.services
    if services.role_for(request) == OBSERVER:
        raise HTTPException(403, "Lecture seule : ce compte n'a pas de rôle dans Z12 PM.")


HAS_ROLE = [Depends(_require_role)]


@router.get("", response_class=HTMLResponse)
def projects_page(request: Request) -> HTMLResponse:
    return _projects(request)


@router.post("", dependencies=HAS_ROLE)
def create_project(
    request: Request, name: Annotated[str, Form()], description: Annotated[str, Form()] = ""
) -> Response:
    assistant = assistant_for(request)
    try:
        project_id = assistant.projects.create(name, description)
    except ValueError as exc:
        return _projects(request, error=str(exc))
    return RedirectResponse(f"/projects/{project_id}", status_code=303)


@router.get("/{project_id}", response_class=HTMLResponse)
def project_page(request: Request, project_id: uuid.UUID) -> HTMLResponse:
    return project_view(request, project_id)


@router.post("/{project_id}/edit")
def edit(
    request: Request,
    project_id: uuid.UUID,
    name: Annotated[str, Form()] = "",
    description: Annotated[str, Form()] = "",
) -> Response:
    desk = assistant_for(request).lifecycle
    try:
        desk.edit(project_id, name, description, signer(request))
    except KeyError:
        raise HTTPException(404, "Projet inconnu") from None
    except (ValueError, ProjectRefusedError, MissingSigningKeyError) as exc:
        return project_view(request, project_id, error=_error(exc))
    return RedirectResponse(f"/projects/{project_id}", status_code=303)


@router.post("/{project_id}/remove")
def remove(
    request: Request, project_id: uuid.UUID, confirm_name: Annotated[str, Form()] = ""
) -> Response:
    desk = assistant_for(request).lifecycle
    try:
        desk.remove(project_id, confirm_name, signer(request))
    except KeyError:
        raise HTTPException(404, "Projet inconnu") from None
    except (ValueError, ProjectRefusedError, MissingSigningKeyError) as exc:
        return project_view(request, project_id, error=_error(exc))
    return RedirectResponse("/projects", status_code=303)


@router.post("/{project_id}/approach", response_class=HTMLResponse, dependencies=HAS_ROLE)
def propose(request: Request, project_id: uuid.UUID) -> HTMLResponse:
    try:
        assistant_for(request).propose_approach(project_id)
    except KeyError:
        raise HTTPException(404, "Projet inconnu") from None
    except (*_AI_ERRORS, MissingSigningKeyError) as exc:
        return project_view(request, project_id, error=f"Proposition impossible : {_error(exc)}")
    return project_view(request, project_id, notice="Nouvelle proposition du sélecteur.")


@router.post("/{project_id}/decisions/{decision_id}", response_class=HTMLResponse)
def decide(
    request: Request,
    project_id: uuid.UUID,
    decision_id: uuid.UUID,
    verdict: Annotated[str, Form()],
    approach: Annotated[Approach, Form()] = Approach.UNDECIDED,
    reason: Annotated[str, Form()] = "",
) -> HTMLResponse:
    assistant = assistant_for(request)
    services: Services = request.app.state.services
    person = Signer(services.operator_for(request), services.role_for(request))
    try:
        if verdict == "reject":
            assistant.reject(project_id, decision_id, reason, person)
        else:
            assistant.decide(project_id, decision_id, approach, reason, person)
    except KeyError:
        raise HTTPException(404, "Décision inconnue") from None
    except (ValueError, DecisionRefusedError, MissingSigningKeyError) as exc:
        return project_view(request, project_id, error=_error(exc))
    return project_view(request, project_id, notice="Décision enregistrée et journalisée.")


@router.post("/{project_id}/ask", response_class=HTMLResponse, dependencies=HAS_ROLE)
def ask(
    request: Request,
    project_id: uuid.UUID,
    question: Annotated[str, Form()],
    agent: Annotated[str, Form()] = "selector",
) -> HTMLResponse:
    try:
        answer = assistant_for(request).ask(project_id, agent, question)
    except KeyError:
        raise HTTPException(404, "Projet inconnu") from None
    except (ValueError, *_AI_ERRORS, MissingSigningKeyError) as exc:
        return render(request, "_answer.html", error=_error(exc))
    return render(request, "_answer.html", answer=answer, question=question)


def _projects(request: Request, **extra: Any) -> HTMLResponse:
    projects, today = assistant_for(request).projects, date.today()
    tasks = projects.tasks.list()
    open_tasks: dict[uuid.UUID, list[TaskView]] = {}
    for task in tasks:
        if task.status not in (WorkStatus.DONE, WorkStatus.CANCELLED):
            open_tasks.setdefault(task.project_id, []).append(task)
    return render(
        request,
        "projects.html",
        overview=build_overview(projects, today),
        upcoming=upcoming(tasks, today),
        open_tasks=open_tasks,
        today=today,
        **extra,
    )


def project_view(request: Request, project_id: uuid.UUID, **extra: Any) -> HTMLResponse:
    assistant = assistant_for(request)
    try:
        project = assistant.projects.get(project_id)
    except KeyError:
        raise HTTPException(404, "Projet inconnu") from None
    today = date.today()
    tasks = assistant.projects.tasks.list(project_id)
    lines = build_overview(assistant.projects, today).lines
    line = next(x for x in lines if x.project.id == project_id)
    return render(
        request,
        "project.html",
        project=project,
        line=line,
        board=line.board,
        obstacles=assistant.projects.obstacles.active(project_id),
        columns=assistant.projects.tasks.board(project_id),
        members=[m for m in assistant.team.members.list() if m.active],
        today=today,
        gantt=task_gantt(tasks, today),
        weeks=rhythm(tasks, today),
        costs=assistant.projects.costs.lines(project_id),
        times=assistant.projects.time.lines(project_id),
        started=first_day(tasks, today),
        can_remove=signer(request).role == "pmo",
        **extra,
    )
