"""Chat-Organisation der Jarvis-Seite (F16 Elemente 2–9, Arbeitsauftrag vom 11.12.2026, Paket B).

Vorher: Auf der Jarvis-Seite waren „zu ToDo hinzufügen“, „Als lernplan umsetzen“, „Anpinnen“, „Favoritisieren“,
„Favouriten anzeigen“, „Angepinnte anzeigen“, „Papierkob“ und das Suchfeld ohne Funktion; „Löschen“ entfernte einen
Chat endgültig. Dieses Modul enthält die Logik dafür – ohne GUI, im BESTEHENDEN Dateiformat (F18: keine Migration):

* Chats liegen als ``<Jarvis_Ordner>/<Ordner>/<Titel>.json`` (``chat_speicher`` schreibt atomar, überschreibt nie
  einen anderen Chat). Favorit/Angepinnt sind die schon vorhandenen Felder ``favorit``/``angepinnt``.
* Papierkorb = reservierter Ordner ``_Papierkorb``: „Löschen“ verschiebt den Chat dorthin und merkt sich Herkunftsordner
  und Zeitpunkt; Wiederherstellen legt ihn zurück (ein gleichnamiger Chat wird nie überschrieben – dann „Titel (2)“);
  endgültig gelöscht wird nur dort.
* Suche wortweise über Titel und Nachrichten (dieselbe Suche wie bei Notizen, ToDos und Terminen).
* Vorschläge für „ToDo aus dem Chat“ (markierter Text, sonst die letzte eigene Nachricht) und „Chat → Lernplan“.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from src.application.services import chat_speicher
from src.application.services.suche import wortweise_suchen

log = logging.getLogger(__name__)

PAPIERKORB = "_Papierkorb"
MARKIERUNGEN = ("favorit", "angepinnt")
_TODO_MAX = 120


@dataclass(frozen=True)
class ChatEintrag:
    pfad: Path
    titel: str
    ordner: str
    favorit: bool = False
    angepinnt: bool = False
    nachrichten: int = 0
    geaendert: float = 0.0
    geloescht_am: str = ""
    herkunft: str = ""
    auszug: str = ""                    # bei Suchtreffern: die passende Stelle


def ist_reserviert(ordner: str | None) -> bool:
    """Der Papierkorb-Ordner darf nicht als normaler Ordner angelegt oder als Ziel gewählt werden."""
    return str(ordner or "").strip().casefold() == PAPIERKORB.casefold()


def lesen(pfad: Path) -> dict[str, Any] | None:
    """Chat-Datei lesen; unlesbare Dateien werden übersprungen (nie verändert)."""
    try:
        daten = json.loads(Path(pfad).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        log.warning("Chat-Datei nicht lesbar, übersprungen: %s", Path(pfad).name)
        return None
    return daten if isinstance(daten, dict) else None


def _eintrag(pfad: Path, daten: dict[str, Any], auszug: str = "") -> ChatEintrag:
    try:
        geaendert = pfad.stat().st_mtime
    except OSError:
        geaendert = 0.0
    return ChatEintrag(
        pfad=pfad, titel=str(daten.get("titel") or pfad.stem), ordner=pfad.parent.name,
        favorit=bool(daten.get("favorit")), angepinnt=bool(daten.get("angepinnt")),
        nachrichten=len(daten.get("direkter_chat") or []), geaendert=geaendert,
        geloescht_am=str(daten.get("geloescht_am") or ""), herkunft=str(daten.get("papierkorb_herkunft") or ""),
        auszug=auszug,
    )


def _dateien(wurzel: Path, *, papierkorb: bool) -> list[Path]:
    wurzel = Path(wurzel)
    if not wurzel.is_dir():
        return []
    if papierkorb:
        return sorted((wurzel / PAPIERKORB).glob("*.json")) if (wurzel / PAPIERKORB).is_dir() else []
    return sorted(p for ordner in wurzel.iterdir() if ordner.is_dir() and not ist_reserviert(ordner.name)
                  for p in ordner.glob("*.json"))


def alle_chats(wurzel: Path, *, papierkorb: bool = False) -> list[ChatEintrag]:
    """Alle gespeicherten Chats (ohne Papierkorb) bzw. nur die im Papierkorb – zuletzt geänderte zuerst."""
    eintraege = []
    for pfad in _dateien(wurzel, papierkorb=papierkorb):
        daten = lesen(pfad)
        if daten is not None:
            eintraege.append(_eintrag(pfad, daten))
    schluessel = (lambda e: e.geloescht_am) if papierkorb else (lambda e: e.geaendert)
    return sorted(eintraege, key=schluessel, reverse=True)


def gefiltert(wurzel: Path, feld: str) -> list[ChatEintrag]:
    if feld not in MARKIERUNGEN:
        raise ValueError(f"Unbekannte Markierung: {feld}")
    return [e for e in alle_chats(wurzel) if getattr(e, feld)]


def markieren(pfad: Path, feld: str, wert: bool) -> dict[str, Any]:
    """Favorit/Angepinnt in der Chat-Datei setzen (atomar, sonst unverändert) und die gespeicherten Daten zurückgeben."""
    if feld not in MARKIERUNGEN:
        raise ValueError(f"Unbekannte Markierung: {feld}")
    daten = lesen(pfad)
    if daten is None:
        raise FileNotFoundError(f"Chat nicht lesbar: {Path(pfad).name}")
    daten[feld] = bool(wert)
    chat_speicher.schreiben(Path(pfad), daten)
    return daten


def in_papierkorb(pfad: Path, wurzel: Path) -> Path:
    """Chat in den Papierkorb verschieben (Herkunft + Zeitpunkt im Chat). Das Original wird erst entfernt, wenn die
    Kopie im Papierkorb nachweislich lesbar ist. → neuer Pfad."""
    pfad, wurzel = Path(pfad), Path(wurzel)
    if ist_reserviert(pfad.parent.name):
        raise ValueError("Der Chat liegt bereits im Papierkorb.")
    daten = lesen(pfad)
    if daten is None:
        raise FileNotFoundError(f"Chat nicht lesbar: {pfad.name}")
    daten["papierkorb_herkunft"] = pfad.parent.name
    daten["geloescht_am"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    ziel = chat_speicher.zielpfad(wurzel, PAPIERKORB, pfad.stem)
    chat_speicher.schreiben(ziel, daten)
    if lesen(ziel) != daten:
        raise OSError("Der Chat konnte nicht sicher in den Papierkorb gelegt werden – nichts gelöscht.")
    pfad.unlink()
    return ziel


def wiederherstellen(pfad: Path, wurzel: Path) -> Path:
    """Chat aus dem Papierkorb in seinen Herkunftsordner zurücklegen (sonst „Allgemein“) – nie über einen anderen."""
    pfad, wurzel = Path(pfad), Path(wurzel)
    if not ist_reserviert(pfad.parent.name):
        raise ValueError("Nur Chats im Papierkorb lassen sich wiederherstellen.")
    daten = lesen(pfad)
    if daten is None:
        raise FileNotFoundError(f"Chat nicht lesbar: {pfad.name}")
    herkunft = str(daten.pop("papierkorb_herkunft", "") or chat_speicher.STANDARD_ORDNER)
    daten.pop("geloescht_am", None)
    if ist_reserviert(herkunft):
        herkunft = chat_speicher.STANDARD_ORDNER
    daten["ordner"] = herkunft
    ziel = chat_speicher.zielpfad(wurzel, herkunft, daten.get("titel") or pfad.stem)
    chat_speicher.schreiben(ziel, daten)
    if lesen(ziel) != daten:
        raise OSError("Der Chat konnte nicht wiederhergestellt werden – er bleibt im Papierkorb.")
    pfad.unlink()
    return ziel


def endgueltig_loeschen(pfad: Path, wurzel: Path) -> None:
    """Nur Chats IM Papierkorb endgültig löschen (Schutz gegen versehentliches Löschen woanders)."""
    pfad = Path(pfad)
    if pfad.resolve().parent != (Path(wurzel) / PAPIERKORB).resolve():
        raise PermissionError("Endgültig gelöscht wird nur im Papierkorb.")
    pfad.unlink()


def _nachrichten_text(daten: dict[str, Any]) -> str:
    return "\n".join(str(m.get("text") or "") for m in daten.get("direkter_chat") or [] if isinstance(m, dict))


def suchen(wurzel: Path, anfrage: str) -> tuple[list[ChatEintrag], bool]:
    """Wortweise Suche über Titel und Nachrichten aller Chats (ohne Papierkorb). → (Treffer mit Auszug, teilweise)."""
    kandidaten = []
    for pfad in _dateien(wurzel, papierkorb=False):
        daten = lesen(pfad)
        if daten is not None:
            kandidaten.append((pfad, daten))
    treffer, teilweise = wortweise_suchen(
        kandidaten, anfrage, titel=lambda k: str(k[1].get("titel") or k[0].stem), text=lambda k: _nachrichten_text(k[1]))
    woerter = [w for w in re.findall(r"\w+", (anfrage or "").casefold()) if len(w) > 2]
    ergebnis = []
    for t in treffer:
        pfad, daten = t.objekt
        ergebnis.append(_eintrag(pfad, daten, _auszug(daten, woerter)))
    return ergebnis, teilweise


def _auszug(daten: dict[str, Any], woerter: list[str], laenge: int = 90) -> str:
    for nachricht in daten.get("direkter_chat") or []:
        text = " ".join(str(nachricht.get("text") or "").split()) if isinstance(nachricht, dict) else ""
        klein = text.casefold()
        stelle = min((klein.find(w) for w in woerter if w in klein), default=-1)
        if stelle >= 0:
            start = max(0, stelle - 25)
            return ("…" if start else "") + text[start:start + laenge] + ("…" if start + laenge < len(text) else "")
    return ""


def todo_vorschlag(chat_meta: dict[str, Any], markiert: str = "") -> str:
    """Titelvorschlag für ein ToDo: der markierte Text, sonst die letzte eigene Nachricht – eine Zeile, gekürzt,
    ohne „Du:“/„Jarvis:“-Präfix. Leer, wenn es nichts gibt."""
    text = str(markiert or "").strip()
    if not text:
        eigene = [m for m in chat_meta.get("direkter_chat") or [] if isinstance(m, dict) and m.get("rolle") == "user"]
        text = str(eigene[-1].get("text") or "") if eigene else ""
    zeilen = [z.strip() for z in text.splitlines() if z.strip()]
    text = re.sub(r"^(?:du|jarvis)\s*:\s*", "", zeilen[0], flags=re.IGNORECASE) if zeilen else ""
    text = " ".join(text.split())
    return text if len(text) <= _TODO_MAX else text[:_TODO_MAX - 1].rstrip() + "…"


def lernplan_aus_chat(chat_meta: dict[str, Any], titel: str) -> dict[str, str] | None:
    """Lernplan-Vorschlag wie „Notiz → Lernplan“: Name = Chattitel, Thema = erste eigene Frage, Notizen = Verlauf mit dem
    Hinweis, dass Jarvis-Antworten ungeprüft sind. None bei leerem Chat."""
    nachrichten = [m for m in chat_meta.get("direkter_chat") or [] if isinstance(m, dict) and str(m.get("text") or "").strip()]
    if not nachrichten:
        return None
    erste_frage = next((str(m["text"]) for m in nachrichten if m.get("rolle") == "user"), str(nachrichten[0]["text"]))
    verlauf = "\n\n".join(f"{'Du' if m.get('rolle') == 'user' else 'Jarvis'}: {str(m['text']).strip()}" for m in nachrichten)
    name = " ".join(str(titel or "").split()) or "Lernplan aus Jarvis-Chat"
    return {
        "name": name,
        "thema": " ".join(erste_frage.split())[:120],
        "notizen": f"Aus dem Jarvis-Chat „{name}“ – Antworten von Jarvis sind ungeprüft.\n\n{verlauf}",
    }
