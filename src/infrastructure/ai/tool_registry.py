"""Werkzeug-Register für Jarvis: Berechtigungen, Bestätigung, Aktionsprotokoll.

Jedes Werkzeug wird EINMAL beschrieben (``ToolSpec``): Name, Schema, Risiko,
Handler. Das Register setzt für alle Werkzeuge dieselben Regeln durch – neue
Werkzeuge (Mail, Kalender, Teams, eigene Erweiterungen) registrieren sich, ohne
dass der Kern geändert wird.

Risikostufen und Standardverhalten:

* LESEN      – liest nur Daten des Nutzers.                    → erlaubt
* SCHREIBEN  – ändert DLive-eigene, rückholbare Daten.          → erlaubt
* KRITISCH   – wirkt nach außen oder ist nicht rückholbar       → fragen
               (Mail senden, Maus/Tastatur steuern, Dateien außerhalb von DLive).

Der Nutzer kann je Werkzeug „erlaubt“, „fragen“ oder „gesperrt“ festlegen.
„fragen“ ohne Bestätigungsmöglichkeit bedeutet: nicht ausführen.

Protokolliert werden Zeitpunkt, Werkzeug, Entscheidung und Ergebnis – von den
Argumenten nur Namen und Längen, nie Inhalte (das Protokoll ist kein zweiter
Datenspeicher).
"""
from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable

from src.infrastructure.security.secret_store import atomar_schreiben

log = logging.getLogger(__name__)


class Risiko(str, Enum):
    LESEN = "lesen"
    SCHREIBEN = "schreiben"
    KRITISCH = "kritisch"


ERLAUBT, FRAGEN, GESPERRT = "erlaubt", "fragen", "gesperrt"
_STUFEN = (ERLAUBT, FRAGEN, GESPERRT)
_STANDARD = {Risiko.LESEN: ERLAUBT, Risiko.SCHREIBEN: ERLAUBT, Risiko.KRITISCH: FRAGEN}


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    beschreibung: str
    parameter: dict[str, Any]
    handler: Callable[..., Any]
    risiko: Risiko
    modul: str = "allgemein"
    pflichtfelder: tuple[str, ...] = ()
    #: Kurztext für den Bestätigungsdialog; bekommt die Argumente.
    zusammenfassung: Callable[[dict[str, Any]], str] | None = None

    def schema(self) -> dict[str, Any]:
        return {"type": "function", "function": {
            "name": self.name, "description": self.beschreibung,
            "parameters": {"type": "object", "properties": self.parameter,
                           "required": list(self.pflichtfelder), "additionalProperties": False},
        }}


@dataclass(frozen=True, slots=True)
class ProtokollEintrag:
    zeit: str
    werkzeug: str
    modul: str
    risiko: str
    entscheidung: str       # erlaubt | bestaetigt | abgelehnt | gesperrt | unbekannt
    erfolg: bool
    fehlerart: str = ""
    dauer_ms: int = 0
    argumente: dict[str, int] = field(default_factory=dict)   # Name → Länge


