"""Connexion par compte et fiche personnelle (ADR 0017)."""

from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

from boussole.api.forms import signer
from boussole.api.project_routes import assistant_for, render
from boussole.api.services import Services
from boussole.platform.audit.log import MissingSigningKeyError
from boussole.team.accounts import SESSION_DAYS, Accounts, LoginRefusedError
from boussole.team.members import MemberView, Profile, TeamRefusedError

COOKIE = "z12pm_session"
SIGN_IN, PASSWORD, PROFILE, SIGN_OUT = "/connexion", "/mot-de-passe", "/ma-fiche", "/deconnexion"
OPEN_PATHS = frozenset({SIGN_IN, "/health"})
# Identité que nginx envoie quand il ne demande plus de mot de passe lui-même
NO_PROXY_LOGIN = "sans-connexion"
_REFUSALS = (ValueError, TeamRefusedError, LoginRefusedError, MissingSigningKeyError)

router = APIRouter()


async def require_account(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Comptes allumés : aucune page sans connexion. Un nouveau compte n'atteint que son mot de
    passe et sa fiche. Comptes éteints : l'identité vient de nginx, comme avant."""
    services: Services = request.app.state.services
    path = request.url.path
    if services.accounts is None:
        if request.headers.get("x-remote-user", "").strip() == NO_PROXY_LOGIN and path != "/health":
            # nginx n'exige plus de mot de passe et l'application non plus : tout fermer.
            return PlainTextResponse("Z12 PM est fermé : aucune connexion n'est active.", 503)
        return await call_next(request)
    if path in OPEN_PATHS or path.startswith("/static/"):
        return await call_next(request)
    token = request.cookies.get(COOKIE, "")
    member = await run_in_threadpool(services.accounts.who, token) if token else None
    if member is None:
        return _to(SIGN_IN)
    request.state.member = member
    if path not in (PASSWORD, PROFILE, SIGN_OUT):
        if member.must_change:
            return _to(PASSWORD)
        if not member.profile.complete:
            return _to(PROFILE)
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get(SIGN_IN, response_class=HTMLResponse)
def sign_in_page(request: Request) -> HTMLResponse:
    _accounts(request)
    return _alone(request, "connexion.html")


@router.post(SIGN_IN)
def sign_in(
    request: Request,
    login: Annotated[str, Form()] = "",
    password: Annotated[str, Form()] = "",
) -> Response:
    accounts = _accounts(request)
    try:
        token = accounts.sign_in(login, password, _address(request))
    except LoginRefusedError as exc:
        page = _alone(request, "connexion.html", error=str(exc), login=login[:60])
        page.status_code = 401
        return page
    _close_current(request, accounts)
    return _with_cookie(_to("/projects"), accounts, token)


@router.post(SIGN_OUT)
def sign_out(request: Request) -> Response:
    accounts = _accounts(request)
    _close_current(request, accounts)
    response = _to(SIGN_IN)
    response.delete_cookie(COOKIE, path="/")
    return response


@router.get(PASSWORD, response_class=HTMLResponse)
def password_page(request: Request) -> HTMLResponse:
    _accounts(request)
    return _alone(request, "mot_de_passe.html", member=_me(request))


@router.post(PASSWORD)
def change_password(
    request: Request,
    current: Annotated[str, Form()] = "",
    password: Annotated[str, Form()] = "",
    again: Annotated[str, Form()] = "",
) -> Response:
    accounts, member = _accounts(request), _me(request)
    try:
        if not member.must_change:  # sinon il vient de taper son mot de passe temporaire
            accounts.check_password(member, current, _address(request))
        assistant_for(request).team.change_own_password(member, password, again, signer(request))
    except _REFUSALS as exc:
        return _alone(request, "mot_de_passe.html", member=member, error=str(exc))
    return _with_cookie(_to(PROFILE), accounts, accounts.open(member.id))


@router.get(PROFILE, response_class=HTMLResponse)
def profile_page(request: Request) -> HTMLResponse:
    member = _me(request)
    return _alone(request, "ma_fiche.html", member=member, profile=member.profile)


@router.post(PROFILE)
def write_profile(
    request: Request,
    first_name: Annotated[str, Form()] = "",
    last_name: Annotated[str, Form()] = "",
    email: Annotated[str, Form()] = "",
    phone: Annotated[str, Form()] = "",
) -> Response:
    member, profile = _me(request), Profile(first_name, last_name, email, phone)
    try:
        assistant_for(request).team.edit_own(member, profile, signer(request))
    except _REFUSALS as exc:
        return _alone(request, "ma_fiche.html", member=member, profile=profile, error=str(exc))
    return _to("/equipe")


def _accounts(request: Request) -> Accounts:
    services: Services = request.app.state.services
    if services.accounts is None:
        raise HTTPException(404, "La connexion par compte n'est pas active.")
    return services.accounts


def _me(request: Request) -> MemberView:
    """La fiche de la personne connectée, par l'application ou par nginx."""
    services: Services = request.app.state.services
    member = assistant_for(request).team.members.by_login(services.operator_for(request))
    if member is None:
        raise HTTPException(404, "Ce compte n'a pas de fiche : l'admin doit l'ajouter à l'équipe.")
    return member


def _alone(request: Request, name: str, **context: object) -> HTMLResponse:
    response = render(request, name, **context)
    response.headers["Cache-Control"] = "no-store"
    return response


def _address(request: Request) -> str:
    """Dernière adresse de X-Forwarded-For : la seule que nginx ajoute lui-même."""
    forwarded = request.headers.get("x-forwarded-for", "").rpartition(",")[2].strip()
    return forwarded or (request.client.host if request.client else "")


def _close_current(request: Request, accounts: Accounts) -> None:
    if token := request.cookies.get(COOKIE):
        accounts.close(token)


def _with_cookie(response: Response, accounts: Accounts, token: str) -> Response:
    response.set_cookie(
        COOKIE,
        token,
        max_age=SESSION_DAYS * 86400,
        path="/",
        secure=accounts.secure_cookie,
        httponly=True,
        samesite="lax",
    )
    return response


def _to(path: str) -> RedirectResponse:
    return RedirectResponse(path, status_code=303, headers={"Cache-Control": "no-store"})
