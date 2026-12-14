"""Treiber für tests/test_notizen_ablaeufe.py – läuft in einem EIGENEN Prozess mit Wegwerf-Datenordner.

Baut die komplette Oberfläche aus dem Hauptskript auf (ohne ``mainloop``) und löst die Notizen-Abläufe über die
ECHTEN Knöpfe aus: ``CTkButton.invoke()`` ruft denselben Befehl auf wie ein Mausklick. Rückfragen beantwortet
ein fester Plan (``antworten``); eine unerwartete Rückfrage wird mit „Nein“ beantwortet (sicher). Jede Meldung
wird protokolliert. Ausgabe: genau eine JSON-Zeile „NOTIZEN_ABLAEUFE {…}“. Kein Teil davon läuft in der echten App.
"""
from __future__ import annotations

import json
import os
import sys
import traceback
from pathlib import Path

import customtkinter as ctk
import tkinter.messagebox as mb

PROJEKT = Path(__file__).resolve().parents[1]
HAUPTSKRIPT = PROJEKT / "DLive bis zum Ende.py"
sys.path.insert(0, str(PROJEKT))
os.chdir(PROJEKT)

antworten: list[bool] = []
dialoge: list[dict] = []


def _frage(titel, text="", **_):
    antwort = antworten.pop(0) if antworten else False
    dialoge.append({"art": "frage", "titel": titel, "antwort": antwort})
    return antwort


def _meldung(art):
    def melden(titel, text="", **_):
        dialoge.append({"art": art, "titel": titel, "text": str(text)[:160]})
    return melden


mb.askyesno = _frage
mb.showinfo, mb.showwarning, mb.showerror = _meldung("info"), _meldung("warnung"), _meldung("fehler")
ctk.CTk.mainloop = lambda self, *a, **k: None          # Oberfläche aufbauen, aber nicht blockieren

g: dict = {"__name__": "__main__", "__file__": str(HAUPTSKRIPT)}
pruefungen: dict[str, bool] = {}
beobachtungen: dict[str, object] = {}


def pump() -> None:
    for _ in range(3):
        g["window"].update()


def knopf(eltern, text):
    """Den Knopf mit genau dieser Beschriftung irgendwo unterhalb von ``eltern`` finden."""
    if eltern is None:
        return None
    for kind in eltern.winfo_children():
        if isinstance(kind, ctk.CTkButton) and kind.cget("text") == text:
            return kind
        treffer = knopf(kind, text)
        if treffer is not None:
            return treffer
    return None


def fenster(klasse=None, titel=None):
    passende = [k for k in g["window"].winfo_children()
                if isinstance(k, ctk.CTkToplevel) and (klasse is None or isinstance(k, klasse))
                and (titel is None or k.title() == titel)]
    return passende[-1] if passende else None


def pruefe(name: str, bedingung) -> None:
    pruefungen[name] = bool(bedingung)