class ToolBerechtigungen:
    """Vom Nutzer gesetzte Stufen je Werkzeug (JSON im Nutzerordner)."""

    def __init__(self, pfad: Path):
        self._pfad = Path(pfad)
        self._lock = threading.Lock()
        try:
            daten = json.loads(self._pfad.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            daten = {}
        self._stufen = {k: v for k, v in daten.items() if v in _STUFEN} if isinstance(daten, dict) else {}

    def stufe(self, spec: ToolSpec) -> str:
        return self._stufen.get(spec.name, _STANDARD[spec.risiko])

    def setzen(self, werkzeug: str, stufe: str) -> None:
        if stufe not in _STUFEN:
            raise ValueError(f"Unbekannte Berechtigungsstufe: {stufe}")
        with self._lock:
            self._stufen[werkzeug] = stufe
            atomar_schreiben(self._pfad, json.dumps(self._stufen, ensure_ascii=False, indent=2))

    def zuruecksetzen(self, werkzeug: str) -> None:
        with self._lock:
            if self._stufen.pop(werkzeug, None) is not None:
                atomar_schreiben(self._pfad, json.dumps(self._stufen, ensure_ascii=False, indent=2))


class AktionsProtokoll:
    """Anhängendes JSONL-Protokoll mit Größenbegrenzung."""

    MAX_BYTES = 512_000

    def __init__(self, pfad: Path):
        self._pfad = Path(pfad)
        self._lock = threading.Lock()

    def schreiben(self, eintrag: ProtokollEintrag) -> None:
        zeile = json.dumps(asdict(eintrag), ensure_ascii=False)
        with self._lock:
            try:
                self._pfad.parent.mkdir(parents=True, exist_ok=True)
                if self._pfad.exists() and self._pfad.stat().st_size > self.MAX_BYTES:
                    zeilen = self._pfad.read_text(encoding="utf-8").splitlines()
                    self._pfad.write_text("\n".join(zeilen[len(zeilen) // 2:]) + "\n", encoding="utf-8")
                with self._pfad.open("a", encoding="utf-8") as datei:
                    datei.write(zeile + "\n")
            except OSError:
                log.exception("Aktionsprotokoll konnte nicht geschrieben werden")

    def lesen(self, anzahl: int = 200) -> list[dict[str, Any]]:
        try:
            zeilen = self._pfad.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        eintraege = []
        for zeile in zeilen[-anzahl:]:
            try:
                eintraege.append(json.loads(zeile))
            except json.JSONDecodeError:
                continue
        return list(reversed(eintraege))


Bestaetiger = Callable[[ToolSpec, dict[str, Any], str], bool]


def _fehler(tool: str, argumente: dict[str, Any], art: str, nachricht: str, *, behebbar: bool = False) -> dict[str, Any]:
    return {"success": False, "status": "failed", "tool": tool, "arguments": argumente, "result": None,
            "error": {"type": art, "message": nachricht, "recoverable": behebbar}}


class ToolRegistry:
    def __init__(self, berechtigungen: ToolBerechtigungen, protokoll: AktionsProtokoll):
        self._tools: dict[str, ToolSpec] = {}
        self.berechtigungen = berechtigungen
        self.protokoll = protokoll

    # ------------------------------------------------------------------ Verwaltung
    def registrieren(self, spec: ToolSpec) -> None:
        if spec.name in self._tools:
            raise ValueError(f"Werkzeug ist bereits registriert: {spec.name}")
        self._tools[spec.name] = spec

    def hat(self, name: str) -> bool:
        return name.removeprefix("tool_") in self._tools

    def spec(self, name: str) -> ToolSpec | None:
        return self._tools.get(name.removeprefix("tool_"))

    def alle(self) -> list[ToolSpec]:
        return sorted(self._tools.values(), key=lambda s: (s.modul, s.name))

    def schemas(self, namen: set[str] | None = None) -> list[dict[str, Any]]:
        """Schemas der Werkzeuge, die der Nutzer nicht gesperrt hat."""
        return [
            spec.schema() for spec in self.alle()
            if (namen is None or spec.name in namen) and self.berechtigungen.stufe(spec) != GESPERRT
        ]

    # ------------------------------------------------------------------ Freigabe
    def freigabe(
        self,
        name: str,
        argumente: dict[str, Any],
        *,
        bestaetiger: Bestaetiger | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """Berechtigung prüfen und ggf. Bestätigung einholen.

        Rückgabe ``(None, entscheidung)`` = darf ausgeführt werden; sonst
        ``(fehler, entscheidung)`` mit einem fertigen Fehlerergebnis. Ablehnungen
        werden sofort protokolliert.
        """
        werkzeug = name.removeprefix("tool_")
        spec = self._tools.get(werkzeug)
        if spec is None:
            self._protokollieren(werkzeug, "-", "unbekannt", "unbekannt", False, "TOOL_UNAVAILABLE", 0, argumente)
            return _fehler(werkzeug, argumente, "TOOL_UNAVAILABLE", f"Tool '{name}' not found"), "unbekannt"
        stufe = self.berechtigungen.stufe(spec)
        if stufe == GESPERRT:
            self._protokollieren(werkzeug, spec.modul, spec.risiko.value, "gesperrt", False, "NOT_PERMITTED", 0, argumente)
            return _fehler(werkzeug, argumente, "NOT_PERMITTED",
                           "Dieses Werkzeug ist in den Jarvis-Berechtigungen gesperrt."), "gesperrt"
        if stufe == FRAGEN:
            beschreibung = spec.zusammenfassung(argumente) if spec.zusammenfassung else spec.beschreibung
            try:
                bestaetigt = bool(bestaetiger(spec, argumente, beschreibung)) if bestaetiger else False
            except Exception:
                log.exception("Bestätigungsabfrage für %s fehlgeschlagen", werkzeug)
                bestaetigt = False
            if not bestaetigt:
                self._protokollieren(werkzeug, spec.modul, spec.risiko.value, "abgelehnt", False, "NOT_CONFIRMED", 0, argumente)
                return _fehler(werkzeug, argumente, "NOT_CONFIRMED",
                               "Nicht ausgeführt: Die Aktion wurde nicht bestätigt."), "abgelehnt"
            return None, "bestaetigt"
        return None, "erlaubt"

    # ------------------------------------------------------------------ Ausführung
    def ausfuehren(
        self,
        name: str,
        argumente: dict[str, Any],
        *,
        bestaetiger: Bestaetiger | None = None,
        handler_kwargs: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Prüft Berechtigung, holt ggf. die Bestätigung ein, führt aus und protokolliert."""
        werkzeug = name.removeprefix("tool_")
        if not isinstance(argumente, dict):
            argumente = {}
        sperre, entscheidung = self.freigabe(werkzeug, argumente, bestaetiger=bestaetiger)
        if sperre is not None:
            return sperre
        spec = self._tools[werkzeug]

        fehlend = [feld for feld in spec.pflichtfelder if feld not in argumente]
        if fehlend:
            self._protokollieren(werkzeug, spec.modul, spec.risiko.value, entscheidung, False, "INVALID_ARGUMENT", 0, argumente)
            return _fehler(werkzeug, argumente, "INVALID_ARGUMENT",
                           "Fehlende Angaben: " + ", ".join(fehlend), behebbar=True)

        start = time.monotonic()
        try:
            ergebnis = spec.handler(**argumente, **(handler_kwargs or {}))
        except Exception as exc:
            art = ("INVALID_ARGUMENT" if isinstance(exc, (TypeError, ValueError)) else
                   "NOT_FOUND" if isinstance(exc, (FileNotFoundError, LookupError)) else
                   "NOT_PERMITTED" if isinstance(exc, PermissionError) else "EXECUTION_ERROR")
            dauer = int((time.monotonic() - start) * 1000)
            self._protokollieren(werkzeug, spec.modul, spec.risiko.value, entscheidung, False, art, dauer, argumente)
            if art == "EXECUTION_ERROR":
                log.exception("Werkzeug %s ist fehlgeschlagen", werkzeug)
            return _fehler(werkzeug, argumente, art, str(exc))
        dauer = int((time.monotonic() - start) * 1000)
        self._protokollieren(werkzeug, spec.modul, spec.risiko.value, entscheidung, True, "", dauer, argumente)
        return {"success": True, "status": "success", "tool": werkzeug, "arguments": argumente,
                "result": ergebnis, "error": None, "duration_seconds": dauer / 1000}

    def protokolliere_extern(
        self, name: str, argumente: dict[str, Any], ergebnis: dict[str, Any], entscheidung: str = "erlaubt",
    ) -> None:
        """Ergebnis eines Werkzeugs festhalten, das nach ``freigabe`` vom Aufrufer selbst ausgeführt wurde."""
        werkzeug = name.removeprefix("tool_")
        spec = self._tools.get(werkzeug)
        fehler = (ergebnis.get("error") or {}).get("type", "") if not ergebnis.get("success") else ""
        self._protokollieren(
            werkzeug, spec.modul if spec else "-", spec.risiko.value if spec else "unbekannt",
            entscheidung, bool(ergebnis.get("success")), fehler, 0, argumente,
        )

    def _protokollieren(self, werkzeug, modul, risiko, entscheidung, erfolg, fehlerart, dauer, argumente) -> None:
        self.protokoll.schreiben(ProtokollEintrag(
            zeit=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            werkzeug=werkzeug, modul=modul, risiko=risiko, entscheidung=entscheidung,
            erfolg=erfolg, fehlerart=fehlerart, dauer_ms=dauer,
            argumente={str(k): len(str(v)) for k, v in argumente.items()},
        ))


# ---------------------------------------------------------------------------
# Bestehende DLive-Werkzeuge einordnen
# ---------------------------------------------------------------------------
_DLIVE_RISIKEN: dict[str, tuple[Risiko, str]] = {
    "create_todo": (Risiko.SCHREIBEN, "todo"),
    "complete_todo": (Risiko.SCHREIBEN, "todo"),
    "search_todos": (Risiko.LESEN, "todo"),
    "list_todos": (Risiko.LESEN, "todo"),               # E26 Paket 1
    "update_todo": (Risiko.SCHREIBEN, "todo"),          # E26 Paket 1: nur genannte Felder, rückholbar
    "create_note": (Risiko.SCHREIBEN, "notizen"),
    "search_notes": (Risiko.LESEN, "notizen"),
    "read_note": (Risiko.LESEN, "notizen"),
    "append_to_note": (Risiko.SCHREIBEN, "notizen"),    # E26 Paket 1: hängt nur an, überschreibt nie
    "create_calendar_event": (Risiko.SCHREIBEN, "kalender"),
    "list_appointments": (Risiko.LESEN, "kalender"),    # E26 Paket 1
    "search_appointments": (Risiko.LESEN, "kalender"),  # E26 Paket 2
    "update_appointment": (Risiko.SCHREIBEN, "kalender"),  # E26 Paket 2: nur verlangte Felder, rückholbar
    "complete_appointment": (Risiko.SCHREIBEN, "kalender"),  # Phase 0 (10.12.): Häkchen, im Editor rückholbar
    # E26 Paket 2: Löschen fragt IMMER vorher (KRITISCH → „fragen“). ToDos und Termine sind danach weg; Notizen kommen
    # in den Papierkorb (wiederherstellbar) – trotzdem KRITISCH, damit jedes Löschen gleich behandelt wird.
    "delete_todo": (Risiko.KRITISCH, "todo"),
    "delete_appointment": (Risiko.KRITISCH, "kalender"),
    "delete_note": (Risiko.KRITISCH, "notizen"),
    "list_learning_plans": (Risiko.LESEN, "lernplan"),
    "add_learning_steps": (Risiko.SCHREIBEN, "lernplan"),
    "read_file": (Risiko.LESEN, "dateien"),
    "create_file": (Risiko.KRITISCH, "dateien"),       # schreibt außerhalb von DLive (Desktop)
    "click": (Risiko.KRITISCH, "desktop"),
    "type": (Risiko.KRITISCH, "desktop"),
    "screenshot": (Risiko.KRITISCH, "desktop"),
}


def dlive_werkzeuge_registrieren(registry: ToolRegistry, dlive_tools: Any) -> None:
    """Meldet die vorhandenen DLive-Werkzeuge (seit E26 Paket 2: 23) mit Risikostufe am Register an.

    Die Handler bleiben die bewährten Methoden von ``DLiveInternalTools``; ein
    Werkzeug ohne Einstufung wird vorsichtshalber als KRITISCH behandelt. Für die
    Bestätigung beschreibt ``aktion_beschreiben`` (falls vorhanden) die Aktion in
    Worten – z. B. WELCHES ToDo gelöscht würde statt nur seiner ID (E26 Paket 2).
    """
    beschreiben = getattr(dlive_tools, "aktion_beschreiben", None)
    for schema in dlive_tools.tool_schemas():
        funktion = schema["function"]
        name = funktion["name"]
        risiko, modul = _DLIVE_RISIKEN.get(name, (Risiko.KRITISCH, "allgemein"))
        registry.registrieren(ToolSpec(
            name=name,
            beschreibung=funktion["description"],
            parameter=funktion["parameters"]["properties"],
            pflichtfelder=tuple(funktion["parameters"].get("required", ())),
            handler=getattr(dlive_tools, f"tool_{name}"),
            risiko=risiko,
            modul=modul,
            zusammenfassung=(lambda argumente, _name=name: beschreiben(_name, argumente)) if callable(beschreiben) else None,
        ))
