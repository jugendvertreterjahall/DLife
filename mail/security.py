"""Sicherheitsprüfungen für eingehende Mails (siehe DLive Mail Feature
Spezifikation, Abschnitt 10).

Diese Prüfungen entscheiden, ob eine Mail überhaupt als DLive-Befehl
GEMEINT ist. Nur wenn Absender UND Betreff-Präfix passen, zählt ein
späterer Fehler (z.B. ungültiges Datum) als "fehlgeschlagener Command" in
der History. Eine normale E-Mail (falscher Absender oder kein
'[DLive]'-Präfix) wird still ignoriert und löst NIE eine DLive-Aktion aus.
"""
from __future__ import annotations

from .models import RawEmail


class SicherheitsFehler(Exception):
    """Eine Mail erfüllt die Absender- oder Betreff-Sicherheitsprüfung
    nicht."""


def pruefe_absender(mail: RawEmail, erlaubter_absender: str) -> None:
    if not erlaubter_absender:
        raise SicherheitsFehler("Kein erlaubter Absender konfiguriert.")
    if mail.absender.strip().lower() != erlaubter_absender.strip().lower():
        raise SicherheitsFehler(
            f"Absender '{mail.absender}' ist nicht der konfigurierte Absender."
        )


def betreff_ohne_praefix(betreff: str, praefix: str = "[DLive]") -> str:
    """Wirft SicherheitsFehler, wenn der Betreff nicht mit 'praefix'
    beginnt. Gibt sonst den (getrimmten) Text NACH dem Präfix zurück."""
    betreff_norm = (betreff or "").strip()
    if not betreff_norm.lower().startswith(praefix.lower()):
        raise SicherheitsFehler(f"Betreff beginnt nicht mit '{praefix}'.")
    return betreff_norm[len(praefix):].strip()


def ist_dlive_command_mail(
    mail: RawEmail, erlaubter_absender: str, praefix: str = "[DLive]"
) -> bool:
    """True nur, wenn Absender UND Betreff-Präfix passen."""
    try:
        pruefe_absender(mail, erlaubter_absender)
        betreff_ohne_praefix(mail.betreff, praefix)
    except SicherheitsFehler:
        return False
    return True
