"""Passwort-Hashing mit scrypt (Standardbibliothek, keine Zusatzabhängigkeit).

Format: ``scrypt$<n>$<r>$<p>$<salt_b64>$<hash_b64>``. Die Parameter stehen im
Hash, damit sie später angehoben werden können (``braucht_neuen_hash``).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

_N = 2 ** 15   # CPU/Speicher-Kosten (~32 MiB bei r=8)
_R = 8
_P = 1
_SALT_BYTES = 16
_HASH_BYTES = 32
MIN_LAENGE = 10
MAX_LAENGE = 256

# Nur die allerhäufigsten Passwörter; kein Ersatz für eine echte Sperrliste.
_TRIVIAL = {"passwort12", "password12", "1234567890", "0123456789", "qwertzuiop", "qwertyuiop", "dlivedlive"}


class PasswortRegelFehler(ValueError):
    """Das gewählte Passwort erfüllt die Mindestanforderungen nicht."""


def passwort_pruefen(passwort: str, benutzername: str = "") -> None:
    if not isinstance(passwort, str) or len(passwort) < MIN_LAENGE:
        raise PasswortRegelFehler(f"Das Passwort braucht mindestens {MIN_LAENGE} Zeichen.")
    if len(passwort) > MAX_LAENGE:
        raise PasswortRegelFehler(f"Das Passwort darf höchstens {MAX_LAENGE} Zeichen lang sein.")
    klein = passwort.casefold()
    if klein in _TRIVIAL or len(set(passwort)) < 4:
        raise PasswortRegelFehler("Das Passwort ist zu leicht zu erraten.")
    if benutzername and len(benutzername) >= 3 and benutzername.casefold() in klein:
        raise PasswortRegelFehler("Das Passwort darf den Benutzernamen nicht enthalten.")


def _scrypt(passwort: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(
        passwort.encode("utf-8"), salt=salt, n=n, r=r, p=p,
        maxmem=128 * r * n * 2 + 1024 * 1024, dklen=_HASH_BYTES,
    )


def passwort_hashen(passwort: str) -> str:
    salt = secrets.token_bytes(_SALT_BYTES)
    digest = _scrypt(passwort, salt, _N, _R, _P)
    return "$".join((
        "scrypt", str(_N), str(_R), str(_P),
        base64.b64encode(salt).decode("ascii"), base64.b64encode(digest).decode("ascii"),
    ))


def passwort_verifizieren(passwort: str, gespeichert: str) -> bool:
    """Konstantzeit-Vergleich; ungültige Hashes ergeben False statt einer Ausnahme."""
    try:
        verfahren, n, r, p, salt_b64, hash_b64 = gespeichert.split("$")
        if verfahren != "scrypt":
            return False
        salt = base64.b64decode(salt_b64, validate=True)
        erwartet = base64.b64decode(hash_b64, validate=True)
        berechnet = _scrypt(passwort, salt, int(n), int(r), int(p))
    except (ValueError, TypeError, MemoryError):
        return False
    return hmac.compare_digest(berechnet, erwartet)


def braucht_neuen_hash(gespeichert: str) -> bool:
    try:
        verfahren, n, r, p, _, _ = gespeichert.split("$")
        return verfahren != "scrypt" or (int(n), int(r), int(p)) != (_N, _R, _P)
    except ValueError:
        return True
