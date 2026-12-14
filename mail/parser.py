"""Wandelt eine RawEmail in ein Command-Objekt um. Reine Text-Verarbeitung -
kein IMAP, keine DLive-Abhängigkeit (siehe DLive Mail Feature Spezifikation,
Abschnitt 4+5)."""
from __future__ import annotations

from typing import List

from .commands import (
    TYP_HABIT,
    TYP_KALENDER,
    TYP_NOTIZ,
    TYP_TODO,
    command_typ_aus_betreff_rest,
)
from .models import Command, RawEmail
from .security import betreff_ohne_praefix


def _body_zeilen(body: str) -> List[str]:
    return [zeile.strip() for zeile in (body or "").splitlines() if zeile.strip()]


def _parse_todo_body(body: str) -> dict:
    zeilen = _body_zeilen(body)
    if not zeilen:
        return {"titel": "", "beschreibung": ""}
    return {"titel": zeilen[0], "beschreibung": "\n".join(zeilen[1:])}


def _parse_kalender_body(body: str) -> dict:
    zeilen = _body_zeilen(body)
    return {
        "titel": zeilen[0] if len(zeilen) > 0 else "",
        "datum": zeilen[1] if len(zeilen) > 1 else "",
        "uhrzeit": zeilen[2] if len(zeilen) > 2 else "",
    }


def _parse_notiz_body(body: str) -> dict:
    zeilen = _body_zeilen(body)
    titel = zeilen[0] if zeilen else ""
    return {"titel": titel, "inhalt": (body or "").strip()}


def _parse_habit_body(body: str) -> dict:
    zeilen = _body_zeilen(body)
    return {"name": zeilen[0] if zeilen else ""}


_BODY_PARSER = {
    TYP_TODO: _parse_todo_body,
    TYP_KALENDER: _parse_kalender_body,
    TYP_NOTIZ: _parse_notiz_body,
    TYP_HABIT: _parse_habit_body,
}


def parse_mail(mail: RawEmail, betreff_praefix: str = "[DLive]") -> Command:
    """Erwartet, dass Absender + Betreff-Präfix BEREITS geprüft wurden
    (siehe security.ist_dlive_command_mail). Wirft commands.ValidierungsFehler
    bei unbekanntem Command-Typ im Betreff."""
    rest = betreff_ohne_praefix(mail.betreff, betreff_praefix)
    typ = command_typ_aus_betreff_rest(rest)
    rohdaten = _BODY_PARSER[typ](mail.body)
    return Command(typ=typ, daten=rohdaten, quelle=mail)
