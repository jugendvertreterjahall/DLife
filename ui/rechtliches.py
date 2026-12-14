"""Nutzungsbedingungen und Datenschutz in der Oberfläche (E41): Bestätigung vor der Nutzung und Ansicht in der Hilfe.

* ``ZustimmungsFenster``: zeigt beide Texte (eigene Reiter) und verlangt zwei aktive Häkchen. „Ablehnen“ beendet DLife –
  ohne Bestätigung keine reguläre Nutzung. Hinweis „Entwurf – rechtlich zu prüfen“ und für Minderjährige sichtbar.
* ``RechtlichesKarte``: Texte erneut ansehen, Bestätigungen mit Zeitstempel und Version, Nachweis exportieren, auf
  ausdrücklichen Wunsch an den Support senden (nur mit eingerichtetem Mailkonto und hinterlegter Support-Adresse).
"""
from __future__ import annotations

from collections.abc import Callable
from tkinter import filedialog, messagebox

import customtkinter as ctk

from src.application.services import zustimmung as zs
from src.application.services.produkt import produkt
from ui import theme
from ui.hintergrund import Hintergrund

MINDERJAEHRIGE = ("Bist du jünger als 16 Jahre? Dann lies die Texte bitte gemeinsam mit einem Elternteil und nutze "
                  "DLife nur mit dessen Zustimmung.")


def _ohne_markierung(text: str) -> str:
    return text.replace("**", "").replace("`", "")


def lesbar_aufbereiten(text: str) -> list[tuple[str, str]]:
    """Einfaches Markdown der Rechtstexte → (Zeile, Stil): Überschriften, Hinweise, Aufzählungen, Tabellenzeilen."""
    zeilen: list[tuple[str, str]] = []
    kopf: list[str] = []
    for roh in text.splitlines():
        zeile = roh.rstrip()
        if zeile.startswith("# "):
            zeilen.append((_ohne_markierung(zeile[2:]), "titel"))
        elif zeile.startswith("## "):
            zeilen.append((_ohne_markierung(zeile[3:]), "abschnitt"))
        elif zeile.startswith("|"):
            zellen = [_ohne_markierung(z.strip()) for z in zeile.strip("|").split("|")]
            if all(set(z) <= {"-", ":", " "} for z in zellen):
                continue                                   # Trennzeile der Tabelle
            if not kopf:
                kopf = zellen
                continue
            zeilen.append(("• " + " – ".join(f"{k}: {z}" if i else z for i, (k, z) in enumerate(zip(kopf, zellen))),
                           "text"))
        elif zeile.startswith(("* ", "- ")):
            zeilen.append(("• " + _ohne_markierung(zeile[2:]), "text"))
        elif zeile.startswith("**") and zeile.count("**") >= 2:
            zeilen.append((_ohne_markierung(zeile), "hinweis"))
        elif not zeile:
            kopf = []
            zeilen.append(("", "text"))
        elif zeilen and zeilen[-1][0] and zeilen[-1][1] in ("text", "hinweis") and not zeilen[-1][0].startswith("•"):
            letzte, stil = zeilen[-1]                     # hart umbrochenen Absatz zu einer Zeile zusammenfügen
            zeilen[-1] = (f"{letzte} {_ohne_markierung(zeile)}", stil)
        elif zeilen and zeilen[-1][0].startswith("•") and roh.startswith("  "):
            letzte, stil = zeilen[-1]                     # Fortsetzung eines Aufzählungspunkts
            zeilen[-1] = (f"{letzte} {_ohne_markierung(zeile.strip())}", stil)
        else:
            zeilen.append((_ohne_markierung(zeile), "text"))
    return zeilen


def _textfeld(master, text: str) -> ctk.CTkTextbox:
    feld = ctk.CTkTextbox(master, wrap="word", font=theme.schrift(theme.GROESSE_TEXT))
    inner = feld._textbox                                  # Tk-Textfeld: Stile für Überschriften und Hinweise
    inner.tag_configure("titel", font=(theme.SCHRIFT, 20, "bold"), spacing1=4, spacing3=8)
    inner.tag_configure("abschnitt", font=(theme.SCHRIFT, 15, "bold"), spacing1=12, spacing3=4)
    inner.tag_configure("hinweis", font=(theme.SCHRIFT, theme.GROESSE_TEXT, "bold"), spacing3=6)
    inner.tag_configure("text", spacing3=2)
    for zeile, stil in lesbar_aufbereiten(text):
        inner.insert("end", zeile + "\n", stil)
    feld.configure(state="disabled")
    return feld


