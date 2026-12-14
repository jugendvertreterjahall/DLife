"""Command Router: bildet Command.typ auf die passende DLiveBruecke-Methode
ab und liefert ein VerarbeitungsErgebnis für die History zurück (siehe
Spezifikation Abschnitt 4: 'Command -> Command Router -> bestehende
DLive-Funktion')."""
from __future__ import annotations

from .commands import TYP_HABIT, TYP_KALENDER, TYP_NOTIZ, TYP_TODO, ValidierungsFehler, validiere
from .dlive_integration import DLiveBruecke
from .models import Command, VerarbeitungsErgebnis


class CommandRouter:
    def __init__(self, bruecke: DLiveBruecke):
        self._bruecke = bruecke

    def ausfuehren(self, command: Command) -> VerarbeitungsErgebnis:
        try:
            daten = validiere(command.typ, command.daten)
        except ValidierungsFehler as exc:
            return VerarbeitungsErgebnis(
                erfolgreich=False, typ=command.typ, titel="", fehler=str(exc)
            )

        anzeige_titel = daten.get("titel") or daten.get("name") or ""
        try:
            if command.typ == TYP_TODO:
                titel = self._bruecke.todo_erstellen(daten["titel"], daten["beschreibung"])
            elif command.typ == TYP_NOTIZ:
                titel = self._bruecke.notiz_erstellen(daten["titel"], daten["inhalt"])
            elif command.typ == TYP_KALENDER:
                titel = self._bruecke.kalender_termin_erstellen(
                    daten["titel"], daten["datum"], daten["uhrzeit"]
                )
            elif command.typ == TYP_HABIT:
                titel = self._bruecke.habit_eintragen(daten["name"])
            else:  # pragma: no cover - bereits durch validiere() ausgeschlossen
                raise ValidierungsFehler(f"Unbekannter Command-Typ '{command.typ}'.")
        except Exception as exc:  # bewusst breit: DLive darf NIE abstürzen
            return VerarbeitungsErgebnis(
                erfolgreich=False, typ=command.typ, titel=anzeige_titel, fehler=str(exc)
            )

        return VerarbeitungsErgebnis(erfolgreich=True, typ=command.typ, titel=titel)
