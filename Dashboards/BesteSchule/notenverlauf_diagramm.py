"""Diagramme für den Notenverlauf auf ``tkinter.Canvas`` (E30 Phase 1.1) – ohne neue Abhängigkeit.

Regeln (DLive-Diagrammregeln nach der geprüften Referenzpalette; das Prüfskript braucht Node.js, das hier fehlt –
die Palette wird deshalb unverändert in ihrer dokumentierten, geprüften Reihenfolge verwendet):
* Reihenfarben in fester Reihenfolge, höchstens 8 gleichzeitig; die Farbe hängt am Fach, nicht an seiner Position.
  Mehr Fächer (E41: beliebig viele, keine Obergrenze) erscheinen als kleine Einzeldiagramme mit gleicher Skala oder als
  waagerechte Balken („Fächervergleich“) – nie eine erfundene neunte Farbe. Wird es höher als die Fläche, scrollt sie.
* Linien 2 px mit runden Enden, Punkte ≥ 8 px mit 2-px-Ring in Flächenfarbe, Raster als Haarlinie, Achse dezent.
* Text nie in Reihenfarbe; Namen am Linienende nur bei ≤ 4 Reihen und nur, wenn sie sich nicht überlappen.
* Werte stehen im Tooltip (Überfahren mit der Maus) und in der Notenliste darunter – keine Zahl an jedem Punkt.
* Hell und dunkel mit eigenen Stufen; welche gilt, entscheidet die Helligkeit der Fläche, auf der das Diagramm liegt.
* Notenachse: 1 oben, 6 unten (bzw. 15 Punkte oben); Balken wachsen von der schlechtesten Note aus.
"""
from __future__ import annotations

import itertools
import math
import tkinter as tk
import tkinter.font as tkfont
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta

from . import noten_logik

