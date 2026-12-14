"""Notizen v2 in der bestehenden Oberfläche: Papierkorb, Archiv, Tags, Kategorie, Anheften, Favorit.

EINE Notizenverwaltung: die SQLite-Tabelle ``notes`` über den ``NoteService``. Vorher
* löschte „Löschen“ eine Notiz endgültig aus der Datenbank,
* zeigte das Papierkorb-Fenster den alten Datei-Papierkorb (``Notizen_Papierkorb/*.text``) – zwei
  Papierkörbe, die nichts miteinander zu tun hatten,
* gingen „Anpinnen“ und „Favoritisieren“ beim Speichern verloren (es wurden nur Titel, Inhalt, Ordner geschrieben),
* waren Tags, Kategorie und Archiv nur in der Datenbank vorhanden, nicht in der Oberfläche.

Jetzt: Löschen = in den Papierkorb (wiederherstellbar); endgültig nur im Papierkorb, bewusst und mit
Rückfrage. Alte Papierkorb-Dateien werden beim Öffnen einmalig übernommen – die Dateien bleiben unangetastet.
Archivierte Notizen erscheinen nur in der Archiv-Ansicht. Die Logik ist hier (testbar) gebündelt; das
Hauptskript verdrahtet nur.
"""
from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from tkinter import messagebox
from typing import Any, Callable

import customtkinter as ctk

from src.application.services.note_service import (
    KATEGORIEN,
    STANDARD_ORDNER,
    NoteDTO,
    ordner_normalisieren,
    tags_normalisieren,
)

log = logging.getLogger(__name__)
Bestaetiger = Callable[[str, str], bool]
ROT, ROT_DUNKEL = "#b71c1c", "#7f0000"
KEINE_KATEGORIE = "Keine Kategorie"
SPEICHERN, VERWERFEN, ABBRECHEN = "speichern", "verwerfen", "abbrechen"
__all__ = [
    "ABBRECHEN", "CHAT_ORDNER", "CHAT_TAG", "KATEGORIEN", "KEINE_KATEGORIE", "NotizenPapierkorb", "SPEICHERN",
    "UngespeichertDialog", "VERWERFEN", "archiv_umschalten", "chat_schon_als_notiz", "chat_verlauf_text",
    "frage_ungespeichert", "kategorie_aus_auswahl", "kategorie_auswahlwerte", "kategorie_fuer_auswahl", "leere_meta",
    "meta_aus_notiz", "notiz_aus_chat", "notiz_speichern", "notizen_fuer_liste", "passt_zur_suche",
    "ungespeicherte_aenderungen",
]


# ------------------------------------------------------------------ Zustand des Editors („notiz_meta“)
def leere_meta() -> dict[str, Any]:
    return {"titel": "", "ordner": STANDARD_ORDNER, "inhalt": "", "angepinnt": False, "favorit": False,
            "tags": "", "kategorie": "", "archiviert": False}


def meta_aus_notiz(notiz: NoteDTO) -> dict[str, Any]:
    return {"id": notiz.id, "titel": notiz.titel, "inhalt": notiz.inhalt, "ordner": notiz.ordner or STANDARD_ORDNER,
            "angepinnt": bool(notiz.angepinnt), "favorit": bool(notiz.favorit), "tags": notiz.tags or "",
            "kategorie": notiz.kategorie or "", "archiviert": bool(notiz.archiviert)}


def notiz_speichern(dienst, meta: dict[str, Any], titel: str, inhalt: str, *, tags: str = "", kategorie: str = "") -> str:
    """Neue Notiz anlegen oder bestehende aktualisieren – mit ALLEN Feldern der Notizstruktur v2."""
    felder = {
        "titel": (titel or "").strip() or "Ohne Titel", "inhalt": inhalt, "ordner": ordner_normalisieren(meta.get("ordner")),
        "angepinnt": bool(meta.get("angepinnt")), "favorit": bool(meta.get("favorit")),
        "tags": tags_normalisieren(tags), "kategorie": (kategorie or "").strip(), "archiviert": bool(meta.get("archiviert")),
    }
    if meta.get("id"):
        dienst.update_note(meta["id"], **felder)
        note_id = meta["id"]
    else:
        note_id = dienst.add_note(NoteDTO(**felder))
    meta.update(felder)
    meta["id"] = note_id
    return note_id


