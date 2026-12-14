"""Seite „Hilfe & Support“ (E41): Kontakt, Über DLife, Rechtliches, Erste Schritte & Demo, Diagnose, häufige Fragen."""
from __future__ import annotations

import os
import subprocess
import sys
import webbrowser
from collections.abc import Callable
from pathlib import Path

import customtkinter as ctk

from src.application.services import zustimmung as zs
from src.application.services.produkt import produkt
from src.core import paths
from ui import theme
from ui.rechtliches import RechtlichesKarte

FRAGEN = (
    ("Jarvis antwortet sehr langsam.",
     ("Wähle unter „Einstellungen → Einrichtung → KI einrichten“ ein kleineres Modell, das zu deinem Rechner passt "
      "(★ = Empfehlung).")),
    ("Wie verbinde ich beste.schule?",
     ("„Einstellungen → Einrichtung → Schule einrichten“: auf beste.schule einen Token erzeugen und einfügen. Ohne "
      "Verbindung kannst du Noten selbst eintragen.")),
    ("Wie sichere ich meine Daten?",
     "„Einstellungen → Backup erstellen“. Bewahre Backups zusätzlich an einem zweiten Ort auf (z. B. USB-Stick)."),
    ("Auf einem anderen PC fehlen meine Zugangsdaten.",
     ("Zugangsdaten (Schule, Mail, KI-Schlüssel) sind aus Sicherheitsgründen an den Rechner gebunden – bitte dort neu "
      "eingeben.")),
    ("Ich habe mein Passwort vergessen.",
     ("DLife speichert Passwörter nur verschlüsselt; sie lassen sich nicht wiederherstellen. Für den Passwort-Tresor "
      "gilt dasselbe.")),
    ("DLife startet nicht.",
     ("„DLife (mit Fehlerausgabe)“ im Startmenü (bzw. die .bat-Datei der tragbaren Fassung) zeigt die Fehlermeldung – "
      "schicke sie an den Support.")),
)


def ordner_oeffnen(pfad: Path) -> None:
    pfad.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        os.startfile(str(pfad))
    else:
        subprocess.Popen(["xdg-open", str(pfad)])


