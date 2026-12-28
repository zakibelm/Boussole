"""Mots de passe : scrypt de la bibliothèque standard, jamais gardés ni journalisés en clair."""

import hashlib
import hmac
import secrets
from threading import BoundedSemaphore

LENGTH_MIN, LENGTH_MAX = 12, 200
_LOG_N, _R, _P = 15, 8, 1  # environ 32 Mo de mémoire par calcul
_MAX_MEMORY = 64 * 1024 * 1024
_SLOTS = BoundedSemaphore(4)  # borne la mémoire quand plusieurs personnes se connectent
_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # sans 0, 1, i, l, o : lisible au téléphone


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"scrypt${_LOG_N}${_R}${_P}${salt.hex()}${_derive(password, salt, _LOG_N, _R, _P)}"


def verify_password(password: str, stored: str) -> bool:
    _, log_n, r, p, salt, digest = stored.split("$")
    computed = _derive(password[:LENGTH_MAX], bytes.fromhex(salt), int(log_n), int(r), int(p))
    return hmac.compare_digest(computed, digest)


def temporary_password() -> str:
    """Quatre groupes de quatre caractères, soit plus de 75 bits de hasard."""
    groups = ("".join(secrets.choice(_ALPHABET) for _ in range(4)) for _ in range(4))
    return "-".join(groups)


def check_new_password(password: str, again: str, login: str) -> None:
    if password != again:
        raise ValueError("Les deux mots de passe ne sont pas identiques.")
    if not LENGTH_MIN <= len(password) <= LENGTH_MAX:
        raise ValueError(f"Choisis un mot de passe d'au moins {LENGTH_MIN} caractères.")
    if login in password.casefold() or len(set(password)) < 5:
        raise ValueError("Ce mot de passe est trop facile à deviner.")


def _derive(password: str, salt: bytes, log_n: int, r: int, p: int) -> str:
    with _SLOTS:
        return hashlib.scrypt(
            password.encode(), salt=salt, n=2**log_n, r=r, p=p, maxmem=_MAX_MEMORY
        ).hex()


# Vérifiée quand l'identifiant n'existe pas : la réponse prend le même temps.
DUMMY_HASH = hash_password(secrets.token_hex(16))