def ungespeicherte_aenderungen(meta: dict[str, Any], titel: str, inhalt: str, tags: str, kategorie: str) -> bool:
    """Weicht der Editor vom zuletzt gespeicherten Stand ab? Bei einer noch nie gespeicherten Notiz zählt jede Eingabe.
    (F12, Nutzerentscheidung 17.11.: vorher verwarfen „+ neue Notiz“, das Öffnen einer anderen Notiz und
    „Löschen“ ungespeicherte Eingaben ohne Rückfrage.)"""
    titel, inhalt = (titel or "").strip(), (inhalt or "").strip()
    tags, kategorie = tags_normalisieren(tags), (kategorie or "").strip()
    if not meta.get("id"):
        return bool(titel or inhalt or tags or kategorie)
    gespeicherter_titel = (meta.get("titel") or "").strip()
    titel_geaendert = titel != gespeicherter_titel and not (not titel and gespeicherter_titel == "Ohne Titel")
    return (titel_geaendert or inhalt != (meta.get("inhalt") or "").strip()
            or tags != (meta.get("tags") or "") or kategorie != (meta.get("kategorie") or "").strip())


class UngespeichertDialog(ctk.CTkToplevel):
    """Rückfrage mit genau drei Möglichkeiten: Speichern, Verwerfen, Abbrechen. Schließen des Fensters = Abbrechen."""

    def __init__(self, master, notiztitel: str):
        super().__init__(master)
        self.title("Ungespeicherte Änderungen")
        self.resizable(False, False)
        self.ergebnis = ABBRECHEN
        ctk.CTkLabel(self, text=f"Die Notiz „{notiztitel or 'Ohne Titel'}“ hat ungespeicherte Änderungen.\n"
                                "Was soll damit geschehen?", justify="left", anchor="w").grid(
            row=0, column=0, columnspan=3, sticky="w", padx=16, pady=(16, 10))
        self.speichern_knopf = ctk.CTkButton(self, text="Speichern", width=110, command=lambda: self._waehlen(SPEICHERN))
        self.speichern_knopf.grid(row=1, column=0, padx=(16, 4), pady=(0, 16))
        self.verwerfen_knopf = ctk.CTkButton(self, text="Verwerfen", width=110, fg_color=ROT, hover_color=ROT_DUNKEL,
                                             command=lambda: self._waehlen(VERWERFEN))
        self.verwerfen_knopf.grid(row=1, column=1, padx=4, pady=(0, 16))
        self.abbrechen_knopf = ctk.CTkButton(self, text="Abbrechen", width=110, fg_color="grey",
                                             command=lambda: self._waehlen(ABBRECHEN))
        self.abbrechen_knopf.grid(row=1, column=2, padx=(4, 16), pady=(0, 16))
        self.protocol("WM_DELETE_WINDOW", lambda: self._waehlen(ABBRECHEN))

    def _waehlen(self, ergebnis: str) -> None:
        self.ergebnis = ergebnis
        self.destroy()


def frage_ungespeichert(master, notiztitel: str) -> str:
    """Zeigt den Dialog modal und liefert SPEICHERN, VERWERFEN oder ABBRECHEN."""
    dialog = UngespeichertDialog(master, notiztitel)
    try:
        dialog.transient(master)
        dialog.grab_set()
    except Exception:                    # z. B. Fenster noch nicht sichtbar – die Rückfrage bleibt trotzdem modal genug
        log.debug("grab_set für die Rückfrage nicht möglich", exc_info=True)
    master.wait_window(dialog)
    return dialog.ergebnis


CHAT_ORDNER = "Jarvis"
CHAT_TAG = "jarvis"


def chat_verlauf_text(chat_meta: dict[str, Any]) -> str:
    """Verlauf eines Jarvis-Chats als lesbarer Text („Du: …“ / „Jarvis: …“), leere Einträge ausgelassen."""
    zeilen = []
    for eintrag in chat_meta.get("direkter_chat") or []:
        text = str((eintrag or {}).get("text") or "").strip()
        if text:
            zeilen.append(f"{'Du' if (eintrag or {}).get('rolle') == 'user' else 'Jarvis'}: {text}")
    return "\n\n".join(zeilen)


