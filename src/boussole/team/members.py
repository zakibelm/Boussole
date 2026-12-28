"""Membres de l'équipe : ajoutés par le PMO, chacun remplit sa fiche (ADR 0017).

Le journal garde le repère du membre et l'étape, jamais ses coordonnées ni un mot de passe.
"""

import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session, sessionmaker

from boussole.core.enums import MemberRole
from boussole.core.models import LoginSession, Member, Task
from boussole.platform.guardrails.gate import ActionGate
from boussole.platform.guardrails.policy import ActionRequest, Approval
from boussole.team.passwords import (
    check_new_password,
    hash_password,
    temporary_password,
    verify_password,
)

MANAGE = "manage_team"
REMOVE = "delete_data"
OWN = "edit_own_profile"
AGENT = "domain.resources"  # le domaine dont relève l'équipe, dans le journal d'audit
TEMPORARY_DAYS = 7
ROLE_LABELS = {
    MemberRole.TEAM_MEMBER: "Membre de l'équipe",
    MemberRole.PROJECT_MANAGER: "Chef de projet",
    MemberRole.PMO: "Admin (PMO)",
}
_LOGIN = re.compile(r"[a-z0-9][a-z0-9._-]{1,39}")
_EMAIL = re.compile(r"[^@\s<>\"',;]+@[^@\s<>\"',;]+\.[^@\s<>\"',;]{2,}")
_PHONE = re.compile(r"\+?[0-9][0-9 ().-]{6,24}(?: ?(?:x|poste) ?[0-9]{1,6})?")


class TeamRefusedError(PermissionError):
    """La personne n'a pas le droit de modifier l'équipe."""


@dataclass(frozen=True)
class Profile:
    first_name: str = ""
    last_name: str = ""
    email: str = ""
    phone: str = ""

    @property
    def complete(self) -> bool:
        return all((self.first_name, self.last_name, self.email, self.phone))

    def checked(self) -> "Profile":
        """Champs nettoyés; un champ rempli doit avoir la bonne forme."""
        clean = Profile(*(v.strip() for v in (self.first_name, self.last_name)))
        email, phone = self.email.strip(), self.phone.strip()
        if max(len(clean.first_name), len(clean.last_name)) > 80:
            raise ValueError("Nom ou prénom trop long : 80 caractères au plus.")
        if email and (len(email) > 254 or not _EMAIL.fullmatch(email)):
            raise ValueError("Courriel invalide : écris une adresse comme nom@exemple.com.")
        if phone and not _PHONE.fullmatch(phone):
            raise ValueError("Téléphone invalide : écris un numéro comme 514 555-0123.")
        return Profile(clean.first_name, clean.last_name, email, phone)


@dataclass(frozen=True)
class MemberView:
    id: uuid.UUID
    login: str
    role: MemberRole
    active: bool
    must_change: bool
    profile: Profile

    @property
    def name(self) -> str:
        return f"{self.profile.first_name} {self.profile.last_name}".strip() or self.login

    @property
    def initials(self) -> str:
        return "".join(word[0] for word in self.name.split()[:2]).upper()

    @property
    def role_label(self) -> str:
        return ROLE_LABELS[self.role]


class MemberRepository:
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    def list(self) -> list[MemberView]:
        with self._sessions() as session:
            views = [_view(m) for m in session.scalars(select(Member))]
        return sorted(views, key=lambda m: (not m.active, m.name.casefold()))

    def get(self, member_id: uuid.UUID) -> MemberView:
        with self._sessions() as session:
            return _view(_live(session, member_id))

    def by_login(self, login: str) -> MemberView | None:
        with self._sessions() as session:
            row = session.scalar(select(Member).where(Member.login == login))
            return _view(row) if row else None

    def add(
        self, login: str, role: MemberRole, profile: Profile, password_hash: str, temporary: bool
    ) -> uuid.UUID:
        with self._sessions.begin() as session:
            if session.scalar(select(Member.id).where(Member.login == login)):
                raise ValueError("Cet identifiant est déjà pris.")
            row = Member(login=login, role=role, active=True, password_hash=password_hash)
            _write(row, profile)
            _mark(row, temporary)
            session.add(row)
            session.flush()
            return row.id

    def write_profile(self, member_id: uuid.UUID, profile: Profile) -> uuid.UUID:
        with self._sessions.begin() as session:
            _write(_live(session, member_id), profile)
        return member_id

    def write_access(self, member_id: uuid.UUID, role: MemberRole, active: bool) -> uuid.UUID:
        with self._sessions.begin() as session:
            row = _live(session, member_id)
            if role is not MemberRole.PMO or not active:
                _keep_an_admin(session, row)
            row.role, row.active = role, active
            if not active:
                _sign_out(session, member_id)
        return member_id

    def password_hash(self, member_id: uuid.UUID) -> str:
        with self._sessions() as session:
            return _live(session, member_id).password_hash

    def write_password(
        self, member_id: uuid.UUID, password_hash: str, temporary: bool
    ) -> uuid.UUID:
        """Un nouveau mot de passe ferme toutes les connexions ouvertes de la personne."""
        with self._sessions.begin() as session:
            row = _live(session, member_id)
            row.password_hash = password_hash
            _mark(row, temporary)
            _sign_out(session, member_id)
        return member_id

    def remove(self, member_id: uuid.UUID) -> uuid.UUID:
        """Efface vraiment la fiche; les actions confiées restent, sans responsable."""
        with self._sessions.begin() as session:
            row = _live(session, member_id)
            _keep_an_admin(session, row)
            session.execute(update(Task).where(Task.member_id == member_id).values(member_id=None))
            _sign_out(session, member_id)
            session.delete(row)
        return member_id


