"""Premier admin de la connexion par compte : lancé par un humain, au clavier.

python -m boussole.team.cli create-admin

Le mot de passe est demandé deux fois, sans s'afficher; il n'est jamais un argument.
"""

import argparse
import getpass
import sys
import uuid

from sqlalchemy.orm import Session, sessionmaker

from boussole.api.services import open_database
from boussole.config import load_config
from boussole.core.enums import ActionClass, MemberRole
from boussole.platform.audit.log import AuditEvent, AuditLog
from boussole.platform.secrets import KeyringSecretStore
from boussole.team.members import AGENT, MANAGE, MemberRepository, Profile, check_login
from boussole.team.passwords import check_new_password, hash_password


def create_admin(
    sessions: sessionmaker[Session], audit: AuditLog, login: str, password: str, again: str
) -> uuid.UUID:
    login = check_login(login)
    members = MemberRepository(sessions)
    if members.by_login(login):
        raise ValueError("Cet identifiant est déjà pris.")
    check_new_password(password, again, login)
    payload: dict[str, object] = {"step": "create_first_admin", "by": login}
    audit.append(
        AuditEvent(uuid.uuid4(), AGENT, MANAGE, ActionClass.REVERSIBLE_WRITE, None, payload)
    )
    return members.add(login, MemberRole.PMO, Profile(), hash_password(password), False)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["create-admin"])
    parser.parse_args()
    if not sys.stdin.isatty():
        print("À lancer au clavier, dans un terminal (docker exec -it …).", file=sys.stderr)
        return 1
    login = input("Identifiant de l'admin : ")
    password = getpass.getpass("Mot de passe (12 caractères au moins, rien ne s'affiche) : ")
    again = getpass.getpass("Encore une fois : ")
    sessions = open_database(load_config())
    try:
        create_admin(sessions, AuditLog(sessions, KeyringSecretStore()), login, password, again)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print("Admin créé. Sa fiche se remplit à la première connexion.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
