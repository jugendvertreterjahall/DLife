"""
Einfache, abhängigkeitsfreie Diagramme auf Basis von tkinter.Canvas.

DLive nutzt an keiner bestehenden Stelle matplotlib (siehe Analyse der
Hauptdatei) - um keine neue, eventuell nicht installierte Abhängigkeit
vorauszusetzen, werden Linien-/Balkendiagramme hier direkt mit Bordmitteln
gezeichnet. Bewusst reduziert auf das, was die Fortschrittsansicht
tatsächlich braucht (Achsen, Punkte/Balken, Beschriftung) - kein
allgemeines Chart-Framework.
"""

from __future__ import annotations

import tkinter as tk
from typing import Sequence


def linienchart_zeichnen(canvas: tk.Canvas, punkte: Sequence[tuple[str, float]], *,
                          linienfarbe: str = "#ffd54a", achsenfarbe: str = "#cfcfcf",
                          punktfarbe: str = "#ffffff", einheit: str = "") -> None:
    canvas.delete("all")
    breite = int(canvas.cget("width"))
    hoehe = int(canvas.cget("height"))
    rand_links, rand_unten, rand_oben = 46, 26, 14

    if not punkte:
        canvas.create_text(breite // 2, hoehe // 2, text="Noch keine Daten in diesem Zeitraum",
                            fill=achsenfarbe, font=("Candara", 12))
        return

    werte = [w for _, w in punkte]
    max_wert = max(werte) or 1
    min_wert = min(0.0, min(werte))
    plot_breite = breite - rand_links - 14
    plot_hoehe = hoehe - rand_unten - rand_oben

    def x_von(index: int) -> float:
        if len(punkte) == 1:
            return rand_links + plot_breite / 2
        return rand_links + plot_breite * index / (len(punkte) - 1)

    def y_von(wert: float) -> float:
        anteil = (wert - min_wert) / (max_wert - min_wert) if max_wert > min_wert else 0
        return rand_oben + plot_hoehe * (1 - anteil)

    canvas.create_line(rand_links, rand_oben, rand_links, hoehe - rand_unten, fill=achsenfarbe)
    canvas.create_line(rand_links, hoehe - rand_unten, breite - 10, hoehe - rand_unten, fill=achsenfarbe)
    canvas.create_text(rand_links - 8, rand_oben, text=f"{max_wert:.0f}{einheit}", fill=achsenfarbe,
                        font=("Candara", 10), anchor="e")
    canvas.create_text(rand_links - 8, hoehe - rand_unten, text=f"{min_wert:.0f}{einheit}",
                        fill=achsenfarbe, font=("Candara", 10), anchor="e")

    koordinaten = [(x_von(i), y_von(w)) for i, (_, w) in enumerate(punkte)]
    if len(koordinaten) > 1:
        flach = [k for punkt in koordinaten for k in punkt]
        canvas.create_line(*flach, fill=linienfarbe, width=2, smooth=True)
    for (x, y), (label, _wert) in zip(koordinaten, punkte):
        canvas.create_oval(x - 3, y - 3, x + 3, y + 3, fill=punktfarbe, outline="")

    schritt = max(1, len(punkte) // 6)
    for i, (label, _wert) in enumerate(punkte):
        if i % schritt == 0 or i == len(punkte) - 1:
            canvas.create_text(x_von(i), hoehe - rand_unten + 12, text=label[5:] if len(label) > 5 else label,
                                fill=achsenfarbe, font=("Candara", 9))


def balkenchart_zeichnen(canvas: tk.Canvas, werte: Sequence[tuple[str, float]], *,
                          balkenfarbe: str = "#ffd54a", textfarbe: str = "#ffffff") -> None:
    """Horizontales Balkendiagramm - gut geeignet für Muskelgruppen-Vergleiche
    (kurze, unterschiedlich lange Label, wenige Kategorien)."""
    canvas.delete("all")
    breite = int(canvas.cget("width"))
    hoehe = int(canvas.cget("height"))

    if not werte:
        canvas.create_text(breite // 2, hoehe // 2, text="Noch keine Trainingsdaten vorhanden",
                            fill=textfarbe, font=("Candara", 12))
        return

    max_wert = max(w for _, w in werte) or 1
    label_breite = 110
    balken_bereich = breite - label_breite - 60
    zeilen_hoehe = hoehe / len(werte)

    for i, (label, wert) in enumerate(werte):
        y = i * zeilen_hoehe + zeilen_hoehe / 2
        canvas.create_text(label_breite - 10, y, text=label, fill=textfarbe,
                            font=("Candara", 11), anchor="e")
        laenge = balken_bereich * (wert / max_wert) if max_wert else 0
        canvas.create_rectangle(label_breite, y - zeilen_hoehe * 0.28,
                                 label_breite + max(laenge, 2), y + zeilen_hoehe * 0.28,
                                 fill=balkenfarbe, outline="")
        canvas.create_text(label_breite + laenge + 8, y, text=f"{wert:.0f}", fill=textfarbe,
                            font=("Candara", 10), anchor="w")