def notiz_aus_chat(chat_meta: dict[str, Any], datum: datetime | None = None) -> dict[str, str] | None:
    """F16 „Zu Notizen hinzufügen“ (R3 §6 „Neue Notizen aus Gesprächen erstellen“): Titel, Inhalt, Tag, Ordner einer
    klassischen Notiz aus dem aktuellen Chat. ``None`` bei leerem Chat. Jarvis-Antworten werden als ungeprüft
    gekennzeichnet (fachliche Qualität der Modelle, AI_HANDOFF §9.3.6)."""
    verlauf = chat_verlauf_text(chat_meta)
    if not verlauf:
        return None
    titel = str(chat_meta.get("titel") or "").strip()
    if not titel or titel == "Ohne Titel":
        erste_frage = next((" ".join(str(e.get("text") or "").split()) for e in chat_meta.get("direkter_chat") or []
                            if (e or {}).get("rolle") == "user" and str(e.get("text") or "").strip()), "")
        titel = (erste_frage[:60].rstrip() + ("…" if len(erste_frage) > 60 else "")) if erste_frage else "Jarvis-Chat"
    stempel = (datum or datetime.now()).strftime("%d.%m.%Y %H:%M")
    kopf = f"Aus Jarvis-Chat „{titel}“ übernommen am {stempel}. Antworten von Jarvis sind ungeprüft – Fakten bitte gegenprüfen."
    return {"titel": titel, "inhalt": f"{kopf}\n\n{verlauf}", "tags": CHAT_TAG, "ordner": CHAT_ORDNER, "verlauf": verlauf}


def chat_schon_als_notiz(dienst, vorschlag: dict[str, str]) -> bool:
    """Gibt es (außerhalb des Papierkorbs) schon eine Notiz mit diesem Titel und genau diesem Verlauf? (kein Doppel)"""
    return any(n.titel == vorschlag["titel"] and (n.inhalt or "").endswith(vorschlag["verlauf"])
               for n in dienst.get_all_notes(folder=vorschlag["ordner"]))


def archiv_umschalten(dienst, meta: dict[str, Any]) -> bool:
    """Archiviert bzw. holt eine gespeicherte Notiz zurück. Rückgabe: neuer Zustand."""
    neu = not bool(meta.get("archiviert"))
    dienst.update_note(meta["id"], archiviert=neu)
    meta["archiviert"] = neu
    return neu


# ------------------------------------------------------------------ Listen, Suche, Kategorie-Auswahl
def notizen_fuer_liste(dienst, *, nur_archiv: bool = False) -> list[tuple[str, dict[str, Any]]]:
    """(ID, Daten)-Paare für die Listenansichten. Normale Listen: ohne Archiv und Papierkorb;
    ``nur_archiv``: ausschließlich archivierte Notizen (ohne Papierkorb)."""
    notizen = dienst.get_all_notes() if nur_archiv else dienst.get_all_notes(archiv=False)
    return [(notiz.id, meta_aus_notiz(notiz)) for notiz in notizen if bool(notiz.archiviert) == nur_archiv]


def passt_zur_suche(daten: dict[str, Any], suchtext: str) -> bool:
    """Suche in Titel, Inhalt und Tags (ohne Groß-/Kleinschreibung; „#tag“ findet den Tag „tag“)."""
    begriff = (suchtext or "").strip().casefold()
    if not begriff:
        return False
    tag_begriff = begriff.lstrip("#")
    return (begriff in str(daten.get("titel", "")).casefold() or begriff in str(daten.get("inhalt", "")).casefold()
            or bool(tag_begriff) and tag_begriff in str(daten.get("tags", "")).casefold())


def kategorie_auswahlwerte() -> list[str]:
    return [KEINE_KATEGORIE, *KATEGORIEN]


def kategorie_aus_auswahl(wert: str) -> str:
    return "" if (wert or "").strip() in {"", KEINE_KATEGORIE} else wert.strip()


def kategorie_fuer_auswahl(kategorie: str) -> str:
    """Auch eine Kategorie außerhalb der Liste (z. B. aus älteren Daten) bleibt erhalten und sichtbar."""
    return (kategorie or "").strip() or KEINE_KATEGORIE


def _datum(iso: str) -> str:
    try:
        return datetime.fromisoformat(iso).astimezone().strftime("%d.%m.%Y %H:%M")
    except (TypeError, ValueError):
        return "unbekannt"


