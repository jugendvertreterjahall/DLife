"""Erzeugt das Windows-Symbol ``Assets/DLife.ico`` aus dem vorhandenen Logo (E41, kein neues Design).

Das Logo (``Assets/Logo.png``) zeigt oben das „D“-Zeichen und darunter den Schriftzug. Für Programmsymbole (16 bis
256 Pixel) ist Schrift unlesbar – das Symbol besteht deshalb nur aus dem „D“-Zeichen des Logos auf derselben dunklen,
abgerundeten Fläche. Aufruf: ``.venv\\Scripts\\python.exe packaging\\symbol_erzeugen.py``
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

PROJEKT = Path(__file__).resolve().parents[1]
LOGO = PROJEKT / "Assets" / "Logo.png"
ZIEL = PROJEKT / "Assets" / "DLife.ico"
VORSCHAU = PROJEKT / "Assets" / "DLife_Symbol.png"
EMBLEM_BEREICH = (262, 186, 762, 640)          # das „D“-Zeichen im Logo (ohne Schriftzug darunter)
GROESSEN = (16, 24, 32, 48, 64, 128, 256)


def symbol_bild(kante: int = 1024) -> Image.Image:
    logo = Image.open(LOGO).convert("RGBA")
    emblem = logo.crop(EMBLEM_BEREICH)
    grund = logo.getpixel((EMBLEM_BEREICH[0] + 4, EMBLEM_BEREICH[1] + 4))[:3]     # die dunkle Logofläche
    bild = Image.new("RGBA", (kante, kante), (0, 0, 0, 0))
    maske = Image.new("L", (kante, kante), 0)
    ImageDraw.Draw(maske).rounded_rectangle((0, 0, kante - 1, kante - 1), radius=int(kante * 0.18), fill=255)
    flaeche = Image.new("RGBA", (kante, kante), (*grund, 255))
    bild.paste(flaeche, (0, 0), maske)
    ziel_breite = int(kante * 0.74)
    faktor = ziel_breite / emblem.width
    emblem = emblem.resize((ziel_breite, int(emblem.height * faktor)), Image.LANCZOS)
    bild.alpha_composite(emblem, ((kante - emblem.width) // 2, (kante - emblem.height) // 2))
    return bild


def erzeugen() -> Path:
    bild = symbol_bild()
    bild.save(ZIEL, format="ICO", sizes=[(g, g) for g in GROESSEN])
    bild.resize((256, 256), Image.LANCZOS).save(VORSCHAU)
    return ZIEL


if __name__ == "__main__":
    print(erzeugen())
