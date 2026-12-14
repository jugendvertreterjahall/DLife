"""Bindeglied zwischen der Mail Command Engine und den bestehenden
DLive-Systemen (Abschnitt 3+6 der Spezifikation: 'Kein zweites Todo-System.
Kein zweiter Kalender. Keine parallele Datenbank.').

WICHTIG zur Architektur: DLive_bis_zum_Ende.py ist ein einzelnes Skript,
das seine GUI beim reinen Import sofort aufbaut (window = ctk.CTk() usw.
laufen auf Modulebene, nicht in einer main()-Funktion). Ein Import von dort
in dieses Modul würde also sofort ein zweites GUI-Fenster starten bzw. zu
zirkulären Abhängigkeiten führen.

Deshalb läuft die Kopplung umgekehrt: DLiveBruecke bekommt die benötigten
Ordnerpfade/Funktionen/Objekte aus DLive_bis_zum_Ende.py per Konstruktor
übergeben (Dependency Injection) - siehe PATCH_ANLEITUNG.md für die exakte
Instanziierung. dlive_integration.py selbst hat KEINEN eigenen Import von
DLive_bis_zum_Ende.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any, Callable, Optional


class KalenderIntegrationFehlt(Exception):
    """Wird geworfen, solange der echte Aufruf an KalenderManager noch nicht
    eingetragen wurde (siehe kalender_termin_erstellen unten)."""


class DLiveBruecke:
    """Ruft ausschließlich bestehende DLive-Funktionen auf bzw. schreibt im
    exakt selben Dateiformat, das DLive bereits verwendet. Enthält bewusst
    KEINE eigene Speicher-/Anzeigelogik für ToDo/Notizen/Kalender."""

    def __init__(
        self,
        *,
        # Todo - Interface aus DLive_bis_zum_Ende.py
        aktive_todos_ordner: Path,
        freier_todo_dateipfad: Callable[[str, Path], Path],
        todoseite_laden: Callable[[], None],
        todo_progressbar_aktualisieren: Callable[[], None],
        todo_service: Optional[Any] = None,
        note_service: Optional[Any] = None,
        # Notizen
        notizen_ordner: Path,
        # Kalender - siehe Docstring von kalender_termin_erstellen()
        kalender_manager: Any = None,
        # Habit - existiert noch nicht in DLive, siehe README_MAIL.md
        habit_ordner: Optional[Path] = None,
    ):
        self._aktive_todos_ordner = Path(aktive_todos_ordner)
        self._freier_todo_dateipfad = freier_todo_dateipfad
        self._todoseite_laden = todoseite_laden
        self._todo_progressbar_aktualisieren = todo_progressbar_aktualisieren
        self._todo_service = todo_service
        self._note_service = note_service
        self._notizen_ordner = Path(notizen_ordner)
        self._kalender_manager = kalender_manager
        self._habit_ordner = Path(habit_ordner) if habit_ordner else (
            self._notizen_ordner.parent / "Habit_Ordner"
        )
        self._habit_ordner.mkdir(parents=True, exist_ok=True)

    # ---- Todo ----------------------------------------------------------
    def todo_erstellen(self, titel: str, beschreibung: str = "") -> str:
        """Nutzt exakt dasselbe Dateiformat/denselben Ordner sowie dieselbe
        Kollisions-sichere Pfadvergabe wie toto_hinzufuegen() in
        DLive_bis_zum_Ende.py."""
        if self._todo_service is not None:
            from src.application.services.todo_service import ToDoDTO

            vorhandene_titel = {
                todo.titel for todo in self._todo_service.get_all_todos(status="aktiv")
            }
            basis_titel = titel.strip() or "Ohne Titel"
            titel = basis_titel
            zaehler = 2
            while titel in vorhandene_titel:
                titel = f"{basis_titel} ({zaehler})"
                zaehler += 1

            self._todo_service.add_todo(ToDoDTO(
                titel=titel,
                beschreibung=beschreibung,
                kategorie="Mail",
            ))
            self._todoseite_laden()
            self._todo_progressbar_aktualisieren()
            return titel

        datei = self._freier_todo_dateipfad(titel, self._aktive_todos_ordner)
        todo = {
            "titel": datei.stem,
            "beschreibung": beschreibung,
            "prioritaet": "",
            "datum": "",
            "uhrzeit": "",
            "kategorie": "Mail",
            "angepinnt": False,
            "erinnerung": "",
            "erinnerung_gezeigt": False,
        }
        with datei.open("w", encoding="utf-8") as f:
            json.dump(todo, f, indent=4, ensure_ascii=False)

        self._todoseite_laden()
        self._todo_progressbar_aktualisieren()
        return todo["titel"]

    # ---- Notiz -----------------------------------------------------------
    def notiz_erstellen(self, titel: str, inhalt: str, ordner: str = "Mail") -> str:
        """Schreibt im selben JSON-Format wie notiz_speichern(), aber
        UNABHÄNGIG vom Live-UI-State (globale notiz_meta/current_notiz_file
        in DLive_bis_zum_Ende.py) - so wird eine gerade offene, unfertige
        Notiz im Editor durch eine Hintergrund-Mail nicht überschrieben."""
        if self._note_service is not None:
            from src.application.services.note_service import NoteDTO

            self._note_service.add_note(NoteDTO(titel=titel, inhalt=inhalt, ordner=ordner))
            return titel

        ziel_ordner = self._notizen_ordner / ordner
        ziel_ordner.mkdir(parents=True, exist_ok=True)

        basis_name = _sicherer_dateiname(titel)
        dateipfad = ziel_ordner / f"{basis_name}.text"
        zaehler = 2
        while dateipfad.exists():
            dateipfad = ziel_ordner / f"{basis_name} ({zaehler}).text"
            zaehler += 1

        notiz_meta = {
            "titel": basis_name,
            "ordner": ordner,
            "inhalt": inhalt,
            "angepinnt": False,
            "favorit": False,
        }
        with dateipfad.open("w", encoding="utf-8") as f:
            json.dump(notiz_meta, f, ensure_ascii=False, indent=2)
        return basis_name

    # ---- Kalender -------------------------------------------------------
    def kalender_termin_erstellen(self, titel: str, datum, uhrzeit) -> str:
        """Nutzt KalenderManager.event_speichern() - die einzige öffentliche
        Schreibmethode für eigene Kalender-Events (siehe
        Kalender/kalender_manager.py). ID und kollisionssicherer Dateiname
        werden von event_speichern() selbst vergeben.

        ANNAHME (noch nicht 100% verifiziert, da mir Kalender/kalender_utils.py
        mit event_vorkommen()/datum_parsen() nicht vorliegt): das Datumsfeld
        heißt 'datum' und ist im selben ISO-Format (JJJJ-MM-TT) wie überall
        sonst in DLive (siehe _ist_gueltiges_datum in DLive_bis_zum_Ende.py).
        Bitte einmal mit einer Test-Mail prüfen, ob der Termin im
        Kalender auftaucht - siehe README_MAIL.md, Abschnitt 'Kalender:
        Selbsttest'. Falls nicht, kalender_utils.py schicken, dann passe
        ich hier nur die Feldnamen an."""
        if self._kalender_manager is None:
            raise KalenderIntegrationFehlt(
                "kalender_manager wurde der DLiveBruecke nicht übergeben."
            )
        event = {
            "titel": titel,
            "datum": datum.strftime("%Y-%m-%d"),
            "startzeit": uhrzeit.strftime("%H:%M") if uhrzeit else "",
            # "Termine" statt "Mail": KalenderDashboard filtert Events nach
            # Kategorie und aktiviert beim Start nur die in KATEGORIE_FARBEN
            # bekannten Kategorien (siehe Kalender/kalender_utils.py). Eine
            # unbekannte Kategorie wie "Mail" würde den Termin unsichtbar
            # machen, obwohl er korrekt gespeichert ist - "Termine" ist
            # eine vorhandene Kategorie und passt inhaltlich am besten.
            "kategorie": "Termine",
        }
        self._kalender_manager.event_speichern(event)
        return titel

    # ---- Habit (neu, siehe README_MAIL.md Abschnitt 'Habit') -----------
    def habit_eintragen(self, name: str) -> str:
        """Es existiert noch kein Habit-System in DLive (weder Manager noch
        Card/Dashboard - GymCard/gym_frame sind ein Hobby-Kartentyp, kein
        Habit-Check-in-System). Diese Methode legt daher - im selben
        dateibasierten Stil wie Todo/Notizen - pro Habit eine JSON-Datei mit
        einer Liste von Check-in-Daten an. Falls DLive später ein eigenes
        Habit-System bekommt, kann diese Methode 1:1 dagegen ausgetauscht
        werden, ohne den Rest der Command Engine anzufassen."""
        basis_name = _sicherer_dateiname(name)
        dateipfad = self._habit_ordner / f"{basis_name}.json"

        if dateipfad.exists():
            with dateipfad.open("r", encoding="utf-8") as f:
                eintrag = json.load(f)
        else:
            eintrag = {"name": basis_name, "eintraege": []}

        heute = date.today().isoformat()
        if heute not in eintrag["eintraege"]:
            eintrag["eintraege"].append(heute)

        with dateipfad.open("w", encoding="utf-8") as f:
            json.dump(eintrag, f, ensure_ascii=False, indent=2)
        return basis_name


def _sicherer_dateiname(text: str) -> str:
    basis = (text or "").strip() or "Ohne Titel"
    for zeichen in r'\/:*?"<>|':
        basis = basis.replace(zeichen, "_")
    return basis
