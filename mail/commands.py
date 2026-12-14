"""Erlaubte Command-Typen und Validierung ihrer Nutzdaten (siehe DLive Mail
Feature Spezifikation, Abschnitt 5)."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict

TYP_TODO = "todo"
TYP_KALENDER = "kalender"
TYP_NOTIZ = "notiz"
TYP_HABIT = "habit"

ERLAUBTE_TYPEN = {TYP_TODO, TYP_KALENDER, TYP_NOTIZ, TYP_HABIT}

# Text nach "[DLive]" im Betreff -> interner Typ (case-insensitive).
_BETREFF_ZUORDNUNG = {
    "todo": TYP_TODO,
    "kalender": TYP_KALENDER,
    "termin": TYP_KALENDER,
    "notiz": TYP_NOTIZ,
    "habit": TYP_HABIT,
}


class ValidierungsFehler(Exception):
    """Nutzdaten eines Commands sind unvollständig, unbekannt oder
    ungültig."""


def command_typ_aus_betreff_rest(rest: str) -> str:
    """Ordnet den Text nach '[DLive]' im Betreff einem bekannten Typ zu."""
    schluessel = (rest or "").strip().lower()
    if schluessel not in _BETREFF_ZUORDNUNG:
        raise ValidierungsFehler(
            f"Unbekannter Command-Typ '{rest}'. Erlaubt: Todo, Kalender, Notiz, Habit."
        )
    return _BETREFF_ZUORDNUNG[schluessel]


def validiere_todo(daten: Dict[str, Any]) -> Dict[str, Any]:
    titel = (daten.get("titel") or "").strip()
    if not titel:
        raise ValidierungsFehler("ToDo ohne Titel (leere Mail?).")
    return {"titel": titel, "beschreibung": (daten.get("beschreibung") or "").strip()}


def validiere_notiz(daten: Dict[str, Any]) -> Dict[str, Any]:
    titel = (daten.get("titel") or "").strip()
    inhalt = (daten.get("inhalt") or "").strip()
    if not titel and not inhalt:
        raise ValidierungsFehler("Notiz ohne Inhalt (leere Mail?).")
    return {"titel": titel or "Ohne Titel", "inhalt": inhalt}


def validiere_habit(daten: Dict[str, Any]) -> Dict[str, Any]:
    name = (daten.get("name") or "").strip()
    if not name:
        raise ValidierungsFehler("Habit ohne Namen (leere Mail?).")
    return {"name": name}


def validiere_kalender(daten: Dict[str, Any]) -> Dict[str, Any]:
    titel = (daten.get("titel") or "").strip()
    datum_text = (daten.get("datum") or "").strip()
    uhrzeit_text = (daten.get("uhrzeit") or "").strip()

    if not titel:
        raise ValidierungsFehler("Termin ohne Titel (leere Mail?).")
    if not datum_text:
        raise ValidierungsFehler("Termin ohne Datum.")

    try:
        datum = datetime.strptime(datum_text, "%d.%m.%Y").date()
    except ValueError:
        raise ValidierungsFehler(
            f"Ungültiges Datum '{datum_text}' (erwartet: TT.MM.JJJJ)."
        )

    uhrzeit = None
    if uhrzeit_text:
        try:
            uhrzeit = datetime.strptime(uhrzeit_text, "%H:%M").time()
        except ValueError:
            raise ValidierungsFehler(
                f"Ungültige Uhrzeit '{uhrzeit_text}' (erwartet: HH:MM)."
            )

    return {"titel": titel, "datum": datum, "uhrzeit": uhrzeit}


VALIDATOREN = {
    TYP_TODO: validiere_todo,
    TYP_KALENDER: validiere_kalender,
    TYP_NOTIZ: validiere_notiz,
    TYP_HABIT: validiere_habit,
}


def validiere(typ: str, daten: Dict[str, Any]) -> Dict[str, Any]:
    if typ not in VALIDATOREN:
        raise ValidierungsFehler(f"Unbekannter Command-Typ '{typ}'.")
    return VALIDATOREN[typ](daten)