def ablauf() -> None:
    exec(compile(HAUPTSKRIPT.read_text(encoding="utf-8"), str(HAUPTSKRIPT), "exec"), g)
    dienst, v2 = g["note_service"], g["notizen_v2"]

    def ids(nur_archiv=False):
        return [note_id for note_id, _ in g["_alle_notizen_finden"](nur_archiv)]

    g["_seiten_befehle"]["Notizen"]()
    pump()

    # Alter Datei-Papierkorb (wie bei Bestandsnutzern) – darf nie verändert oder gelöscht werden.
    alt = Path(g["Data_Pfad"]) / "Notizen_Papierkorb"
    alt.mkdir(parents=True, exist_ok=True)
    alt_datei = alt / "Alte Notiz.text"
    alt_datei.write_text(json.dumps({"titel": "Alte Notiz", "inhalt": "von früher", "ordner": "Allgemein"}), encoding="utf-8")
    alt_vorher = alt_datei.read_bytes()

    def anlegen(titel, tags="", kategorie=None):
        g["notizen_hinzufügen"].invoke()
        pump()
        g["notizen_schreib_ueberschrift"].insert(0, titel)
        g["notizen_schreib_notizen"].insert("1.0", f"Inhalt {titel}")
        if tags:
            g["notizen_tags_eingabe"].insert(0, tags)
        if kategorie:
            g["notizen_kategorie_auswahl"].set(kategorie)
        g["notizen_speichern_button"].invoke()
        pump()
        return g["current_notiz_file"]

    a = anlegen("Notiz A", "#Schule, Geschichte", "Lernen")
    b = anlegen("Notiz B")
    c = anlegen("Notiz C")
    pruefe("drei_notizen_gespeichert", len({a, b, c}) == 3 and set(ids()) == {a, b, c})

    # 1. Archivieren (B öffnen wie aus einer Liste) → nur noch in der Archiv-Ansicht, nichts geht verloren
    g["notiz_laden"](b)
    pump()
    g["notiz_arbeiten_archiv_button"].invoke()
    pump()
    pruefe("archivieren_setzt_flag", bool(dienst.get_note(b).archiviert))
    pruefe("archiviertes_nicht_in_normalen_listen", b not in ids() and ids(True) == [b])
    pruefe("archivknopf_zeigt_zustand", g["notiz_arbeiten_archiv_button"].cget("text") == "Aus dem Archiv holen")
    knopf(g["notizen_sidebar_frame"], "Archiv anzeigen").invoke()
    pump()
    eintrag = knopf(fenster(titel="Archiv"), "Notiz B")
    pruefe("archivansicht_listet_b", eintrag is not None)
    g["notizen_hinzufügen"].invoke()                       # erst eine andere Notiz im Editor …
    pump()
    eintrag.invoke()                                       # … dann B aus der Archiv-Ansicht öffnen
    pump()
    pruefe("aus_archivansicht_geoeffnet", g["current_notiz_file"] == b)
    g["notiz_arbeiten_archiv_button"].invoke()             # zurückholen
    pump()
    pruefe("aus_archiv_zurueckgeholt", b in ids() and not bool(dienst.get_note(b).archiviert))

    # 2. Löschen – Rückfrage verneint → nichts passiert
    g["notiz_laden"](a)
    pump()
    antworten[:] = [False]
    g["notizen_löschen_button"].invoke()
    pump()
    pruefe("loeschen_verneint_aendert_nichts", not dienst.get_note(a).im_papierkorb and g["current_notiz_file"] == a)
    # 3. Löschen – bestätigt → Papierkorb, NICHT endgültig
    antworten[:] = [True]
    g["notizen_löschen_button"].invoke()
    pump()
    notiz_a = dienst.get_note(a)
    pruefe("loeschen_verschiebt_nur_in_papierkorb", notiz_a is not None and notiz_a.im_papierkorb)
    pruefe("geloeschte_notiz_in_keiner_liste", a not in ids() and a not in ids(True))
    pruefe("editor_nach_loeschen_leer", g["current_notiz_file"] is None and g["notizen_schreib_ueberschrift"].get() == "")
    g["notiz_laden"](c)
    pump()
    antworten[:] = [True]
    g["notizen_löschen_button"].invoke()
    pump()

    # 4. Papierkorb öffnen (Seitenleiste) – alter Datei-Papierkorb wird übernommen, Datei bleibt
    knopf(g["notizen_sidebar_frame"], "Papierkorb").invoke()
    pump()
    korb = fenster(klasse=v2.NotizenPapierkorb)
    pruefe("papierkorb_oeffnet", korb is not None)
    pruefe("papierkorb_zeigt_geloeschte_und_alte", sorted(n.titel for n in korb.eintraege()) == ["Alte Notiz", "Notiz A", "Notiz C"])
    pruefe("alte_datei_unveraendert", alt_datei.read_bytes() == alt_vorher)

    def zeile(titel):
        for rahmen in korb.liste.winfo_children():
            texte = [w.cget("text") for w in rahmen.winfo_children() if isinstance(w, ctk.CTkLabel)]
            if texte and texte[0] == titel:
                return rahmen
        return None

    # 5. Wiederherstellen (A) – mit allen Feldern
    knopf(zeile("Notiz A"), "Wiederherstellen").invoke()
    pump()
    notiz_a = dienst.get_note(a)
    pruefe("wiederhergestellt_mit_allen_feldern",
           notiz_a is not None and not notiz_a.im_papierkorb and notiz_a.tags == "schule, geschichte"
           and notiz_a.kategorie == "Lernen" and notiz_a.inhalt == "Inhalt Notiz A" and a in ids())
    # 6. Endgültig löschen (C): erst verneint, dann bestätigt – nur C ist danach weg
    antworten[:] = [False]
    knopf(zeile("Notiz C"), "Endgültig löschen").invoke()
    pump()
    pruefe("endgueltig_verneint_behaelt", dienst.get_note(c) is not None)
    antworten[:] = [True]
    knopf(zeile("Notiz C"), "Endgültig löschen").invoke()
    pump()
    pruefe("endgueltig_bestaetigt_loescht_nur_c",
           dienst.get_note(c) is None and dienst.get_note(a) is not None and dienst.get_note(b) is not None)
    # 7. Leeren: erst verneint, dann bestätigt – nur der Papierkorb wird geleert
    antworten[:] = [False]
    korb.leeren_knopf.invoke()
    pump()
    pruefe("leeren_verneint_behaelt", [n.titel for n in korb.eintraege()] == ["Alte Notiz"])
    antworten[:] = [True]
    korb.leeren_knopf.invoke()
    pump()
    pruefe("leeren_bestaetigt_nur_papierkorb", korb.eintraege() == [] and set(ids()) == {a, b})
    pruefe("alte_datei_bleibt_nach_leeren", alt_datei.exists() and alt_datei.read_bytes() == alt_vorher)
    fragen = [d for d in dialoge if d["art"] == "frage"]
    pruefe("jede_destruktive_aktion_fragte_vorher", [d["titel"] for d in fragen] == [
        "In den Papierkorb", "In den Papierkorb", "In den Papierkorb",
        "Endgültig löschen", "Endgültig löschen", "Papierkorb leeren", "Papierkorb leeren"])

    # 8. F12 (Nutzerentscheidung 17.11.): ungespeicherte Änderungen nie stillschweigend verwerfen.
    #    Vorher verwarf „+ neue Notiz“ sie ohne Rückfrage. Die Rückfrage wird hier nach Plan beantwortet.
    rueckfragen: list[str] = []
    plan: list[str] = []

    def _rueckfrage(master, titel):
        antwort = plan.pop(0) if plan else v2.ABBRECHEN          # unerwartet → Abbrechen (sicher)
        rueckfragen.append(antwort)
        return antwort

    v2.frage_ungespeichert = _rueckfrage
    editor = g["notizen_schreib_notizen"]

    def tippen(text):
        editor.insert("end", text)

    g["notiz_laden"](b)
    pump()
    tippen(" – Ergänzung 1")
    plan[:] = [v2.ABBRECHEN]
    g["notizen_hinzufügen"].invoke()                        # „+ neue Notiz“ → Abbrechen
    pump()
    pruefe("f12_abbrechen_behaelt_editor", g["current_notiz_file"] == b and "Ergänzung 1" in editor.get("1.0", "end")
           and "Ergänzung 1" not in dienst.get_note(b).inhalt)
    plan[:] = [v2.VERWERFEN]
    g["notizen_hinzufügen"].invoke()                        # → Verwerfen
    pump()
    pruefe("f12_verwerfen_leert_ohne_zu_speichern", g["current_notiz_file"] is None
           and "Ergänzung 1" not in dienst.get_note(b).inhalt)
    g["notiz_laden"](b)
    pump()
    tippen(" – Ergänzung 2")
    plan[:] = [v2.SPEICHERN]
    g["notizen_hinzufügen"].invoke()                        # → Speichern, dann neue Notiz
    pump()
    pruefe("f12_speichern_sichert_vor_dem_wechsel", "Ergänzung 2" in dienst.get_note(b).inhalt
           and g["current_notiz_file"] is None)
    g["notiz_laden"](b)
    pump()
    tippen(" – Ergänzung 3")
    plan[:] = [v2.ABBRECHEN]
    pruefe("f12_oeffnen_anderer_notiz_fragt", g["notiz_laden"](a) is False and g["current_notiz_file"] == b
           and "Ergänzung 3" in editor.get("1.0", "end"))
    plan[:] = [v2.SPEICHERN]
    antworten[:] = [True]
    g["notizen_löschen_button"].invoke()                    # Löschen einer geänderten Notiz → erst speichern
    pump()
    notiz_b = dienst.get_note(b)
    pruefe("f12_loeschen_legt_neueste_fassung_in_papierkorb", notiz_b.im_papierkorb and "Ergänzung 3" in notiz_b.inhalt)
    pruefe("f12_genau_die_erwarteten_rueckfragen", rueckfragen == [v2.ABBRECHEN, v2.VERWERFEN, v2.SPEICHERN,
                                                                     v2.ABBRECHEN, v2.SPEICHERN])
    pruefe("f12_ohne_aenderung_keine_rueckfrage", (lambda vorher: (g["notizen_hinzufügen"].invoke(), pump(),
                                                                    len(rueckfragen) == vorher)[2])(len(rueckfragen)))


try:
    ablauf()
    fehler = None
except Exception:
    fehler = traceback.format_exc()
print("NOTIZEN_ABLAEUFE " + json.dumps({"pruefungen": pruefungen, "beobachtungen": beobachtungen, "dialoge": dialoge,
                                        "fehler": fehler}, ensure_ascii=False), flush=True)
try:
    g["window"].destroy()
except Exception:
    pass
os._exit(0)
