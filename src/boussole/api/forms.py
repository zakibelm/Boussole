"""Lecture des formulaires, commune aux pages."""

import re
from datetime import date
from decimal import Decimal

from fastapi import Request

from boussole.api.services import Services
from boussole.platform.guardrails.policy import Approval

_AMOUNT = re.compile(r"\d{1,11}([.,]\d{1,2})?")


def signer(request: Request) -> Approval:
    services: Services = request.app.state.services
    return Approval(services.operator_for(request), services.role_for(request))


def parse_date(raw: str) -> date | None:
    try:
        return date.fromisoformat(raw) if raw.strip() else None
    except ValueError:
        raise ValueError("Date invalide : utilise le format AAAA-MM-JJ.") from None


def parse_amount(raw: str) -> Decimal | None:
    """« 12 500,50 » : espaces et virgule acceptés, jamais de montant négatif."""
    compact = re.sub(r"[\s$]", "", raw)
    if not compact:
        return None
    if not _AMOUNT.fullmatch(compact):
        raise ValueError("Montant invalide : écris un nombre en dollars, par exemple 12 500,50.")
    return Decimal(compact.replace(",", "."))


def parse_hours(raw: str) -> Decimal:
    """« 2,5 » ou « 2.5 »."""
    compact = re.sub(r"[\sh]", "", raw.casefold())
    if not _AMOUNT.fullmatch(compact):
        raise ValueError("Écris un nombre d'heures, par exemple 2,5.")
    return Decimal(compact.replace(",", "."))