# ------------------------------------------------------------------ Papierkorb-Fenster
class NotizenPapierkorb(ctk.CTkToplevel):
    """Papierkorb der klassischen Notizen (Datenbank). Wiederherstellen, endgültig löschen, leeren."""

    def __init__(self, master, dienst, *, alter_papierkorb: Path | None = None, bestaetigen: Bestaetiger | None = None,
                 nach_aenderung: Callable[[], None] | None = None, zeilenfarbe: str | None = None,
                 textfarbe: str | None = None):
        super().__init__(master)
        self.title("Papierkorb – Notizen")
        self.geometry("520x540")
        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self._dienst = dienst
        self._bestaetigen = bestaetigen or (lambda titel, text: messagebox.askyesno(titel, text, parent=self))
        self._nach_aenderung = nach_aenderung or (lambda: None)
        self._zeilenfarbe = zeilenfarbe
        self._textfarbe = textfarbe
        self.uebernommen = 0
        if alter_papierkorb is not None and Path(alter_papierkorb).is_dir():
            try:
                self.uebernommen = dienst.import_legacy_papierkorb(Path(alter_papierkorb))
            except Exception:                   # Übernahme ist ein Zusatz – das Fenster bleibt nutzbar
                log.exception("Alter Notizen-Papierkorb konnte nicht übernommen werden")
        self.hinweis = ctk.CTkLabel(self, text="", anchor="w", justify="left", wraplength=480)
        self.hinweis.grid(row=0, column=0, sticky="ew", padx=12, pady=(10, 0))
        self.liste = ctk.CTkScrollableFrame(self)
        self.liste.grid(row=1, column=0, sticky="nsew", padx=10, pady=10)
        self.liste.grid_columnconfigure(0, weight=1)
        self.leeren_knopf = ctk.CTkButton(self, text="Papierkorb leeren …", fg_color=ROT, hover_color=ROT_DUNKEL, command=self.leeren)
        self.leeren_knopf.grid(row=2, column=0, sticky="e", padx=12, pady=(0, 12))
        self.aktualisieren()

    def eintraege(self) -> list[NoteDTO]:
        return sorted(self._dienst.get_all_notes(papierkorb=True), key=lambda n: n.geloescht_am or "", reverse=True)

    def aktualisieren(self) -> None:
        for kind in self.liste.winfo_children():
            kind.destroy()
        eintraege = self.eintraege()
        text = "Gelöschte Notizen bleiben hier, bis du sie wiederherstellst oder endgültig löschst."
        if self.uebernommen:
            text += f" {self.uebernommen} Notiz(en) aus dem alten Datei-Papierkorb übernommen; die Dateien bleiben erhalten."
        self.hinweis.configure(text=text)
        self.leeren_knopf.configure(state="normal" if eintraege else "disabled")
        if not eintraege:
            ctk.CTkLabel(self.liste, text="Der Papierkorb ist leer.").grid(row=0, column=0, padx=10, pady=10)
            return
        farbe = {"text_color": self._textfarbe} if self._textfarbe else {}
        for zeile, notiz in enumerate(eintraege):
            rahmen = ctk.CTkFrame(self.liste, fg_color=self._zeilenfarbe, corner_radius=8)
            rahmen.grid(row=zeile, column=0, sticky="ew", padx=4, pady=4)
            rahmen.grid_columnconfigure(0, weight=1)
            ctk.CTkLabel(rahmen, text=notiz.titel or "Ohne Titel", anchor="w", **farbe).grid(
                row=0, column=0, sticky="w", padx=10, pady=(6, 0))
            ctk.CTkLabel(rahmen, text=f"{notiz.ordner} · gelöscht {_datum(notiz.geloescht_am)}", anchor="w",
                         font=ctk.CTkFont(size=11), **farbe).grid(row=1, column=0, sticky="w", padx=10, pady=(0, 6))
            ctk.CTkButton(rahmen, text="Wiederherstellen", width=120,
                          command=lambda i=notiz.id: self.wiederherstellen(i)).grid(row=0, column=1, rowspan=2, padx=4)
            ctk.CTkButton(rahmen, text="Endgültig löschen", width=130, fg_color=ROT, hover_color=ROT_DUNKEL,
                          command=lambda i=notiz.id, t=notiz.titel: self.endgueltig_loeschen(i, t)
                          ).grid(row=0, column=2, rowspan=2, padx=(4, 8))

    def wiederherstellen(self, note_id: str) -> None:
        self._dienst.wiederherstellen(note_id)
        self._nach_aenderung()
        self.aktualisieren()

    def endgueltig_loeschen(self, note_id: str, titel: str = "") -> bool:
        notiz = self._dienst.get_note(note_id)
        if notiz is None or not notiz.im_papierkorb:      # nur was im Papierkorb liegt, kann endgültig gelöscht werden
            return False
        if not self._bestaetigen("Endgültig löschen",
                                 f"„{titel or notiz.titel or 'Ohne Titel'}“ endgültig löschen?\n\nDas kann nicht rückgängig gemacht werden."):
            return False
        self._dienst.delete_note(note_id)
        self._nach_aenderung()
        self.aktualisieren()
        return True

    def leeren(self) -> int:
        anzahl = len(self.eintraege())
        if not anzahl or not self._bestaetigen(
                "Papierkorb leeren", f"{anzahl} Notiz(en) endgültig löschen?\n\nDas kann nicht rückgängig gemacht werden."):
            return 0
        geloescht = self._dienst.papierkorb_leeren()
        self._nach_aenderung()
        self.aktualisieren()
        return geloescht