class HilfeSeite(ctk.CTkFrame):
    def __init__(self, master, *, farbe_hintergrund: str, farbe_karte: str, datenordner: Path, sicherungen: Path,
                 konto: str, einfuehrung_abspielen: Callable[[], None] | None, demo_starten: Callable[[], None] | None,
                 demo_zuruecksetzen: Callable[[], None] | None, mail_bereit: Callable[[], bool],
                 mail_senden: Callable[[str, str, str], str] | None):
        super().__init__(master, fg_color=farbe_hintergrund, corner_radius=0)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)
        rolle = ctk.CTkScrollableFrame(self, fg_color=farbe_hintergrund, corner_radius=0)
        rolle.grid(row=0, column=0, sticky="nsew")
        rolle.grid_columnconfigure(0, weight=1)
        self._rolle, self._farbe = rolle, farbe_karte
        theme.seitentitel(rolle, "Hilfe & Support").grid(row=0, column=0, sticky="w", padx=theme.RAND_SEITE, pady=(15, 6))

        p = produkt()
        kontakt = self._karte(1, "Kontakt", p.support_hinweis)
        if p.support_eingerichtet:
            theme.text(kontakt.inhalt, f"DLife-Support: {p.support_adresse}").grid(row=0, column=0, sticky="w")
            theme.knopf(kontakt.inhalt, "E-Mail an den Support …",
                        lambda: webbrowser.open(p.mailto(f"{p.name} {p.version}")), breite=200).grid(
                row=1, column=0, sticky="w", pady=(8, 0))
        elif p.kontakt_eingerichtet:
            theme.text(kontakt.inhalt, (f"Support über GitHub: {p.support_url}\nFür eine neue Frage brauchst du ein "
                                        "kostenloses GitHub-Konto. Beiträge dort sind öffentlich – bitte keine Passwörter "
                                        "oder privaten Daten posten."), justify="left", wraplength=900).grid(
                row=0, column=0, sticky="w")
            theme.knopf(kontakt.inhalt, "Support-Seite öffnen",
                        lambda: webbrowser.open(p.support_url), breite=200).grid(row=1, column=0, sticky="w", pady=(8, 0))
        else:
            theme.text(kontakt.inhalt, "Die Support-Adresse ist in dieser Fassung noch nicht hinterlegt.").grid(
                row=0, column=0, sticky="w")

        ueber = self._karte(2, f"Über {p.name}", "")
        art = {"installiert": "installiert", "tragbar": "tragbar (z. B. USB-Stick)", "entwicklung": "Entwicklung"}
        rechte = f"\n© 2026 {p.rechteinhaber} – alle Rechte vorbehalten" if p.rechteinhaber else ""
        theme.text(ueber.inhalt, (f"{p.name} {p.version} · Fassung: {art.get(paths.installationsart(), '?')}{rechte}\n"
                                  f"Programm: {paths.app_root()}\nDeine Daten: {datenordner}\nSicherungen: {sicherungen}"),
                   justify="left", wraplength=900).grid(row=0, column=0, sticky="w")
        knoepfe = ctk.CTkFrame(ueber.inhalt, fg_color="transparent")
        knoepfe.grid(row=1, column=0, sticky="w", pady=(8, 0))
        theme.knopf(knoepfe, "Datenordner öffnen", lambda: ordner_oeffnen(Path(datenordner)), breite=170).grid(
            row=0, column=0, padx=(0, 8))
        lizenzen = paths.app_root().parent / "LIZENZEN"
        ziel = lizenzen if lizenzen.is_dir() else paths.app_root() / "docs"
        theme.knopf(knoepfe, "Lizenzen ansehen", lambda: ordner_oeffnen(ziel), breite=150).grid(row=0, column=1)

        self.rechtliches = RechtlichesKarte(rolle, protokoll=zs.ZustimmungsProtokoll(datenordner), farbe=farbe_karte,
                                            mail_bereit=mail_bereit, mail_senden=mail_senden)
        self.rechtliches.grid(row=3, column=0, sticky="ew", padx=theme.RAND_SEITE, pady=theme.ABSTAND_KARTEN)

        start = self._karte(4, "Einführungsvideo und Demo",
                            "Das Einführungsvideo stellt DLife vor und zeigt, wie du startest. Der Demo-Modus zeigt "
                            "DLife mit erfundenen Beispieldaten – getrennt von deinen Daten.")
        leiste = ctk.CTkFrame(start.inhalt, fg_color="transparent")
        leiste.grid(row=0, column=0, sticky="w")
        if einfuehrung_abspielen is not None:
            theme.knopf(leiste, "Einführungsvideo ansehen", einfuehrung_abspielen, breite=210).grid(
                row=0, column=0, padx=(0, 8))
        if demo_starten is not None:
            theme.knopf(leiste, "Demo ansehen", demo_starten, breite=140).grid(row=0, column=1, padx=(0, 8))
        if demo_zuruecksetzen is not None:
            theme.knopf(leiste, "Demo zurücksetzen", demo_zuruecksetzen, breite=160).grid(row=0, column=2)

        diagnose = self._karte(5, "Diagnose", "Wenn etwas nicht funktioniert: Das Protokoll enthält Fehlermeldungen "
                                              "(Zugangsdaten werden vorher entfernt). „DLife (mit Fehlerausgabe)“ zeigt "
                                              "Startfehler direkt an.")
        theme.knopf(diagnose.inhalt, "Protokollordner öffnen", lambda: ordner_oeffnen(paths.log_dir()), breite=200).grid(
            row=0, column=0, sticky="w")

        fragen = self._karte(6, "Häufige Fragen", "")
        for zeile, (frage, antwort) in enumerate(FRAGEN):
            theme.text(fragen.inhalt, frage, fett=True).grid(row=2 * zeile, column=0, sticky="w", pady=(6, 0))
            theme.hinweis(fragen.inhalt, antwort, wraplength=900).grid(row=2 * zeile + 1, column=0, sticky="w")

    def _karte(self, zeile: int, titel: str, untertitel: str) -> theme.Karte:
        karte = theme.Karte(self._rolle, titel, untertitel, farbe=self._farbe)
        karte.grid(row=zeile, column=0, sticky="ew", padx=theme.RAND_SEITE, pady=theme.ABSTAND_KARTEN)
        return karte

    def aktualisieren(self) -> None:
        self.rechtliches.aktualisieren()
