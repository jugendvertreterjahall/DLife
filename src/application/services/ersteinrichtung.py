"""Stand der Ersteinrichtung je Datenordner (E41): neu oder schon benutzt, abgeschlossen, Profilname.

Grundsatz (Korrektur nach dem Praxistest 13.12.): Ein Konto, das schon benutzt wird, wird **nie** (erneut) eingerichtet.
Ob ein Datenordner schon benutzt wird, entscheidet ``vorhandene_nutzung`` – beim Programmstart, bevor DLife selbst
Ordner anlegt. Nur ganz neue Nutzer sehen beim ersten Start die Einführung und die kurze Einrichtungsprüfung, die nur
das zeigt, was wirklich noch fehlt. Alles Weitere liegt unter „Einstellungen → Einrichtung“.

Abnahmetest 13.12. (B1): Ein ganz neues Profil wird beim allerersten Start sofort als „neu“ vermerkt – bevor DLife
Bereichsordner und Datenbank anlegt. So gilt ein abgebrochener Erststart (Rechtstexte abgelehnt, Fenster geschlossen,
Absturz) beim nächsten Start nicht fälschlich als „schon benutzt“, und Einführung und kurze Prüfung kommen trotzdem.

Gespeichert in ``<Daten>/Einstellungen/ersteinrichtung.json`` – ohne Zugangsdaten.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

#: Was DLife selbst anlegt, bevor ein Nutzer etwas tut – zählt nicht als „schon benutzt“.
NICHT_NUTZUNG = {"System", "Benutzer", "Backups", "Einstellungen"}
#: Bereiche der kurzen Einrichtungsprüfung (nur die fehlenden werden angezeigt).
BEREICHE = ("profil", "ki", "schule", "mail")


def vorhandene_nutzung(datenordner: Path) -> bool:
    """True, wenn im Datenordner schon etwas aus früherer Nutzung liegt (Datenbank, Aufgaben, Einstellungen …)."""
    ordner = Path(datenordner)
    try:
        return any(eintrag.name not in NICHT_NUTZUNG for eintrag in ordner.iterdir())
    except OSError:
        return False


def bestehende_nutzung_ermitteln(datenordner: Path) -> bool:
    """Beim Programmstart – bevor DLife eigene Ordner anlegt – feststellen, ob dieses Konto schon benutzt wurde.

    Ein leerer Datenordner wird sofort als „neues Profil“ vermerkt. Spätere Starts erkennen daran ein neues Profil auch
    dann, wenn ein abgebrochener erster Start schon Ordner hinterlassen hat (Abnahmetest B1)."""
    stand = Ersteinrichtung(datenordner)
    if stand.neues_profil and not stand.bestehend:
        return False
    if vorhandene_nutzung(datenordner):
        return True
    try:
        stand.neu_markieren()
    except OSError:
        pass                        # nur ein Komfortvermerk – ohne ihn verhält sich DLife wie bisher
    return False


class Ersteinrichtung:
    def __init__(self, datenordner: Path):
        self.datei = Path(datenordner) / "Einstellungen" / "ersteinrichtung.json"

    def _laden(self) -> dict:
        try:
            daten = json.loads(self.datei.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return daten if isinstance(daten, dict) else {}

    def _speichern(self, daten: dict) -> None:
        self.datei.parent.mkdir(parents=True, exist_ok=True)
        from src.infrastructure.security.secret_store import atomar_schreiben
        atomar_schreiben(self.datei, json.dumps(daten, ensure_ascii=False, indent=1))

    @property
    def noetig(self) -> bool:
        return not self._laden().get("abgeschlossen")

    @property
    def bestehend(self) -> bool:
        return bool(self._laden().get("bestehende_nutzung"))

    @property
    def neues_profil(self) -> bool:
        return bool(self._laden().get("neues_profil"))

    def neu_markieren(self) -> None:
        daten = self._laden()
        daten.setdefault("neues_profil", datetime.now().replace(microsecond=0).isoformat())
        self._speichern(daten)

    @property
    def automatisch_zeigen(self) -> bool:
        """Beim Start nur einmal von selbst öffnen – und nie für ein schon benutztes Konto."""
        daten = self._laden()
        return not daten.get("abgeschlossen") and not daten.get("automatisch_gezeigt")

    def automatisch_gezeigt(self) -> None:
        daten = self._laden()
        daten["automatisch_gezeigt"] = datetime.now().replace(microsecond=0).isoformat()
        self._speichern(daten)

    def als_bestehend_markieren(self) -> None:
        """Schon benutztes Konto: als eingerichtet vermerken, damit nie eine Einrichtung erscheint."""
        daten = self._laden()
        daten.setdefault("abgeschlossen", datetime.now().replace(microsecond=0).isoformat())
        daten["bestehende_nutzung"] = True
        self._speichern(daten)

    @property
    def profilname(self) -> str:
        return str(self._laden().get("profilname") or "")

    def profilname_setzen(self, name: str) -> None:
        daten = self._laden()
        daten["profilname"] = " ".join((name or "").split())[:40]
        self._speichern(daten)

    def abschliessen(self, uebersprungen: list[str] | tuple[str, ...] = ()) -> None:
        daten = self._laden()
        daten["abgeschlossen"] = datetime.now().replace(microsecond=0).isoformat()
        daten["uebersprungen"] = sorted(set(uebersprungen) & set(BEREICHE))
        self._speichern(daten)

    @property
    def einfuehrung_gesehen(self) -> bool:
        return bool(self._laden().get("einfuehrung_gesehen"))

    def einfuehrung_gesehen_merken(self) -> None:
        daten = self._laden()
        daten["einfuehrung_gesehen"] = datetime.now().replace(microsecond=0).isoformat()
        self._speichern(daten)
