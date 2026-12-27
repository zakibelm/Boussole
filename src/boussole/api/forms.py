"""Lecture des formulaires, commune aux pages."""

from datetime import date

from fastapi import Request

from boussole.api.services import Services
from boussole.platform.guardrails.policy import Approval


def signer(request: Request) -> Approval:
    services: Services = request.app.state.services
    return Approval(services.operator_for(request), services.role_for(request))


def parse_date(raw: str) -> date | None:
    try:
        return date.fromisoformat(raw) if raw.strip() else None
    except ValueError:
        raise ValueError("Date invalide : utilise le format AAAA-MM-JJ.") from None