class ZustimmungsFenster(ctk.CTkToplevel):
    def __init__(self, master, *, protokoll: zs.ZustimmungsProtokoll, dokumente: list[zs.Dokument], konto: str,
                 bei_bestaetigt: Callable[[], None], bei_abgelehnt: Callable[[], None]):
        super().__init__(master)
        self._protokoll, self._dokumente, self._konto = protokoll, dokumente, konto
        self._bei_bestaetigt, self._bei_abgelehnt = bei_bestaetigt, bei_abgelehnt
        self.ergebnis = ""
        self.title(f"{produkt().name} – Nutzungsbedingungen und Datenschutz")
        self.geometry("860x720")
        self.minsize(640, 520)
        self.protocol("WM_DELETE_WINDOW", self.ablehnen)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)
        aktualisiert = any(protokoll.letzte().get(d.id) for d in dokumente)
        ueberschrift = ("Die Texte wurden aktualisiert – bitte erneut bestätigen" if aktualisiert else
                        f"Willkommen bei {produkt().name} – bevor es losgeht")
        ctk.CTkLabel(self, text=ueberschrift, font=theme.schrift(22, True), anchor="w",
                     text_color=theme.rolle("text_hintergrund", "black")).grid(row=0, column=0, sticky="w", padx=20,
                                                                              pady=(16, 4))
        hinweis = ctk.CTkLabel(self, text=("Bitte lies die Nutzungsbedingungen und die Datenschutzhinweise. "
                                           "Beide Texte sind Entwürfe und werden vor einem kommerziellen Einsatz "
                                           "rechtlich geprüft. " + MINDERJAEHRIGE),
                               font=theme.schrift(theme.GROESSE_HINWEIS), justify="left", anchor="w", wraplength=800,
                               text_color=theme.rolle("text_hintergrund", "black"))
        hinweis.grid(row=1, column=0, sticky="w", padx=20, pady=(0, 8))
        self.reiter = ctk.CTkTabview(self)
        self.reiter.grid(row=2, column=0, sticky="nsew", padx=20)
        for dokument in dokumente:
            seite = self.reiter.add(f"{dokument.titel} ({dokument.version})")
            seite.grid_columnconfigure(0, weight=1)
            seite.grid_rowconfigure(0, weight=1)
            _textfeld(seite, dokument.text).grid(row=0, column=0, sticky="nsew")
        unten = ctk.CTkFrame(self, fg_color="transparent")
        unten.grid(row=3, column=0, sticky="ew", padx=20, pady=(10, 16))
        self.haken: dict[str, ctk.BooleanVar] = {}
        texte = {"nutzungsbedingungen": "Ich habe die Nutzungsbedingungen gelesen und akzeptiere sie – auch, dass DLife "
                                        "geistiges Eigentum des Anbieters ist.",
                 "datenschutz": "Ich habe die Datenschutzhinweise zur Kenntnis genommen."}
        for dokument in dokumente:
            variable = ctk.BooleanVar(value=False)
            self.haken[dokument.id] = variable
            ctk.CTkCheckBox(unten, text=texte.get(dokument.id, f"{dokument.titel} bestätigt."), variable=variable,
                            command=self._pruefen).pack(anchor="w", pady=2)
        leiste = ctk.CTkFrame(unten, fg_color="transparent")
        leiste.pack(fill="x", pady=(10, 0))
        theme.knopf(leiste, "Ablehnen und beenden", self.ablehnen, breite=200).pack(side="left")
        self.knopf = theme.knopf(leiste, "Bestätigen und weiter", self.bestaetigen, breite=220)
        self.knopf.pack(side="right")
        self._pruefen()
        self.after(150, lambda: (self.lift(), self.focus_force(), self.grab_set()))

    def _pruefen(self) -> None:
        self.knopf.configure(state="normal" if all(v.get() for v in self.haken.values()) else "disabled")

    def bestaetigen(self) -> None:
        if not all(v.get() for v in self.haken.values()):
            return
        self._protokoll.bestaetigen(self._dokumente, self._konto)
        self.ergebnis = "bestaetigt"
        self.grab_release()
        self.destroy()
        self._bei_bestaetigt()

    def ablehnen(self) -> None:
        if self.ergebnis:
            return
        if not messagebox.askyesno("Ohne Bestätigung beenden?", "Ohne Bestätigung kann DLife nicht genutzt werden. "
                                   "DLife jetzt beenden? (Es wurde nichts gespeichert.)", parent=self):
            return
        self.ergebnis = "abgelehnt"
        self.grab_release()
        self.destroy()
        self._bei_abgelehnt()


