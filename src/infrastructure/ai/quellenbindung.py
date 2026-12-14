"""F21 Stufe 1 – Quellenbindung für Jarvis-Antworten über eigene Notizen (Freigabe des Nutzers 21.11.2026).

Ausgangslage (Messung 21.11., echter Jarvis-Pfad, Wegwerf-Notizen): 7 von 8 Anfragen nach Notizinhalten endeten
mit ``completed``, obwohl keine Notiz gelesen wurde; die Antworten enthielten erfundene Inhalte – auch bei der
reinen Suche „Suche meine Mitschrift …“. Ein besserer Systemprompt allein verhindert das nicht.

Technische Regeln (durchgesetzt in ``CodingAgentSession._chat_abschluss``):
* Ein Suchtreffer belegt nur, DASS eine Notiz mit diesem Titel existiert – nie ihren Inhalt.
* Nur ein erfolgreiches ``read_note`` mit Notiztext belegt Inhalt.
* Solange keine Notiz gelesen wurde, erscheint bei Notizfragen KEIN Modelltext, sondern ein fester Text aus
  diesem Quellenbuch: bei Inhaltsfragen mit Status ``failed`` (vorher höchstens eine Korrekturrunde, falls das
  Lesen gar nicht versucht wurde), bei reinen Titelfragen die tatsächlichen Suchergebnisse.
* Das Belegfeld sagt, WORAUF eine Antwort beruht. Es ist keine Faktenprüfung: Ob jede Angabe einer Antwort in der
  gelesenen Notiz steht, prüft Stufe 1 nicht (Stufe 2, Abdeckungsprüfung). Deshalb heißt nichts hier „verified“.
  Seit F24 (22.11.): ``quellenlage`` unterscheidet nicht gesucht / Suche gescheitert / nicht gefunden / gefunden /
  Lesen gescheitert / gelesen, und ``inhaltlich_geprueft`` steht ausdrücklich auf False.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from src.application.services.suche import id_aus_angabe, nur_teilweise, trefferzeilen
from src.infrastructure.ai.aufgaben_klassifikation import Notizabsicht

BELEG_GELESEN = "notiz_gelesen"
BELEG_NUR_TITEL = "nur_titel"
BELEG_NICHT_GELESEN = "nicht_gelesen"

# Quellenlage (F24/B1, 22.11.): unterscheidet, was ``art`` zusammenfasst. Reihenfolge = Vorrang bei der Auswertung.
LAGE_GELESEN = "gelesen"                        # mindestens eine Notiz erfolgreich gelesen
LAGE_NICHT_GEFUNDEN = "nicht_gefunden"          # Suche(n) liefen, keine passende Notiz
LAGE_LESEN_GESCHEITERT = "lesen_gescheitert"    # Lesen versucht, keiner erfolgreich
LAGE_GEFUNDEN = "gefunden"                      # Notiz gefunden, Lesen nicht versucht
LAGE_SUCHE_GESCHEITERT = "suche_gescheitert"    # Suche versucht, keine erfolgreich
LAGE_NICHT_GESUCHT = "nicht_gesucht"            # weder gesucht noch gelesen

# Kopfzeilen (F24/B2–B3): sagen nur, was nachgewiesen ist. „Gelesen“ heißt NICHT, dass die Antwort stimmt – das hat
# Variante S (22.11.) gezeigt: Modelle schrieben auch nach erfolgreichem Lesen Unbelegtes.
LAGE_TEXT = {
    LAGE_GELESEN: "Notiz gelesen – Antwort nach dem Lesen erstellt; ob ihre Aussagen in der Notiz stehen, wurde nicht geprüft",
    LAGE_NICHT_GEFUNDEN: "keine passende Notiz gefunden – keine Notizinhalte wiedergegeben",
    LAGE_LESEN_GESCHEITERT: "Lesen der Notiz gescheitert – keine Notizinhalte wiedergegeben",
    LAGE_GEFUNDEN: "Notiz gefunden, aber nicht gelesen – keine Notizinhalte wiedergegeben",
    LAGE_SUCHE_GESCHEITERT: "Notizsuche gescheitert – keine Notizinhalte wiedergegeben",
    LAGE_NICHT_GESUCHT: "keine Notiz gesucht oder gelesen – keine Notizinhalte wiedergegeben",
}
TITEL_TEXT = "nur Titel aus der Notizsuche – Inhalte nicht gelesen und nicht wiedergegeben"   # Titelfrage mit Treffern

_LESEGRUND = {
    "NOT_FOUND": "keine Notiz mit dieser ID",
    "INVALID_ARGUMENT": "ungültige Angabe",
    "PERMISSION_DENIED": "nicht erlaubt",
    "NOT_PERMITTED": "nicht erlaubt",
    "NOT_CONFIRMED": "nicht bestätigt",
    "USER_REJECTED": "abgelehnt",
    "KEIN_NOTIZTEXT": "das Werkzeug meldete Erfolg, lieferte aber keinen Notiztext",
}


def _kurz(text: Any, laenge: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= laenge else text[: laenge - 1].rstrip() + "…"


def _als_text(wert: Any) -> str:
    if wert is None:
        return ""
    return wert if isinstance(wert, str) else json.dumps(wert, ensure_ascii=False, default=str)


def suchtreffer(ergebnis: Any) -> bool | None:
    """Hat eine erfolgreiche Notizsuche etwas gefunden? True/False – None, wenn das Format unbekannt ist.

    Format von ``DLiveInternalTools.tool_search_notes`` seit E20 (J11): Kopfzeile „Found notes (2):“ bzw. „Found notes
    (partial match: …):“, darunter je Treffer „- id=… title=…“; ohne Treffer „No matching notes found.“ Das frühere
    Format „Found notes: A, B“ (nur Titel) wird weiter erkannt."""
    if ergebnis is None:
        return False
    if isinstance(ergebnis, (list, tuple, dict)):
        return bool(ergebnis)
    text = str(ergebnis).strip()
    klein = text.casefold()
    if not text or klein.startswith(("no matching notes", "keine passende")):
        return False
    if klein.startswith("found notes:"):
        return bool(text.split(":", 1)[1].strip())
    if klein.startswith("found notes"):
        return bool(trefferzeilen(text)) or None
    return None


@dataclass(frozen=True, slots=True)
class Suchvorgang:
    query: str
    erfolg: bool
    ergebnis: str = ""
    treffer: bool | None = None
    fehler: str = ""
    titel: tuple[str, ...] = ()     # Titel der Treffer (Format seit E20, mit IDs) – ohne IDs, für die Anzeige
    teilweise: bool = False         # nur teilweise passende Treffer (nicht alle Suchwörter gefunden)

    def text(self) -> str:
        suche = f"Notizsuche „{self.query}“" if self.query else "Notizsuche (ohne Suchbegriff)"
        if not self.erfolg:
            return f"{suche}: fehlgeschlagen ({self.fehler or 'ohne Fehlerangabe'})"
        if self.treffer is False:
            return f"{suche}: keine passende Notiz gefunden"
        if self.titel:
            art = "nur teilweise passende Treffer" if self.teilweise else "gefunden"
            return f"{suche}: {art} – {_kurz(', '.join(self.titel), 300)}"
        if self.ergebnis.casefold().startswith("found notes:"):
            return f"{suche}: gefunden – {self.ergebnis.split(':', 1)[1].strip()}"
        return f"{suche}: Ergebnis – {self.ergebnis}"


@dataclass(frozen=True, slots=True)
class Lesevorgang:
    note_id: str
    erfolg: bool
    zeichen: int = 0
    pruefsumme: str = ""        # SHA-256 (gekürzt) des gelesenen Textes – belegt, WAS gelesen wurde, ohne ihn zu speichern
    fehlertyp: str = ""
    fehler: str = ""
    titel: str = ""             # aus einem vorherigen Suchergebnis dieses Laufs (B5, seit E20); sonst leer

    def text(self) -> str:
        notiz = f"Notiz „{self.titel or self.note_id}“" if (self.titel or self.note_id) else "Notiz (ohne ID)"
        if self.erfolg:
            return f"{notiz} gelesen ({self.zeichen} Zeichen)"
        return f"{notiz} lesen: fehlgeschlagen ({_LESEGRUND.get(self.fehlertyp, 'Fehler beim Lesen')})"


class Quellenbuch:
    """Was ein Chat-Lauf über eigene Notizen tatsächlich gesucht und gelesen hat – in zeitlicher Reihenfolge."""

    def __init__(self) -> None:
        self.vorgaenge: list[Suchvorgang | Lesevorgang] = []
        self._titel_je_id: dict[str, str] = {}      # aus den Suchergebnissen dieses Laufs (B5)

    def erfasse(self, werkzeug: str, argumente: Any, ergebnis: Any) -> None:
        """Ein tatsächlich ausgeführter Werkzeugaufruf (keine Cache-Wiederholung). Andere Werkzeuge: ignoriert.

        Als gelesen zählt nur ``success is True`` UND ``status == "success"`` UND ein Notiztext (str) –
        ein „Erfolg“ ohne Text oder ein Ergebnis in falscher Form belegt keinen Inhalt."""
        name = str(werkzeug or "").removeprefix("tool_")
        if name not in {"search_notes", "read_note"}:
            return
        argumente = argumente if isinstance(argumente, dict) else {}
        ergebnis = ergebnis if isinstance(ergebnis, dict) else {}
        erfolg = ergebnis.get("success") is True and ergebnis.get("status") == "success"
        fehler = ergebnis.get("error") if isinstance(ergebnis.get("error"), dict) else {}
        if name == "search_notes":
            roh = ergebnis.get("result")
            eintraege = trefferzeilen(roh) if erfolg and isinstance(roh, str) else []
            for kennung, titel in eintraege:
                self._titel_je_id[kennung] = titel
            self.vorgaenge.append(Suchvorgang(
                query=_kurz(argumente.get("query", ""), 80), erfolg=erfolg,
                ergebnis=_kurz(_als_text(roh), 300) if erfolg else "",
                treffer=suchtreffer(roh) if erfolg else None,
                fehler="" if erfolg else _kurz(fehler.get("message", ""), 140),
                titel=tuple(_kurz(titel, 80) for _, titel in eintraege),
                teilweise=bool(eintraege) and nur_teilweise(roh),
            ))
            return
        inhalt = ergebnis.get("result")
        gelesen = erfolg and isinstance(inhalt, str)
        kennung = id_aus_angabe(argumente.get("note_id", ""))
        self.vorgaenge.append(Lesevorgang(
            note_id=_kurz(kennung, 80), erfolg=gelesen, titel=_kurz(self._titel_je_id.get(kennung, ""), 80),
            zeichen=len(inhalt) if gelesen else 0,
            pruefsumme=hashlib.sha256(inhalt.encode("utf-8")).hexdigest()[:16] if gelesen else "",
            fehlertyp="" if gelesen else ("KEIN_NOTIZTEXT" if erfolg else str(fehler.get("type") or "UNKNOWN_ERROR")),
            fehler="" if gelesen else _kurz(fehler.get("message", ""), 140),
        ))

    # ------------------------------------------------------------------ Abfragen
    @property
    def suchen(self) -> list[Suchvorgang]:
        return [v for v in self.vorgaenge if isinstance(v, Suchvorgang)]

    @property
    def lesen(self) -> list[Lesevorgang]:
        return [v for v in self.vorgaenge if isinstance(v, Lesevorgang)]

    @property
    def gelesen(self) -> list[Lesevorgang]:
        return [v for v in self.lesen if v.erfolg]

    @property
    def lesen_versucht(self) -> bool:
        return bool(self.lesen)

    @property
    def suche_erfolgreich(self) -> bool:
        return any(v.erfolg for v in self.suchen)

    @property
    def nichts_gefunden(self) -> bool:
        """Alle erfolgreichen Suchen ohne Treffer (und mindestens eine lief)."""
        erfolgreich = [v for v in self.suchen if v.erfolg]
        return bool(erfolgreich) and all(v.treffer is False for v in erfolgreich)

    @property
    def quellenlage(self) -> str:
        """Feinere Stufe als ``art`` (F24/B1): gelesen > nicht gefunden > Lesen gescheitert > gefunden >
        Suche gescheitert > nicht gesucht. „Nicht gefunden“ geht vor „Lesen gescheitert“, weil ein Leseversuch nach
        einer Suche ohne Treffer nur geraten sein kann (live 17.11.: read_note mit geratener ID)."""
        if self.gelesen:
            return LAGE_GELESEN
        if self.nichts_gefunden:
            return LAGE_NICHT_GEFUNDEN
        if self.lesen_versucht:
            return LAGE_LESEN_GESCHEITERT
        if self.suche_erfolgreich:
            return LAGE_GEFUNDEN
        if self.suchen:
            return LAGE_SUCHE_GESCHEITERT
        return LAGE_NICHT_GESUCHT

    def zeilen(self) -> list[str]:
        return [vorgang.text() for vorgang in self.vorgaenge]

    def beleg(self, absicht: Notizabsicht) -> dict[str, Any]:
        """Belegfeld für Ergebnis und Thinking-Panel: Herkunft der Antwort – keine Faktenprüfung.

        ``art`` (unverändert seit F21): notiz_gelesen / nur_titel / nicht_gelesen. ``quellenlage`` unterscheidet
        nicht gefunden, gefunden, Lesen gescheitert usw.; ``inhaltlich_geprueft`` ist in Stufe 1 immer False."""
        lage = self.quellenlage
        if lage == LAGE_GELESEN:
            art = BELEG_GELESEN
        elif absicht is Notizabsicht.TITEL and self.suche_erfolgreich:
            art = BELEG_NUR_TITEL
        else:
            art = BELEG_NICHT_GELESEN
        text = TITEL_TEXT if art == BELEG_NUR_TITEL and lage != LAGE_NICHT_GEFUNDEN else LAGE_TEXT[lage]
        return {
            "art": art, "quellenlage": lage, "inhaltlich_geprueft": False, "text": text,
            "notizabsicht": absicht.value, "quellen": self.zeilen(),
            "gelesene_notizen": [
                {"note_id": v.note_id, "titel": v.titel, "zeichen": v.zeichen, "pruefsumme": v.pruefsumme}
                for v in self.gelesen
            ],
        }

    # ------------------------------------------------------------------ feste Antworttexte (statt Modelltext)
    def antwort_inhalt_nicht_gelesen(self) -> str:
        if self.nichts_gefunden:
            kopf = "Ich habe keine passende Notiz gefunden"
        elif self.lesen_versucht:
            kopf = "Ich konnte den Inhalt deiner Notiz nicht lesen"
        else:
            kopf = "Ich habe keine Notiz gelesen"
        return "\n".join([
            f"{kopf}; die Aufgabe ist deshalb nicht als erledigt gewertet. Ohne gelesene Notiz gebe ich keine "
            "Notizinhalte wieder.",
            "",
            "Was Jarvis versucht hat:",
            *(f"- {zeile}" for zeile in (self.zeilen() or ["Es wurde keine Notiz gesucht oder gelesen."])),
        ])

    def antwort_titel(self) -> str:
        return "\n".join([
            "Ergebnis der Notizsuche (nur Titel – Inhalte habe ich nicht gelesen):",
            *(f"- {zeile}" for zeile in self.zeilen()),
        ])

    def antwort_suche_fehlgeschlagen(self) -> str:
        kopf = "Die Notizsuche ist nicht gelungen" if self.suchen else "Ich habe deine Notizen nicht durchsucht"
        return "\n".join([
            f"{kopf}; die Aufgabe ist deshalb nicht als erledigt gewertet.",
            "",
            "Was Jarvis versucht hat:",
            *(f"- {zeile}" for zeile in (self.zeilen() or ["Es wurde keine Notiz gesucht."])),
        ])

    def quellenzeile(self) -> str:
        """Zeile unter einer Antwort, die sich auf gelesene Notizen stützt."""
        ids = ", ".join(f"„{v.titel or v.note_id}“" for v in self.gelesen)
        wort = "Notiz" if len(self.gelesen) == 1 else "Notizen"
        return f"Quelle: {wort} {ids} gelesen. Die Antwort wurde nicht automatisch mit dem Notiztext abgeglichen."


def kein_notizwerkzeug(absicht: Notizabsicht) -> tuple[str, str, dict[str, Any]]:
    """Notizfrage, aber kein Notizwerkzeug freigegeben (z. B. vom Nutzer gesperrt): Antwort, Hinweis, Beleg."""
    hinweis = "Für diese Anfrage ist kein Notizwerkzeug freigegeben; deine Notizen wurden weder durchsucht noch gelesen."
    antwort = f"Ich kann deine Notizen hier nicht lesen und gebe deshalb keine Notizinhalte wieder. {hinweis}"
    return antwort, hinweis, Quellenbuch().beleg(absicht)