PALETTE = {
    "hell": {"flaeche": "#ffffff", "text": "#191919", "text2": "#666666", "raster": "#e7e7e7", "achse": "#c2c2c2",
             "gesamt": "#191919", "tooltip": "#191919", "tooltip_text": "#ffffff",
             "reihen": ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647")},
    "dunkel": {"flaeche": "#191919", "text": "#efefef", "text2": "#9c9c9c", "raster": "#303030", "achse": "#474747",
               "gesamt": "#efefef", "tooltip": "#efefef", "tooltip_text": "#191919",
               "reihen": ("#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263")},
}
MAX_REIHEN = 8                      # Farben gleichzeitig in EINEM Liniendiagramm – keine Grenze für Fächer (E41)
FELD_MIN_BREITE, FELD_MIN_HOEHE = 230, 104
ZEILE_BALKEN = 24
MONATE = ("Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez")
SCHRIFT = ("Candara", 11)
SCHRIFT_TITEL = ("Candara", 13, "bold")
SCHRIFT_KLEIN = ("Candara", 9)


def modus_fuer(hintergrund: str, widget: tk.Misc | None = None) -> str:
    """„hell“ oder „dunkel“ nach der Helligkeit der umgebenden Fläche (Farbname oder #rrggbb)."""
    try:
        if hintergrund.startswith("#") and len(hintergrund) == 7:
            r, g, b = (int(hintergrund[i:i + 2], 16) / 255 for i in (1, 3, 5))
        else:
            r, g, b = (wert / 65535 for wert in (widget or tk._default_root).winfo_rgb(hintergrund))
    except (tk.TclError, AttributeError, ValueError):
        return "hell"
    return "dunkel" if 0.2126 * r + 0.7152 * g + 0.0722 * b < 0.4 else "hell"


def anzeige(wert: float, system: str) -> float:
    """Notenwert (1–6) → Wert auf der Achse des gewählten Systems (Note oder Punkte)."""
    return noten_logik.punkte_aus_note(wert) if system == "punkte" else wert


def wert_text(wert: float, system: str) -> str:
    if system == "punkte":
        return f"{noten_logik.punkte_text(noten_logik.punkte_aus_note(wert))} P."
    return noten_logik.note_text(wert)


def datum_kurz(tag: date) -> str:
    return tag.strftime("%d.%m.%Y")


@dataclass
class Reihe:
    name: str
    farbe: str
    abschnitte: list[list[tuple[date, float]]]          # (Tag, Notenwert 1–6) je Schuljahr


@dataclass
class Treffer:
    x: float
    y: float
    text: str
    linie_x: float | None = None                         # Fadenkreuz bei Liniendiagrammen
    breite: float = 0                                    # bei Balken: Trefferfläche
    hoehe: float = 0


@dataclass
class _Rahmen:
    links: float
    oben: float
    rechts: float
    unten: float
    werte: tuple[float, float] = (1.0, 6.0)             # (oben, unten) in Achsenwerten
    ticks: Sequence[float] = field(default_factory=tuple)

    def y(self, achsenwert: float) -> float:
        oben, unten = self.werte
        return self.oben + (achsenwert - oben) / (unten - oben) * (self.unten - self.oben)


def _groesse(canvas: tk.Canvas) -> tuple[int, int]:
    breite, hoehe = canvas.winfo_width(), canvas.winfo_height()
    if breite <= 1 or hoehe <= 1:
        breite, hoehe = int(canvas.cget("width")), int(canvas.cget("height"))
    return breite, hoehe


def inhaltshoehe_setzen(canvas: tk.Canvas, noetig: float) -> None:
    """E41: Zeichnungen, die höher als die Fläche sind (viele Fächer), werden gescrollt statt gestaucht oder
    abgeschnitten. ``canvas.inhalt_hoehe`` sagt der Ansicht, ob sie die Bildlaufleiste zeigen muss."""
    breite, hoehe = _groesse(canvas)
    canvas.inhalt_hoehe = max(float(noetig), float(hoehe))
    canvas.configure(scrollregion=(0, 0, breite, canvas.inhalt_hoehe))
    canvas.yview_moveto(0)


def _achse(system: str) -> tuple[tuple[float, float], tuple[float, ...]]:
    return ((15.0, 0.0), (15, 12, 9, 6, 3, 0)) if system == "punkte" else ((1.0, 6.0), (1, 2, 3, 4, 5, 6))


def _grundgeruest(canvas: tk.Canvas, farben: dict, titel: str, rahmen: _Rahmen, system: str) -> None:
    canvas.create_text(rahmen.links, 10, text=titel, anchor="nw", fill=farben["text"], font=SCHRIFT_TITEL)
    for tick in rahmen.ticks:
        y = rahmen.y(tick)
        canvas.create_line(rahmen.links, y, rahmen.rechts, y, fill=farben["raster"], width=1)
        canvas.create_text(rahmen.links - 8, y, text=f"{tick:g}", anchor="e", fill=farben["text2"], font=SCHRIFT)
    canvas.create_line(rahmen.links, rahmen.unten, rahmen.rechts, rahmen.unten, fill=farben["achse"], width=1)
    canvas.create_text(rahmen.links - 8, rahmen.oben - 14, text="Punkte" if system == "punkte" else "Note",
                       anchor="e", fill=farben["text2"], font=SCHRIFT)


def _leer(canvas: tk.Canvas, farben: dict, titel: str, text: str) -> list[Treffer]:
    breite, hoehe = _groesse(canvas)
    canvas.create_text(16, 10, text=titel, anchor="nw", fill=farben["text"], font=SCHRIFT_TITEL)
    canvas.create_text(breite / 2, hoehe / 2, text=text, fill=farben["text2"], font=SCHRIFT, justify="center",
                       width=max(200, breite - 60))
    return []


def linien_zeichnen(canvas: tk.Canvas, reihen: Sequence[Reihe], *, system: str, modus: str, titel: str,
                    leer_text: str) -> list[Treffer]:
    """Liniendiagramm über die Zeit (x = Datum, zeitgetreu). → Trefferpunkte für den Tooltip."""
    farben = PALETTE[modus]
    canvas.delete("all")
    canvas.configure(bg=farben["flaeche"], highlightthickness=0)
    inhaltshoehe_setzen(canvas, 0)
    punkte = [(t, w) for r in reihen for a in r.abschnitte for t, w in a]
    if not punkte:
        return _leer(canvas, farben, titel, leer_text)
    breite, hoehe = _groesse(canvas)
    schrift = tkfont.Font(family=SCHRIFT[0], size=SCHRIFT[1])
    direkt = 1 < len(reihen) <= 4
    rechts_platz = (max(schrift.measure(r.name) for r in reihen) + 18) if direkt else 18
    werte, ticks = _achse(system)
    rahmen = _Rahmen(links=52, oben=44, rechts=breite - min(rechts_platz, breite // 3), unten=hoehe - 30,
                     werte=werte, ticks=ticks)
    erster, letzter = min(t for t, _ in punkte), max(t for t, _ in punkte)
    if erster == letzter:
        erster, letzter = erster - timedelta(days=15), letzter + timedelta(days=15)
    rand = max(1, (letzter - erster).days) * 0.03
    start, spanne = erster.toordinal() - rand, (letzter - erster).days + 2 * rand

    def x_von(tag: date) -> float:
        return rahmen.links + (tag.toordinal() - start) / spanne * (rahmen.rechts - rahmen.links)

    _grundgeruest(canvas, farben, titel, rahmen, system)
    # Monatsmarken: so viele, wie nebeneinander passen
    monate, tag = [], date(erster.year, erster.month, 1)
    while tag <= letzter:
        if x_von(tag) >= rahmen.links:
            monate.append(tag)
        tag = date(tag.year + (tag.month == 12), tag.month % 12 + 1, 1)
    schritt = max(1, math.ceil(len(monate) * 52 / max(1, rahmen.rechts - rahmen.links)))
    for marke in monate[::schritt]:
        x = x_von(marke)
        canvas.create_line(x, rahmen.unten, x, rahmen.unten + 4, fill=farben["achse"])
        canvas.create_text(x, rahmen.unten + 6, text=f"{MONATE[marke.month - 1]} {marke.year % 100:02d}",
                           anchor="n", fill=farben["text2"], font=SCHRIFT)
    treffer: list[Treffer] = []
    enden: list[tuple[float, float, str]] = []
    for reihe in reihen:
        for abschnitt in reihe.abschnitte:
            koordinaten = [(x_von(t), rahmen.y(anzeige(w, system))) for t, w in abschnitt]
            if len(koordinaten) > 1:
                canvas.create_line(*[k for p in koordinaten for k in p], fill=reihe.farbe, width=2,
                                   capstyle=tk.ROUND, joinstyle=tk.ROUND, smooth=False)
            for (x, y), (t, w) in zip(koordinaten, abschnitt):
                canvas.create_oval(x - 5, y - 5, x + 5, y + 5, fill=reihe.farbe, outline=farben["flaeche"], width=2)
                treffer.append(Treffer(x, y, f"{reihe.name}\n{datum_kurz(t)}: Schnitt {wert_text(w, system)}", x))
        letzter_abschnitt = reihe.abschnitte[-1]
        enden.append((x_von(letzter_abschnitt[-1][0]), rahmen.y(anzeige(letzter_abschnitt[-1][1], system)), reihe.name))
    if direkt:
        ys = sorted(y for _, y, _ in enden)
        if all(b - a >= 16 for a, b in itertools.pairwise(ys)):         # überlappende Namen: Legende/Tooltip tragen
            for x, y, name in enden:
                canvas.create_text(x + 10, y, text=name, anchor="w", fill=farben["text2"], font=SCHRIFT)
    return treffer


def _kuerzen(text: str, schrift: tkfont.Font, breite: float) -> str:
    if schrift.measure(text) <= breite:
        return text
    while text and schrift.measure(text + "…") > breite:
        text = text[:-1]
    return text.rstrip() + "…"


def kleine_vielfache_zeichnen(canvas: tk.Canvas, reihen: Sequence[Reihe], *, system: str, modus: str, titel: str,
                              leer_text: str) -> list[Treffer]:
    """Alle Fächer als kleine Einzeldiagramme (E37 F6): ein Feld je Fach mit Namen und aktuellem Schnitt, gleiche
    Notenachse und gleicher Zeitraum für alle – so bleiben beliebig viele Fächer lesbar und vergleichbar. Die Farbe
    trägt hier keine Bedeutung (der Name steht am Feld), deshalb eine einzige Reihenfarbe statt erfundener weiterer.
    E41: Jedes Feld ist mindestens ``FELD_MIN_BREITE`` × ``FELD_MIN_HOEHE`` groß; reicht die Fläche nicht, wird sie
    nach unten länger und scrollt – Namen und Fächer verschwinden nie (getestet mit 15, 20 und 25 Fächern)."""
    farben = PALETTE[modus]
    canvas.delete("all")
    canvas.configure(bg=farben["flaeche"], highlightthickness=0)
    punkte = [(t, w) for r in reihen for a in r.abschnitte for t, w in a]
    if not punkte:
        inhaltshoehe_setzen(canvas, 0)
        return _leer(canvas, farben, titel, leer_text)
    breite, hoehe = _groesse(canvas)
    schrift = tkfont.Font(family=SCHRIFT[0], size=SCHRIFT[1])
    canvas.create_text(16, 10, text=titel, anchor="nw", fill=farben["text"], font=SCHRIFT_TITEL)
    oben_frei = 40
    spalten = max(1, min(len(reihen), int((breite - 16) // FELD_MIN_BREITE)))
    zeilen = math.ceil(len(reihen) / spalten)
    feld_b = (breite - 16) / spalten
    feld_h = max(float(FELD_MIN_HOEHE), (hoehe - oben_frei - 4) / zeilen)
    inhaltshoehe_setzen(canvas, oben_frei + zeilen * feld_h + 4)
    werte, _ticks = _achse(system)
    erster, letzter = min(t for t, _ in punkte), max(t for t, _ in punkte)
    if erster == letzter:
        erster, letzter = erster - timedelta(days=15), letzter + timedelta(days=15)
    spanne = max(1, (letzter - erster).days)
    linie = farben["reihen"][0]
    treffer: list[Treffer] = []
    for nummer, reihe in enumerate(reihen):
        x0, y0 = 8 + (nummer % spalten) * feld_b, oben_frei + (nummer // spalten) * feld_h
        rahmen = _Rahmen(links=x0 + 26, oben=y0 + 24, rechts=x0 + feld_b - 14, unten=y0 + feld_h - 10, werte=werte)
        aktuell = reihe.abschnitte[-1][-1][1]
        canvas.create_text(rahmen.links, y0 + 4, anchor="nw", fill=farben["text"], font=SCHRIFT,
                           text=_kuerzen(f"{reihe.name} · Ø {wert_text(aktuell, system)}", schrift, feld_b - 24))
        for wert in werte:                                      # beste und schlechteste Note als Orientierung
            canvas.create_line(rahmen.links, rahmen.y(wert), rahmen.rechts, rahmen.y(wert), fill=farben["raster"],
                               width=1)
            canvas.create_text(rahmen.links - 6, rahmen.y(wert), text=f"{wert:g}", anchor="e", fill=farben["text2"],
                               font=SCHRIFT_KLEIN)
        breite_feld = rahmen.rechts - rahmen.links
        for abschnitt in reihe.abschnitte:
            koordinaten = [(rahmen.links + (t - erster).days / spanne * breite_feld, rahmen.y(anzeige(w, system)))
                           for t, w in abschnitt]
            if len(koordinaten) > 1:
                canvas.create_line(*[k for p in koordinaten for k in p], fill=linie, width=2, capstyle=tk.ROUND,
                                   joinstyle=tk.ROUND)
            for (x, y), (t, w) in zip(koordinaten, abschnitt):
                canvas.create_oval(x - 4, y - 4, x + 4, y + 4, fill=linie, outline=farben["flaeche"], width=2)
                treffer.append(Treffer(x, y, f"{reihe.name}\n{datum_kurz(t)}: Schnitt {wert_text(w, system)}", x))
    return treffer


def _balken(canvas: tk.Canvas, x0: float, y0: float, x1: float, y1: float, farbe: str) -> None:
    """Balken mit 4-px-Rundung am Datenende (oben) und gerader Kante an der Grundlinie."""
    r = min(4.0, (x1 - x0) / 2, max(0.0, (y1 - y0) / 2))
    if r <= 0.5:
        canvas.create_rectangle(x0, y0, x1, y1, fill=farbe, outline="")
        return
    canvas.create_rectangle(x0, y0 + r, x1, y1, fill=farbe, outline="")
    canvas.create_rectangle(x0 + r, y0, x1 - r, y0 + r, fill=farbe, outline="")
    canvas.create_oval(x0, y0, x0 + 2 * r, y0 + 2 * r, fill=farbe, outline="")
    canvas.create_oval(x1 - 2 * r, y0, x1, y0 + 2 * r, fill=farbe, outline="")


def balken_zeichnen(canvas: tk.Canvas, gruppen: Sequence[str], reihen: Sequence[tuple[str, str, dict[str, float]]], *,
                    system: str, modus: str, titel: str, leer_text: str) -> list[Treffer]:
    """Gruppierte Balken (Gruppen = Fächer, Reihen = Schuljahre). → Trefferflächen für den Tooltip."""
    farben = PALETTE[modus]
    canvas.delete("all")
    canvas.configure(bg=farben["flaeche"], highlightthickness=0)
    inhaltshoehe_setzen(canvas, 0)
    if not gruppen or not reihen or not any(werte for _, _, werte in reihen):
        return _leer(canvas, farben, titel, leer_text)
    breite, hoehe = _groesse(canvas)
    schrift = tkfont.Font(family=SCHRIFT[0], size=SCHRIFT[1])
    werte_achse, ticks = _achse(system)
    rahmen = _Rahmen(links=52, oben=64, rechts=breite - 18, unten=hoehe - 30, werte=werte_achse, ticks=ticks)
    _grundgeruest(canvas, farben, titel, rahmen, system)
    # Legende (≥ 2 Reihen): Farbfeld + Name in Textfarbe, oben rechts
    if len(reihen) > 1:
        x = rahmen.rechts
        for name, farbe, _ in reversed(reihen):
            x -= schrift.measure(name)
            canvas.create_text(x, 38, text=name, anchor="w", fill=farben["text"], font=SCHRIFT)
            canvas.create_rectangle(x - 16, 33, x - 6, 43, fill=farbe, outline="")
            x -= 30
    feld = (rahmen.rechts - rahmen.links) / len(gruppen)
    balken_breite = max(4.0, min(24.0, (feld * 0.8 - 2 * (len(reihen) - 1)) / len(reihen)))
    gruppe_breite = balken_breite * len(reihen) + 2 * (len(reihen) - 1)
    treffer: list[Treffer] = []
    grundlinie_wert = werte_achse[1]
    for i, gruppe in enumerate(gruppen):
        mitte = rahmen.links + feld * (i + 0.5)
        x = mitte - gruppe_breite / 2
        for name, farbe, werte in reihen:
            if gruppe in werte:
                y = rahmen.y(anzeige(werte[gruppe], system))
                _balken(canvas, x, y, x + balken_breite, rahmen.y(grundlinie_wert), farbe)
                treffer.append(Treffer(x + balken_breite / 2, y, f"{gruppe} · {name}\nSchnitt "
                                       f"{wert_text(werte[gruppe], system)}", breite=balken_breite + 2,
                                       hoehe=rahmen.y(grundlinie_wert) - y))
            x += balken_breite + 2
        beschriftung = gruppe
        while beschriftung and schrift.measure(beschriftung) > feld - 6:
            beschriftung = beschriftung[:-2] + "…" if len(beschriftung) > 2 else ""
        canvas.create_text(mitte, rahmen.unten + 6, text=beschriftung, anchor="n", fill=farben["text2"], font=SCHRIFT)
    return treffer


def _laenge(wert: float, system: str) -> float:
    """Anteil 0–1 der Balkenlänge: von der schlechtesten Note aus (Note 6 bzw. 0 Punkte = 0)."""
    return max(0.0, min(1.0, noten_logik.punkte_aus_note(wert) / 15 if system == "punkte" else (6 - wert) / 5))


def waagerechte_balken_zeichnen(canvas: tk.Canvas, gruppen: Sequence[str],
                                reihen: Sequence[tuple[str, str, dict[str, float]]], *, system: str, modus: str,
                                titel: str, leer_text: str, anzahl: dict[str, int] | None = None) -> list[Treffer]:
    """E41 – Vergleich über beliebig viele Fächer: je Fach eine Zeile, je Reihe (z. B. Schuljahr) ein Balken, eine
    gemeinsame Skala, Wert am Balkenende. Die Fläche wird nach unten länger und scrollt; Fachnamen stehen ganz da
    (nur sehr lange Namen werden gekürzt, der volle Name steht im Tooltip). Eine Reihe = eine Farbe, Legende ab 2."""
    farben = PALETTE[modus]
    canvas.delete("all")
    canvas.configure(bg=farben["flaeche"], highlightthickness=0)
    if not gruppen or not reihen or not any(werte for _, _, werte in reihen):
        inhaltshoehe_setzen(canvas, 0)
        return _leer(canvas, farben, titel, leer_text)
    breite, _hoehe = _groesse(canvas)
    schrift = tkfont.Font(family=SCHRIFT[0], size=SCHRIFT[1])
    canvas.create_text(16, 10, text=titel, anchor="nw", fill=farben["text"], font=SCHRIFT_TITEL)
    oben = 64
    if len(reihen) > 1:                                    # Legende: Farbfeld + Name in Textfarbe
        x = 16
        for name, farbe, _ in reihen:
            canvas.create_rectangle(x, 38, x + 10, 48, fill=farbe, outline="")
            canvas.create_text(x + 16, 43, text=name, anchor="w", fill=farben["text"], font=SCHRIFT)
            x += 36 + schrift.measure(name)
    name_breite = min(max(schrift.measure(g) for g in gruppen) + 12, breite * 0.38)
    links, rechts = 16 + name_breite, breite - 96
    balken_h, abstand = (14.0, 3.0) if len(reihen) == 1 else (9.0, 2.0)
    zeile_h = max(float(ZEILE_BALKEN), len(reihen) * (balken_h + abstand) + 8)
    unten = oben + len(gruppen) * zeile_h
    _werte, ticks = _achse(system)
    for tick in ticks:                                     # senkrechte Hilfslinien mit Beschriftung oben
        x = links + (tick / 15 if system == "punkte" else (6 - tick) / 5) * (rechts - links)
        canvas.create_line(x, oben - 6, x, unten, fill=farben["raster"], width=1)
        canvas.create_text(x, oben - 10, text=f"{tick:g}", anchor="s", fill=farben["text2"], font=SCHRIFT_KLEIN)
    treffer: list[Treffer] = []
    for zeile, gruppe in enumerate(gruppen):
        y0 = oben + zeile * zeile_h + (zeile_h - len(reihen) * (balken_h + abstand) + abstand) / 2
        canvas.create_text(links - 10, oben + zeile * zeile_h + zeile_h / 2, anchor="e", fill=farben["text"],
                           font=SCHRIFT, text=_kuerzen(gruppe, schrift, name_breite - 12))
        for nummer, (name, farbe, werte) in enumerate(reihen):
            if gruppe not in werte:
                continue
            y = y0 + nummer * (balken_h + abstand)
            ende = links + max(2.0, _laenge(werte[gruppe], system) * (rechts - links))
            canvas.create_rectangle(links, y, ende, y + balken_h, fill=farbe, outline="")
            canvas.create_text(ende + 6, y + balken_h / 2, anchor="w", fill=farben["text2"], font=SCHRIFT_KLEIN,
                               text=wert_text(werte[gruppe], system))
            zusatz = f" · {anzahl[gruppe]} Noten" if anzahl and gruppe in anzahl else ""
            treffer.append(Treffer((links + ende) / 2, y, f"{gruppe}" + (f" · {name}" if len(reihen) > 1 else "")
                                   + f"\nSchnitt {wert_text(werte[gruppe], system)}{zusatz}",
                                   breite=ende - links + 2, hoehe=balken_h))
    canvas.create_line(links, oben - 6, links, unten, fill=farben["achse"], width=1)
    inhaltshoehe_setzen(canvas, unten + 16)
    return treffer


class Tooltip:
    """Zeigt beim Überfahren den nächsten Datenpunkt (Linie: mit Fadenkreuz) bzw. den Balken unter der Maus."""

    def __init__(self, canvas: tk.Canvas):
        self.canvas = canvas
        self.treffer: list[Treffer] = []
        self.modus = "hell"
        canvas.bind("<Motion>", self._bewegt, add="+")
        canvas.bind("<Leave>", lambda _e: self.canvas.delete("tooltip"), add="+")

    def setzen(self, treffer: list[Treffer], modus: str) -> None:
        self.treffer, self.modus = treffer, modus
        self.canvas.delete("tooltip")

    def _bewegt(self, ereignis: tk.Event) -> None:
        self.canvas.delete("tooltip")
        bester, abstand = None, 16.0
        mx, my = self.canvas.canvasx(ereignis.x), self.canvas.canvasy(ereignis.y)      # E41: auch gescrollt richtig
        for t in self.treffer:
            if t.breite:                     # Balken: ganze Fläche ist Ziel
                if abs(mx - t.x) <= t.breite / 2 and t.y - 6 <= my <= t.y + t.hoehe:
                    bester, abstand = t, 0.0
                continue
            d = math.hypot(mx - t.x, my - t.y)
            if d < abstand:
                bester, abstand = t, d
        if bester is None:
            return
        farben = PALETTE[self.modus]
        breite, hoehe = _groesse(self.canvas)
        if bester.linie_x is not None:
            self.canvas.create_line(bester.linie_x, 40, bester.linie_x, hoehe - 30, fill=farben["achse"], width=1,
                                    tags="tooltip")
        text = self.canvas.create_text(0, 0, text=bester.text, anchor="nw", fill=farben["tooltip_text"],
                                       font=SCHRIFT, tags="tooltip")
        x0, y0, x1, y1 = self.canvas.bbox(text)
        w, h = x1 - x0 + 16, y1 - y0 + 10
        sicht_oben = self.canvas.canvasy(0)
        x = bester.x + 12 if bester.x + 12 + w < breite else bester.x - 12 - w
        y = min(max(sicht_oben + 4, bester.y - h - 8), sicht_oben + hoehe - h - 4)
        rechteck = self.canvas.create_rectangle(x, y, x + w, y + h, fill=farben["tooltip"], outline="", tags="tooltip")
        self.canvas.coords(text, x + 8, y + 5)
        self.canvas.tag_raise(text, rechteck)
