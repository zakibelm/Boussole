"""Connexion par compte : jeton aléatoire dans un cookie, seule son empreinte est en base."""

import hashlib
import secrets
import time
import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from threading import Lock

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from boussole.core.models import LoginSession, Member
from boussole.team.members import MemberRepository, MemberView
from boussole.team.passwords import DUMMY_HASH, verify_password

SESSION_DAYS = 7
WINDOW_S = 15 * 60
PER_PERSON_AND_ADDRESS, PER_ADDRESS, PER_PERSON = 5, 20, 40
WRONG = "Identifiant ou mot de passe incorrect."
TOO_MANY = "Trop d'essais. Réessaie dans 15 minutes."
EXPIRED = "Ce mot de passe temporaire a expiré. Demande-en un nouveau à l'admin."


class LoginRefusedError(PermissionError):
    """Connexion refusée; le message ne dit pas si le compte existe."""


class Attempts:
    """Essais récents, en mémoire : l'application tourne en un seul processus."""

    def __init__(self) -> None:
        self._seen: dict[tuple[str, str], list[float]] = defaultdict(list)
        self._lock = Lock()

    def take(self, login: str, address: str) -> None:
        """Compte l'essai AVANT la vérification : des essais simultanés comptent tous."""
        now = time.monotonic()
        with self._lock:
            self._forget_old(now)
            limits = _keys(login, address)
            if any(len(self._seen.get(key, ())) >= most for key, most in limits.items()):
                raise LoginRefusedError(TOO_MANY)
            for key in limits:
                self._seen[key].append(now)

    def clear(self, login: str, address: str) -> None:
        with self._lock:
            pair, by_address, by_person = _keys(login, address)
            self._seen.pop(pair, None)
            for key in (by_address, by_person):
                if self._seen.get(key):
                    self._seen[key].pop()

    def _forget_old(self, now: float) -> None:
        for key in list(self._seen):
            self._seen[key] = [t for t in self._seen[key] if now - t < WINDOW_S]
            if not self._seen[key]:
                del self._seen[key]


class Accounts:
    def __init__(self, sessions: sessionmaker[Session], *, secure_cookie: bool) -> None:
        self._sessions = sessions
        self.members = MemberRepository(sessions)
        self.attempts = Attempts()
        self.secure_cookie = secure_cookie

    def sign_in(self, login: str, password: str, address: str) -> str:
        """Rend le jeton de connexion, ou refuse."""
        login = login.strip().casefold()[:60]
        self.attempts.take(login, address)
        with self._sessions() as session:
            row = session.scalar(select(Member).where(Member.login == login))
        valid = verify_password(password, row.password_hash if row else DUMMY_HASH)
        if row is None or not valid or not row.active:
            raise LoginRefusedError(WRONG)
        if row.temporary_until and _utc(row.temporary_until) < datetime.now(UTC):
            raise LoginRefusedError(EXPIRED)
        self.attempts.clear(login, address)
        return self.open(row.id)

    def check_password(self, member: MemberView, password: str, address: str) -> None:
        self.attempts.take(member.login, address)
        if not verify_password(password, self.members.password_hash(member.id)):
            raise LoginRefusedError("Le mot de passe actuel est incorrect.")
        self.attempts.clear(member.login, address)

    def open(self, member_id: uuid.UUID) -> str:
        token, now = secrets.token_urlsafe(32), datetime.now(UTC)
        with self._sessions.begin() as session:
            session.execute(delete(LoginSession).where(LoginSession.expires_at < now))
            session.add(
                LoginSession(
                    token_hash=_digest(token),
                    member_id=member_id,
                    expires_at=now + timedelta(days=SESSION_DAYS),
                )
            )
        return token

    def who(self, token: str) -> MemberView | None:
        query = (
            select(LoginSession.member_id)
            .join(Member, Member.id == LoginSession.member_id)
            .where(
                LoginSession.token_hash == _digest(token),
                LoginSession.expires_at > datetime.now(UTC),
                Member.active,
            )
        )
        with self._sessions() as session:
            member_id = session.scalar(query)
        try:
            return self.members.get(member_id) if member_id else None
        except KeyError:  # retiré entre les deux lectures
            return None

    def close(self, token: str) -> None:
        with self._sessions.begin() as session:
            session.execute(delete(LoginSession).where(LoginSession.token_hash == _digest(token)))


def _keys(login: str, address: str) -> dict[tuple[str, str], int]:
    return {
        ("pair", f"{login}|{address}"): PER_PERSON_AND_ADDRESS,
        ("address", address): PER_ADDRESS,
        ("person", login): PER_PERSON,
    }


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _utc(moment: datetime) -> datetime:
    """SQLite rend les dates sans fuseau; elles sont en UTC."""
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)