class TextFenster(ctk.CTkToplevel):
    def __init__(self, master, dokument: zs.Dokument):
        super().__init__(master)
        self.title(f"{dokument.titel} ({dokument.version}, Stand {dokument.stand})")
        self.geometry("820x680")
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)
        _textfeld(self, dokument.text).grid(row=0, column=0, sticky="nsew", padx=12, pady=12)


class RechtlichesKarte(theme.Karte):
    """Für „Hilfe & Support“: Texte, Bestätigungen, Export, Versand an den Support (nur auf Wunsch)."""

    def __init__(self, master, *, protokoll: zs.ZustimmungsProtokoll, farbe: str,
                 mail_bereit: Callable[[], bool] = lambda: False,
                 mail_senden: Callable[[str, str, str], str] | None = None):
        super().__init__(master, "Nutzungsbedingungen und Datenschutz",
                         "Beide Texte sind Entwürfe (rechtlich zu prüfen). Die Bestätigung ist eine einfache "
                         "elektronische Erklärung, keine qualifizierte elektronische Signatur.", farbe=farbe)
        self._protokoll, self._mail_bereit, self._mail_senden = protokoll, mail_bereit, mail_senden
        self._arbeiter = Hintergrund(self)
        self.status = theme.StatusZeile(self.inhalt)
        self.aktualisieren()

    def aktualisieren(self) -> None:
        rahmen = self.inhalt
        for kind in rahmen.winfo_children():
            if kind is not self.status:
                kind.destroy()
        letzte = self._protokoll.letzte()
        zeile = 0
        for dokument in zs.dokumente():
            eintrag = letzte.get(dokument.id)
            stand = (f"{eintrag['art']} am {eintrag['zeit'][:16].replace('T', ' ')} (Version {eintrag['version']})"
                     if eintrag else "noch nicht bestätigt")
            theme.text(rahmen, f"{dokument.titel} {dokument.version} – {stand}").grid(row=zeile, column=0, sticky="w")
            theme.knopf(rahmen, "Anzeigen", lambda d=dokument: TextFenster(self.winfo_toplevel(), d), breite=100).grid(
                row=zeile, column=1, sticky="e", pady=2)
            zeile += 1
        leiste = ctk.CTkFrame(rahmen, fg_color="transparent")
        leiste.grid(row=zeile, column=0, columnspan=2, sticky="w", pady=(8, 0))
        theme.knopf(leiste, "Bestätigung exportieren …", self.exportieren, breite=210).grid(row=0, column=0, padx=(0, 8))
        theme.knopf(leiste, "An den Support senden …", self.senden, breite=200).grid(row=0, column=1)
        self.status.grid(row=zeile + 1, column=0, columnspan=2, sticky="w", pady=(6, 0))
        theme.nachfaerben(rahmen)

    def exportieren(self, ziel: str | None = None) -> None:
        ziel = ziel or filedialog.asksaveasfilename(title="Bestätigung speichern", defaultextension=".txt",
                                                    initialfile="DLife_Bestaetigung.txt",
                                                    filetypes=[("Textdatei", "*.txt")])
        if not ziel:
            return
        pfad = self._protokoll.exportieren(ziel)
        self.status.zeige(f"Gespeichert: {pfad}", "ok")

    def senden(self, *, frage: Callable[[str, str], bool] | None = None) -> None:
        if not produkt().support_eingerichtet:
            self.status.zeige("Ein Versand per E-Mail ist in dieser Fassung nicht eingerichtet – bitte „Bestätigung "
                              "exportieren“ nutzen.", "warnung")
            return
        if self._mail_senden is None or not self._mail_bereit():
            self.status.zeige("Zum Senden muss ein Mailkonto eingerichtet sein (Einrichtung → Mail). Alternative: "
                              "„Bestätigung exportieren“.", "warnung")
            return
        betreff, text = self._protokoll.support_mail()
        frage = frage or (lambda titel, inhalt: messagebox.askyesno(titel, inhalt, parent=self))
        if not frage("An den Support senden?", f"An: {produkt().support_adresse}\nBetreff: {betreff}\n\n{text}\n\n"
                                               "Genau diese Nachricht senden?"):
            self.status.zeige("Nicht gesendet.", "neutral")
            return
        self.status.zeige("Sende …", "laedt")
        self._arbeiter.starten(lambda: self._mail_senden(produkt().support_adresse, betreff, text),
                               lambda hinweis: self.status.zeige(f"Gesendet. {hinweis or ''}".strip(), "ok"),
                               lambda exc: self.status.zeige(f"Nicht gesendet: {exc}", "fehler"),
                               name="zustimmung-senden")
