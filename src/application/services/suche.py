"""Wortweise Suche für DLive-Dienste und Jarvis-Werkzeuge (E20 P1, 30.11.2026).

Vorher verglichen Notiz- und ToDo-Suche den GANZEN Suchbegriff als Teilstring: „Mitschrift zur Industrialisierung“
fand „Mitschrift Industrialisierung“ nicht, „Mathe OR Physik“ fand nichts (live 22.11.). Jetzt zählt jedes
signifikante Wort einzeln – Groß-/Kleinschreibung egal, ein Wortteil genügt („geheim“ findet „Geheimplan“), Zahlen
nur als ganze Zahl („1“ findet nicht „12“). Füllwörter, Suchoperatoren und Gattungswörter wie „Notiz“ oder „ToDo“
sagen nichts über das Thema und werden ignoriert. Enthält ein Begriff kein signifikantes Wort, gilt der alte
Teilstring-Vergleich (ein leerer Begriff passt auf alles).
"""
from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Generic, TypeVar

T = TypeVar("T")

_FUELLWOERTER = frozenset("""
der die das den dem des ein eine einer eines einem einen und oder aber nicht kein keine keinen zu zur zum im in ins
am an auf aus bei mit nach von vom fuer für ueber über unter um vor bis als wie was wer wo welche welcher welches
mein meine meiner meinen meinem meines dein deine deiner deinen unser unsere unserer ich du er sie es wir ihr mir
mich dir ist sind war waren hat habe haben hatte steht stehen gibt alle alles etwas dazu darin drin bitte mal
or and not the of to do for with on at by
notiz notizen mitschrift mitschriften aufschrieb aufschriebe aufzeichnung aufzeichnungen lernzettel unterlage
unterlagen todo todos aufgabe aufgaben
""".split())

TEILWEISE_HOECHSTENS = 5        # bei nur teilweiser Übereinstimmung höchstens so viele Treffer (Rauschen begrenzen)

# ------------------------------------------------------------------ Ergebniszeilen der Such-Werkzeuge
# Ein Format für Erzeuger (Jarvis-Werkzeuge in dlive_tools) und Leser (Quellenbindung): „- id=… title=…“, bei ToDos
# zusätzlich „status=…“ und „due=…“. Die Kopfzeile beginnt mit „Found …“; nur teilweise passende Treffer kündigt sie
# mit „(partial match“ an.
_TREFFERZEILE = re.compile(r"^-\s*id=(\S+)\s+title=(.*?)(?:\s+status=\S+)?(?:\s+due=[^\n]*)?\s*$")
_ID_ANGABE = re.compile(r"^\s*(?:id|note_id|todo_id)\s*[=:]\s*[\"'„“]?([^\s\"'„“”]+)", re.IGNORECASE)


def trefferzeile(kennung: str, titel: str, **felder: str) -> str:
    return f"- id={kennung} title={titel}" + "".join(f" {name}={wert}" for name, wert in felder.items() if wert)


def trefferzeilen(ergebnis: str | None) -> list[tuple[str, str]]:
    """(id, titel) aller Trefferzeilen eines Suchergebnisses – leer bei anderem Format."""
    return [(m.group(1), m.group(2).strip()) for zeile in str(ergebnis or "").splitlines()
            if (m := _TREFFERZEILE.match(zeile.strip()))]


def nur_teilweise(ergebnis: str | None) -> bool:
    kopf = str(ergebnis or "").lstrip().split("\n", 1)[0].casefold()
    return kopf.startswith("found") and "(partial match" in kopf


def id_aus_angabe(wert: object) -> str:
    """ID aus einem Werkzeugargument – auch wenn ein Modell die ganze Ergebniszeile übergibt („id=ab12 title=…“)."""
    text = str(wert or "").strip()
    treffer = _ID_ANGABE.match(text)
    return treffer.group(1) if treffer else text.strip("\"'„“”")


def suchwoerter(begriff: str | None) -> list[str]:
    """Signifikante Suchwörter in Kleinschreibung, ohne Füll-/Gattungswörter und ohne Dubletten.

    Einzelne Buchstaben fallen weg, einzelne Ziffern nicht („Kapitel 3“ → kapitel, 3)."""
    woerter: list[str] = []
    for wort in re.findall(r"\w+", (begriff or "").casefold()):
        wort = wort.strip("_")
        if not wort or wort in _FUELLWOERTER or wort in woerter:
            continue
        if len(wort) < 2 and not wort.isdigit():
            continue
        woerter.append(wort)
    return woerter


def _enthaelt(text_klein: str, wort: str) -> bool:
    if wort.isdigit():
        return re.search(rf"(?<!\d){re.escape(wort)}(?!\d)", text_klein) is not None
    return wort in text_klein


@dataclass(frozen=True, slots=True)
class Treffer(Generic[T]):
    objekt: T
    gefunden: int        # Anzahl der gefundenen Suchwörter
    gesamt: int          # Anzahl der Suchwörter (0 = Teilstring-Vergleich mit dem ganzen Begriff)
    im_titel: int        # davon im Titel gefunden

    @property
    def vollstaendig(self) -> bool:
        return self.gefunden == self.gesamt


def wortweise_suchen(
    objekte: Iterable[T], begriff: str | None, *, titel: Callable[[T], str], text: Callable[[T], str],
) -> tuple[list[Treffer[T]], bool]:
    """Durchsucht Titel und Text der Objekte. Rückgabe ``(treffer, teilweise)``.

    * Objekte mit ALLEN Suchwörtern, mehr Wörter im Titel zuerst, sonst in Eingangsreihenfolge (``teilweise=False``).
    * Nur wenn keines alle enthält: Objekte mit mindestens der Hälfte der Suchwörter (aufgerundet), die besten zuerst,
      höchstens ``TEILWEISE_HOECHSTENS`` – ``teilweise=True``. Der Aufrufer muss das kenntlich machen.
    * Ohne signifikantes Suchwort: Teilstring-Vergleich mit dem ganzen Begriff (leer = alles), ``teilweise=False``.
    """
    liste = list(objekte)
    woerter = suchwoerter(begriff)
    if not woerter:
        phrase = " ".join((begriff or "").casefold().split())
        return [
            Treffer(objekt, 0, 0, 0) for objekt in liste
            if phrase in f"{titel(objekt)}\n{text(objekt)}".casefold()
        ], False

    bewertet: list[tuple[int, Treffer[T]]] = []
    for position, objekt in enumerate(liste):
        titel_klein = (titel(objekt) or "").casefold()
        ganz = f"{titel_klein}\n{(text(objekt) or '').casefold()}"
        gefunden = sum(1 for wort in woerter if _enthaelt(ganz, wort))
        if gefunden:
            im_titel = sum(1 for wort in woerter if _enthaelt(titel_klein, wort))
            bewertet.append((position, Treffer(objekt, gefunden, len(woerter), im_titel)))

    voll = [(p, t) for p, t in bewertet if t.vollstaendig]
    if voll:
        voll.sort(key=lambda pt: (-pt[1].im_titel, pt[0]))
        return [t for _, t in voll], False

    mindestens = math.ceil(len(woerter) / 2)
    teil = [(p, t) for p, t in bewertet if t.gefunden >= mindestens]
    teil.sort(key=lambda pt: (-pt[1].gefunden, -pt[1].im_titel, pt[0]))
    return [t for _, t in teil[:TEILWEISE_HOECHSTENS]], bool(teil)