class TeamDesk:
    """Écritures de l'équipe, signées et journalisées."""

    def __init__(self, members: MemberRepository, gate: ActionGate) -> None:
        self.members = members
        self._gate = gate

    def add(
        self, login: str, role: MemberRole, profile: Profile, by: Approval
    ) -> tuple[uuid.UUID, str]:
        """Rend le repère et le mot de passe temporaire, à montrer une seule fois."""
        login = check_login(login)
        profile = profile.checked()
        password = temporary_password()
        member_id = self._signed(
            MANAGE,
            "add",
            by,
            lambda: self.members.add(login, role, profile, hash_password(password), True),
        )
        return member_id, password

    def edit(self, member_id: uuid.UUID, profile: Profile, by: Approval) -> None:
        profile = profile.checked()
        self._signed(MANAGE, "edit", by, lambda: self.members.write_profile(member_id, profile))

    def set_access(
        self, member_id: uuid.UUID, role: MemberRole, active: bool, by: Approval
    ) -> None:
        self._not_self(member_id, by)
        self._signed(
            MANAGE, "access", by, lambda: self.members.write_access(member_id, role, active)
        )

    def reset_password(self, member_id: uuid.UUID, by: Approval) -> str:
        password = temporary_password()
        self._signed(
            MANAGE,
            "reset_password",
            by,
            lambda: self.members.write_password(member_id, hash_password(password), True),
        )
        return password

    def remove(self, member_id: uuid.UUID, typed_login: str, by: Approval) -> None:
        self._not_self(member_id, by)
        if typed_login.strip() != self.members.get(member_id).login:
            raise ValueError("Pour retirer ce membre, écris son identifiant exact.")
        self._signed(REMOVE, "remove", by, lambda: self.members.remove(member_id))

    def edit_own(self, member: MemberView, profile: Profile, by: Approval) -> None:
        self._own(member, by)
        profile = profile.checked()
        if not profile.complete:
            raise ValueError("Remplis les quatre champs : prénom, nom, courriel et téléphone.")
        self._signed(OWN, "profile", by, lambda: self.members.write_profile(member.id, profile))

    def change_own_password(
        self, member: MemberView, password: str, again: str, by: Approval
    ) -> None:
        self._own(member, by)
        check_new_password(password, again, member.login)
        if verify_password(password, self.members.password_hash(member.id)):
            raise ValueError("Choisis un mot de passe différent de l'ancien.")
        self._signed(
            OWN,
            "password",
            by,
            lambda: self.members.write_password(member.id, hash_password(password), False),
        )

    def _own(self, member: MemberView, by: Approval) -> None:
        if by.approver != member.login:
            raise TeamRefusedError("Chacun modifie seulement sa propre fiche.")

    def _not_self(self, member_id: uuid.UUID, by: Approval) -> None:
        if self.members.get(member_id).login == by.approver:
            raise ValueError("Tu ne peux pas retirer ni limiter ton propre compte.")

    def _signed(
        self, action: str, step: str, by: Approval, effect: Callable[[], uuid.UUID]
    ) -> uuid.UUID:
        cid = uuid.uuid4()
        request = ActionRequest(action, AGENT, None, None)
        result = self._gate.act(request, effect, cid, by)
        if not result.executed or result.value is None:
            raise TeamRefusedError(result.decision.reason)
        self._gate.record(
            request, cid, {"member": str(result.value), "step": step, "by": by.approver}
        )
        return result.value


def check_login(raw: str) -> str:
    login = raw.strip().casefold()
    if not _LOGIN.fullmatch(login):
        raise ValueError(
            "Identifiant invalide : 2 à 40 lettres sans accent, chiffres, point ou tiret."
        )
    return login


def _live(session: Session, member_id: uuid.UUID) -> Member:
    row = session.get(Member, member_id)
    if row is None:
        raise KeyError(member_id)
    return row


def _write(row: Member, profile: Profile) -> None:
    row.first_name, row.last_name = profile.first_name, profile.last_name
    row.email, row.phone = profile.email, profile.phone


def _mark(row: Member, temporary: bool) -> None:
    row.must_change = temporary
    row.temporary_until = datetime.now(UTC) + timedelta(days=TEMPORARY_DAYS) if temporary else None


def _sign_out(session: Session, member_id: uuid.UUID) -> None:
    session.execute(delete(LoginSession).where(LoginSession.member_id == member_id))


def _keep_an_admin(session: Session, row: Member) -> None:
    """Sans admin actif, plus personne ne pourrait ajouter ni débloquer un compte."""
    admins = select(func.count()).where(Member.role == MemberRole.PMO, Member.active)
    if row.role is MemberRole.PMO and row.active and session.scalar(admins) == 1:
        raise ValueError("Impossible : c'est le dernier admin actif.")


def _view(row: Member) -> MemberView:
    profile = Profile(row.first_name, row.last_name, row.email, row.phone)
    return MemberView(row.id, row.login, row.role, row.active, row.must_change, profile)
