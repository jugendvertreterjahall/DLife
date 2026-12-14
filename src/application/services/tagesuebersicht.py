"""Startseite „Heute“ (E37 F2, 12.12.2026): bündelt, was heute ansteht – nur aus vorhandenen Modulen, ohne KI.

Lokal und sofort: Aufgaben (ToDo-Dienst), Termine (Kalender samt Hobby-Trainings und Lernschritten mit Datum),
aktive Lernpläne, Hobbys, Noten (Notenverlauf). Netzteile (Postfach, Outlook/Teams) holt die Oberfläche nur, wenn
sie eingerichtet sind, im Hintergrund. Alles kommt aus dem Datenordner des angemeldeten Kontos.

Ehrliche Grenzen: Aufgaben speichern keinen Erledigt-Zeitpunkt – gezählt wird „erledigt insgesamt“, nicht „diese
Woche“. Fehlerhafte Einträge werden übersprungen, nie geraten.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

WOCHENTAGE = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
MONATE = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November",
          "Dezember")


@dataclass(frozen=True)
class Aufgabe:
    id: str
    titel: str
    datum: date | None
    uhrzeit: str = ""
    prioritaet: str = ""
    ueberfaellig: bool = False


@dataclass(frozen=True)
class Termin:
    titel: str
    tag: date
    uhrzeit: str = ""
    quelle: str = "kalender"        # kalender | hobby | lernplan | outlook
    kategorie: str = ""


@dataclass(frozen=True)
class LernplanStand:
    name: str
    fortschritt: int
    naechster_schritt: str
    modul: str = ""
    offen: int = 0
    plan: Any = None                # die Karte – zum Öffnen


@dataclass(frozen=True)
class HobbyStand:
    name: str
    letztes_training: date | None
    trainings_30_tage: int
    minuten_30_tage: int


@dataclass(frozen=True)
class NotenStand:
    schnitt: float | None
    anzahl: int
    letzte: str = ""
    schuljahr: str = ""


@dataclass
class Tagesuebersicht:
    heute: date
    aufgaben_ueberfaellig: list[Aufgabe] = field(default_factory=list)
    aufgaben_heute: list[Aufgabe] = field(default_factory=list)
    aufgaben_offen: int = 0
    aufgaben_erledigt: int = 0
    erinnerungen: list[str] = field(default_factory=list)
    termine_heute: list[Termin] = field(default_factory=list)
    termine_demnaechst: list[Termin] = field(default_factory=list)
    lernplaene: list[LernplanStand] = field(default_factory=list)
    hobbys: list[HobbyStand] = field(default_factory=list)
    noten: NotenStand | None = None


def _datum(text: Any) -> date | None:
    if isinstance(text, date):
        return text
    for muster in ("%Y-%m-%d", "%d.%m.%Y", "%d.%m.%y"):
        try:
            return datetime.strptime(str(text or "").strip(), muster).date()
        except ValueError:
            continue
    return None


def begruessung(jetzt: datetime) -> str:
    if jetzt.hour < 11:
        return "Guten Morgen"
    if jetzt.hour < 18:
        return "Guten Tag"
    return "Guten Abend"


def datum_lang(tag: date) -> str:
    return f"{WOCHENTAGE[tag.weekday()]}, {tag.day}. {MONATE[tag.month - 1]} {tag.year}"


def tag_kurz(tag: date, heute: date) -> str:
    if tag == heute:
        return "heute"
    if tag == heute + timedelta(days=1):
        return "morgen"
    if tag == heute - timedelta(days=1):
        return "gestern"
    return f"{WOCHENTAGE[tag.weekday()][:2]} {tag.day:02d}.{tag.month:02d}."


# ------------------------------------------------------------------ Aufgaben
def aufgaben_sammeln(todo_service: Any, heute: date, jetzt: datetime | None = None) -> dict[str, Any]:
    aktiv = list(todo_service.get_all_todos(status="aktiv"))
    erledigt = len(list(todo_service.get_all_todos(status="erledigt")))
    jetzt = jetzt or datetime.combine(heute, datetime.now().time())
    ueberfaellig, heute_faellig, erinnerungen = [], [], []
    for todo in aktiv:
        tag = _datum(getattr(todo, "datum", ""))
        aufgabe = Aufgabe(id=str(todo.id), titel=todo.titel or "Ohne Titel", datum=tag, uhrzeit=todo.uhrzeit or "",
                          prioritaet=todo.prioritaet or "", ueberfaellig=bool(tag and tag < heute))
        if tag and tag < heute:
            ueberfaellig.append(aufgabe)
        elif tag == heute:
            heute_faellig.append(aufgabe)
        erinnerung = (getattr(todo, "erinnerung", "") or "").strip()
        if erinnerung:
            try:
                zeitpunkt = datetime.strptime(erinnerung, "%Y-%m-%d %H:%M")
            except ValueError:
                continue
            if zeitpunkt.date() == heute:
                erinnerungen.append(f"{zeitpunkt:%H:%M} {aufgabe.titel}" + (" (schon angezeigt)" if zeitpunkt <= jetzt
                                                                            and todo.erinnerung_gezeigt else ""))
    ueberfaellig.sort(key=lambda a: (a.datum, a.uhrzeit or "99"))
    heute_faellig.sort(key=lambda a: (a.uhrzeit or "99", a.titel.casefold()))
    return {"ueberfaellig": ueberfaellig, "heute": heute_faellig, "offen": len(aktiv), "erledigt": erledigt,
            "erinnerungen": sorted(erinnerungen)}


# ------------------------------------------------------------------ Termine
def termine_sammeln(kalender_manager: Any, heute: date, tage: int = 7) -> tuple[list[Termin], list[Termin]]:
    """Termine heute und in den nächsten ``tage`` Tagen – Aufgaben stehen auf der Startseite gesondert."""
    roh = kalender_manager.termine_im_zeitraum(heute, heute + timedelta(days=tage))
    heute_liste, demnaechst = [], []
    for tag, eintraege in sorted(roh.items()):
        for eintrag in eintraege:
            if eintrag.get("quelle") == "todo":
                continue
            termin = Termin(titel=str(eintrag.get("titel", "")).strip() or "Ohne Titel", tag=tag,
                            uhrzeit=str(eintrag.get("uhrzeit", "") or ""), quelle=str(eintrag.get("quelle", "kalender")),
                            kategorie=str(eintrag.get("kategorie", "") or ""))
            (heute_liste if tag == heute else demnaechst).append(termin)
    def ordnung(termin: Termin) -> tuple:
        return termin.tag, termin.uhrzeit or "", termin.titel.casefold()      # ganztägige zuerst
    return sorted(heute_liste, key=ordnung), sorted(demnaechst, key=ordnung)


# ------------------------------------------------------------------ Lernpläne, Hobbys, Noten
def lernplaene_sammeln(karten: Iterable[Any], hoechstens: int = 3) -> list[LernplanStand]:
    """Aktive Pläne (mit offenen Schritten), angefangene zuerst. Bei gegliederten Plänen (E37 F3) ist der nächste
    Schritt der erste offene im ersten nicht fertigen Modul."""
    stand = []
    for karte in karten:
        schritte = list(getattr(karte, "schritte", []) or [])
        offen = [s for s in schritte if not s.get("erledigt")]
        if not offen:
            continue
        module = getattr(karte, "module", []) or []
        naechster, modul = offen[0], ""
        if module:
            for m in module:
                im_modul = [s for s in offen if s.get("modul") == m.get("id")]
                if im_modul:
                    naechster, modul = im_modul[0], f"{m.get('id')} · {m.get('titel', '')}"
                    break
        fortschritt = round(100 * (len(schritte) - len(offen)) / len(schritte)) if schritte else 0
        stand.append(LernplanStand(name=getattr(karte, "lernplanname", "Lernplan"), fortschritt=fortschritt,
                                   naechster_schritt=str(naechster.get("text", "")), modul=modul, offen=len(offen),
                                   plan=karte))
    stand.sort(key=lambda s: (s.fortschritt == 0, -s.fortschritt, s.name.casefold()))
    return stand[:hoechstens]


def hobbys_sammeln(karten: Iterable[Any], heute: date, hoechstens: int = 4) -> list[HobbyStand]:
    stand = []
    for karte in karten:
        tage = []
        minuten = 0
        for eintrag in getattr(karte, "training_log", []) or []:
            tag = _datum(eintrag.get("datum")) if isinstance(eintrag, dict) else None
            if tag is None:
                continue
            tage.append(tag)
            if heute - timedelta(days=30) <= tag <= heute:
                try:
                    minuten += int(eintrag.get("dauer_minuten", 0) or 0)
                except (TypeError, ValueError):
                    pass
        letzte = max((t for t in tage if t <= heute), default=None)
        stand.append(HobbyStand(name=getattr(karte, "hobbyname", "Hobby"), letztes_training=letzte,
                                trainings_30_tage=sum(1 for t in tage if heute - timedelta(days=30) <= t <= heute),
                                minuten_30_tage=minuten))
    stand.sort(key=lambda h: (h.letztes_training is None, -(h.letztes_training or date.min).toordinal()))
    return stand[:hoechstens]


def noten_sammeln(notenverlauf: Any) -> NotenStand | None:
    """Aktueller Gesamtschnitt (Mittel der Fachschnitte im neuesten Schuljahr) und die zuletzt eingetragene Note."""
    from Dashboards.BesteSchule import notenverlauf as nv
    leistungen = [l for l in notenverlauf.aktuell() if not l.ausgeblendet]
    if not leistungen:
        return None
    gesamt = nv.gesamtverlauf(nv.verlauf_je_fach(leistungen))
    schnitt = gesamt[-1][-1][1] if gesamt and gesamt[-1] else None
    mit_datum = [l for l in leistungen if l.datum]
    letzte = max(mit_datum, key=lambda l: (l.datum, l.erfasst_am)) if mit_datum else None
    schuljahr = nv.schuljahr_von(gesamt[-1][-1][0]) if gesamt and gesamt[-1] else ""
    return NotenStand(schnitt=schnitt, anzahl=len(leistungen), schuljahr=schuljahr,
                      letzte=f"{letzte.fach} {letzte.wert_text} am {letzte.datum:%d.%m.}" if letzte else "")


def erstellen(*, todo_service: Any, kalender_manager: Any, lernplan_karten: Iterable[Any], hobby_karten: Iterable[Any],
              notenverlauf: Any = None, heute: date | None = None, jetzt: datetime | None = None) -> Tagesuebersicht:
    """Alle lokalen Teile; ein fehlerhaftes Modul verhindert die übrigen nicht (es bleibt dann leer)."""
    heute = heute or date.today()
    uebersicht = Tagesuebersicht(heute=heute)
    try:
        aufgaben = aufgaben_sammeln(todo_service, heute, jetzt)
        uebersicht.aufgaben_ueberfaellig, uebersicht.aufgaben_heute = aufgaben["ueberfaellig"], aufgaben["heute"]
        uebersicht.aufgaben_offen, uebersicht.aufgaben_erledigt = aufgaben["offen"], aufgaben["erledigt"]
        uebersicht.erinnerungen = aufgaben["erinnerungen"]
    except (AttributeError, KeyError, TypeError, ValueError, OSError):
        pass
    try:
        uebersicht.termine_heute, uebersicht.termine_demnaechst = termine_sammeln(kalender_manager, heute)
    except (AttributeError, KeyError, TypeError, ValueError, OSError):
        pass
    uebersicht.lernplaene = lernplaene_sammeln(lernplan_karten)
    uebersicht.hobbys = hobbys_sammeln(hobby_karten, heute)
    if notenverlauf is not None:
        try:
            uebersicht.noten = noten_sammeln(notenverlauf)
        except (AttributeError, KeyError, TypeError, ValueError, OSError, IndexError):
            uebersicht.noten = None
    return uebersicht
