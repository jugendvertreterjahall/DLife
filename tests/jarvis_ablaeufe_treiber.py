"""Treiber für tests/test_jarvis_ablaeufe.py – läuft in einem EIGENEN Prozess mit Wegwerf-Datenordner.

Baut die komplette Oberfläche aus dem Hauptskript auf (ohne ``mainloop``) und löst die Abläufe der Jarvis-Seite
über die ECHTEN Knöpfe aus (``CTkButton.invoke()`` = derselbe Befehl wie ein Mausklick). Rückfragen beantwortet
ein fester Plan; eine unerwartete Rückfrage wird mit „Nein“ beantwortet. Ausgabe: eine JSON-Zeile „JARVIS_ABLAEUFE {…}“.
Geprüft wird (F17, 17.11.): Ein ANDERER Chat mit gleichem Titel wird nie überschrieben; der geöffnete Chat wird
an seiner Stelle aktualisiert; Verschieben überschreibt nichts und löscht nur die eigene alte Datei; ungültige
Ordnernamen werden abgewiesen; Löschen nur nach Bestätigung und nur den eigenen Chat.
Dazu F16 (18.11.): „zu Notizen hinzufügen“ legt eine Notiz im Ordner „Jarvis“ an, kein Doppel, leerer Chat → keine Notiz.
Dazu F21 Stufe 1 (21.11.): Das Belegfeld eines Chat-Ergebnisses erscheint im Thinking-Panel; ohne Beleg keine Belegzeile.
Dazu F16 Elemente 2–9 (11.12.2026, E34 Paket B): Löschen legt in den Papierkorb, Wiederherstellen überschreibt nichts,
„_Papierkorb“ ist als Ordner gesperrt und taucht in der Ordnerauswahl nicht auf, Anpinnen/Favorit werden gespeichert,
Listen öffnen den Chat, die Suche findet Nachrichten, ToDo aus markiertem Text, Lernplan aus dem Chat.
Dazu E37 F2 (12.12.2026): START im Intro und „Start“ in der Seitenleiste führen zur Startseite „Heute“, „Entwicklung“
zu Human Development; heutige Aufgaben lassen sich dort abhaken; „+ Aufgabe“ legt über den Dialog eine Aufgabe an.
Dazu E37 F5 (12.12.2026): Der Reiter „DLive-Befehle“ zeigt die Mail-Aufträge (Automatik aus), ohne Konto ehrliche
Meldung; erfundene, als bestätigt geprüfte Auftragsmails laufen durch die ECHTEN Werkzeuge (ohne Netz).
Dazu E37 F7 (12.12.2026): Im Bereich Schule legt das Formular des Reiters „Ziele“ ein Ziel im Datenordner an.
"""
from __future__ import annotations

import json
import os
import sys
import time
import traceback
from datetime import date, datetime, timedelta
from pathlib import Path

import customtkinter as ctk
import tkinter as tk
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
        dialoge.append({"art": art, "titel": titel, "text": str(text)[:300]})
    return melden


mb.askyesno = _frage
mb.showinfo, mb.showwarning, mb.showerror = _meldung("info"), _meldung("warnung"), _meldung("fehler")
ctk.CTk.mainloop = lambda self, *a, **k: None

g: dict = {"__name__": "__main__", "__file__": str(HAUPTSKRIPT)}
pruefungen: dict[str, bool] = {}


def pump() -> None:
    for _ in range(3):
        g["window"].update()


def pruefe(name: str, bedingung) -> None:
    pruefungen[name] = bool(bedingung)


def knopf(eltern, text):
    if eltern is None:
        return None
    for kind in eltern.winfo_children():
        if isinstance(kind, ctk.CTkButton) and kind.cget("text") == text:
            return kind
        treffer = knopf(kind, text)
        if treffer is not None:
            return treffer
    return None


def eingabe(eltern):
    for kind in eltern.winfo_children():
        if isinstance(kind, ctk.CTkEntry):
            return kind
        treffer = eingabe(kind)
        if treffer is not None:
            return treffer
    return None


def ablauf() -> None:
    exec(compile(HAUPTSKRIPT.read_text(encoding="utf-8"), str(HAUPTSKRIPT), "exec"), g)
    wurzel = Path(g["Data_Pfad"]) / "Jarvis_Ordner"

    def chat(titel, text):
        g["jarvis_chat_hinzufügen"].invoke()                       # „+ neuer Chat“
        pump()
        g["jarvis_chat_ueberschrift"].insert(0, titel)
        g["chat_meta"]["direkter_chat"] = [{"rolle": "user", "text": text}, {"rolle": "assistant", "text": f"Antwort auf {text}"}]
        g["jarvis_chatspeichern_button"].invoke()                  # „Speichern“
        pump()
        return g["current_chat_file"]

    a = chat("Mathe", "Frage A")
    a_inhalt = Path(a).read_bytes()
    b = chat("Mathe", "Frage B")                                     # gleicher Titel, anderer Chat
    pruefe("erster_chat_unter_titel", Path(a).name == "Mathe.json")
    pruefe("zweiter_chat_eigene_datei", Path(b).name == "Mathe (2).json")
    pruefe("erster_chat_unveraendert", Path(a).read_bytes() == a_inhalt)
    pruefe("hinweis_auf_anderen_namen", "Gespeichert als „Mathe (2)“" in dialoge[-1].get("text", ""))

    g["chat_laden"](Path(a))                                         # A öffnen, ergänzen, speichern
    pump()
    g["chat_meta"]["direkter_chat"].append({"rolle": "user", "text": "Nachtrag A"})
    g["jarvis_chatspeichern_button"].invoke()
    pump()
    pruefe("geoeffneter_chat_an_seiner_stelle_aktualisiert",
           g["current_chat_file"] == Path(a) and "Nachtrag A" in Path(a).read_text(encoding="utf-8")
           and sorted(p.name for p in (wurzel / "Allgemein").glob("*.json")) == ["Mathe (2).json", "Mathe.json"])

    # Verschieben von B in „Schule“, wo es schon einen anderen Chat „Mathe“ gibt
    belegt = wurzel / "Schule" / "Mathe.json"
    belegt.parent.mkdir(parents=True, exist_ok=True)
    belegt.write_text(json.dumps({"titel": "Mathe", "ordner": "Schule", "direkter_chat": []}), encoding="utf-8")
    belegt_vorher = belegt.read_bytes()
    g["chat_laden"](Path(b))
    pump()

    def verschieben(ordnername):
        g["jarvis_ordner_jarvis_button"].invoke()                  # „In Ordner Verschieben“
        pump()
        popup = [k for k in g["window"].winfo_children() if isinstance(k, ctk.CTkToplevel)][-1]
        eingabe(popup).insert(0, ordnername)
        knopf(popup, "Fertsch").invoke()
        pump()
        if popup.winfo_exists():
            popup.destroy()

    verschieben("..")                                                # ungültig → abgewiesen, nichts passiert
    pruefe("ungueltiger_ordner_abgewiesen", dialoge[-1]["art"] == "warnung" and Path(b).exists()
           and g["current_chat_file"] == Path(b))
    verschieben("Schule")
    neu_b = g["current_chat_file"]
    pruefe("verschieben_ueberschreibt_nichts", Path(neu_b) == wurzel / "Schule" / "Mathe (2).json"
           and belegt.read_bytes() == belegt_vorher and "Frage B" in Path(neu_b).read_text(encoding="utf-8"))
    pruefe("verschieben_entfernt_nur_die_alte_eigene_datei", not Path(b).exists() and Path(a).exists())

    # Löschen: verneint → nichts; bestätigt → nur der geöffnete Chat
    antworten[:] = [False]
    g["jarvis_chatlöschen_button"].invoke()
    pump()
    pruefe("loeschen_verneint_behaelt", Path(neu_b).exists())
    antworten[:] = [True]
    g["jarvis_chatlöschen_button"].invoke()
    pump()
    pruefe("loeschen_bestaetigt_nur_eigener_chat", not Path(neu_b).exists() and Path(a).exists() and belegt.exists())
    pruefe("keine_temp_dateien", not list(wurzel.rglob("*.tmp")))

    # F16 Elemente 2–9 (11.12.2026, E34 Paket B) – über die echten Knöpfe und Fenster der Jarvis-Seite
    papierkorb = wurzel / "_Papierkorb"
    pruefe("loeschen_legt_in_den_papierkorb", (papierkorb / "Mathe (2).json").exists()
           and "Papierkorb" in dialoge[-1].get("text", ""))
    seitenleiste = g["jarvis_sidebar_frame"]

    def neues_fenster(ausloesen):
        vorher = {k for k in g["window"].winfo_children() if isinstance(k, ctk.CTkToplevel)}
        ausloesen()
        pump()
        neu = [k for k in g["window"].winfo_children() if isinstance(k, ctk.CTkToplevel) and k not in vorher]
        return neu[-1] if neu else None

    korb = neues_fenster(lambda: knopf(seitenleiste, "Papierkorb").invoke())
    knopf(korb, "Wiederherstellen").invoke()
    pump()
    zurueck = wurzel / "Schule" / "Mathe (2).json"
    pruefe("papierkorb_wiederherstellen_ueberschreibt_nichts", zurueck.exists()
           and "Frage B" in zurueck.read_text(encoding="utf-8") and belegt.read_bytes() == belegt_vorher
           and not list(papierkorb.glob("*.json")))
    korb.destroy()

    g["chat_laden"](Path(a))
    pump()
    verschieben("_Papierkorb")
    pruefe("papierkorb_als_ordnername_abgewiesen", dialoge[-1]["art"] == "warnung" and Path(a).exists()
           and g["current_chat_file"] == Path(a))
    ordnerwahl = neues_fenster(lambda: knopf(seitenleiste, "Alle Ordner anzeigen").invoke())
    pruefe("ordnerauswahl_ohne_papierkorb", ordnerwahl is not None and knopf(ordnerwahl, "_Papierkorb") is None
           and knopf(ordnerwahl, "Schule") is not None)
    ordnerwahl.destroy()

    g["jarvis_arbeiten_anpinnen_button"].invoke()
    pump()
    g["jarvis_arbeiten_favorit_button"].invoke()
    pump()
    gespeichert = json.loads(Path(a).read_text(encoding="utf-8"))
    pruefe("anpinnen_und_favorit_gespeichert", gespeichert.get("angepinnt") is True and gespeichert.get("favorit") is True
           and g["jarvis_arbeiten_anpinnen_button"].cget("text") == "Nicht mehr anpinnen"
           and g["jarvis_arbeiten_favorit_button"].cget("text") == "Kein Favorit mehr")
    g["jarvis_chat_hinzufügen"].invoke()                             # neuer Chat: Knöpfe wieder im Grundzustand
    pump()
    liste = neues_fenster(lambda: knopf(seitenleiste, "Angepinnte anzeigen").invoke())
    knopf(liste, "Öffnen").invoke()
    pump()
    pruefe("angepinnte_liste_oeffnet_chat", g["current_chat_file"] == Path(a) and not liste.winfo_exists()
           and g["jarvis_arbeiten_anpinnen_button"].cget("text") == "Nicht mehr anpinnen")
    favoriten = neues_fenster(lambda: knopf(seitenleiste, "Favoriten anzeigen").invoke())
    pruefe("favoritenliste", favoriten is not None and len(favoriten.liste.winfo_children()) == 1)
    favoriten.destroy()

    g["jarvis_suche"].insert(0, "Nachtrag")
    treffer = neues_fenster(g["chats_suchen"])
    pruefe("suche_findet_nachricht", treffer is not None and len(treffer.liste.winfo_children()) == 1
           and "1 Chat(s) gefunden" in treffer.hinweis.cget("text"))
    treffer.destroy()

    verlauf = g["jarvis_chatverlauf"]._textbox
    start = verlauf.search("Nachtrag A", "1.0")
    verlauf.tag_add("sel", start, f"{start}+{len('Nachtrag A')}c")
    dialog = neues_fenster(g["jarvis_arbeiten_todo_button"].invoke)
    pruefe("todo_vorschlag_aus_markierung", dialog is not None and dialog.titel.get() == "Nachtrag A")
    dialog.faellig.insert(0, "morgen")
    knopf(dialog, "Anlegen").invoke()
    pump()
    morgen = (g["_berlin_heute"]() + timedelta(days=1)).isoformat()
    neue_todos = [t for t in g["todo_service"].get_all_todos(status="aktiv") if t.titel == "Nachtrag A"]
    pruefe("todo_aus_chat_angelegt", len(neue_todos) == 1 and neue_todos[0].datum == morgen
           and "Mathe" in neue_todos[0].beschreibung and dialoge[-1]["art"] == "info")

    anzahl_plaene = len(g["lernplan_karten"])
    antworten[:] = [True]
    g["jarvis_arbeiten_lernplan_button"].invoke()
    pump()
    plan = g["lernplan_karten"][-1] if len(g["lernplan_karten"]) > anzahl_plaene else None
    pruefe("lernplan_aus_chat", plan is not None and plan.lernplanname == "Mathe" and "ungeprüft" in plan.notizen
           and "Du: Frage A" in plan.notizen)
    # Befund 11.12.: Öffnen eines Lernplans brach im Notizen-Reiter ab (LernplanCard ohne „notizen“); Notizen gingen
    # beim Neustart verloren. Jetzt: öffnen ohne Fehler, Notizen gespeichert.
    g["lernplan_oeffnen"](plan)
    pump()
    gespeicherte_plaene = [json.loads(p.read_text(encoding="utf-8"))
                           for p in (Path(g["Data_Pfad"]) / "Lernplan_Ordner").glob("*.json")]
    pruefe("lernplan_oeffnet_und_notizen_gespeichert",
           g["lernplan_dashboard_frame"].notizen_textbox.get("1.0", "end").strip() == plan.notizen.strip()
           and any(p.get("notizen", "").startswith("Aus dem Jarvis-Chat „Mathe“") for p in gespeicherte_plaene))

    # F16 „zu Notizen hinzufügen“: aktueller Chat → klassische Notiz (Ordner „Jarvis“, Tag „jarvis“), kein Doppel
    notizen = g["note_service"]
    c = chat("Photosynthese", "Was ist Photosynthese?")
    c_inhalt = Path(c).read_bytes()
    g["jarvis_arbeiten_zsm_button"].invoke()                         # „zu Notizen hinzufügen“
    pump()
    jarvis_notizen = notizen.get_all_notes(folder="Jarvis")
    pruefe("chat_als_notiz_angelegt", len(jarvis_notizen) == 1 and jarvis_notizen[0].titel == "Photosynthese"
           and jarvis_notizen[0].tags == "jarvis" and dialoge[-1]["art"] == "info" and "angelegt" in dialoge[-1]["text"])
    inhalt = jarvis_notizen[0].inhalt if jarvis_notizen else ""
    pruefe("notiz_mit_verlauf_und_hinweis_ungeprueft", "ungeprüft" in inhalt
           and inhalt.endswith("Du: Was ist Photosynthese?\n\nJarvis: Antwort auf Was ist Photosynthese?"))
    pruefe("notiz_in_normaler_notizliste", any(d["titel"] == "Photosynthese" for _, d in g["_alle_notizen_finden"]()))
    g["jarvis_arbeiten_zsm_button"].invoke()                         # derselbe Chat noch einmal
    pump()
    pruefe("kein_doppel_bei_zweitem_klick", len(notizen.get_all_notes(folder="Jarvis")) == 1
           and dialoge[-1]["art"] == "info" and "bereits" in dialoge[-1]["text"])
    pruefe("chat_datei_bleibt_unveraendert", Path(c).read_bytes() == c_inhalt)
    g["jarvis_chat_hinzufügen"].invoke()                             # leerer neuer Chat
    pump()
    anzahl_vorher = len(notizen.get_all_notes())
    g["jarvis_arbeiten_zsm_button"].invoke()
    pump()
    pruefe("leerer_chat_keine_notiz", len(notizen.get_all_notes()) == anzahl_vorher
           and dialoge[-1]["art"] == "info" and "leer" in dialoge[-1]["text"])

    # F21 Stufe 1 (21.11.): Belegfeld im Thinking-Panel – über die echte Nachrichtenverarbeitung der App
    # (_poll_coding_agent_messages), mit einem Beleg aus dem echten Quellenbuch; ohne Beleg keine Belegzeile.
    from src.application.services.coding_agent_session import SessionMessage
    from src.infrastructure.ai.aufgaben_klassifikation import Notizabsicht
    from src.infrastructure.ai.quellenbindung import Quellenbuch
    buch = Quellenbuch()
    buch.erfasse("search_notes", {"query": "Mathe"}, {"success": True, "status": "success", "result": "Found notes: Mathe Formeln"})
    beleg = buch.beleg(Notizabsicht.TITEL)
    panel = g["thinking_panel"]

    def panel_nach(nutzlast):
        vorher = panel.get("1.0", "end")
        g["coding_agent_session"].messages.put(SessionMessage("chat_completed", nutzlast))
        g["_poll_coding_agent_messages"]()
        pump()
        return panel.get("1.0", "end")[len(vorher) - 1:]

    mit = panel_nach({"answer": buch.antwort_titel(), "status": "completed", "tool_calls": 1, "errors": [], "beleg": beleg})
    # F24/B4 (22.11.): Überschrift „Herkunft der Antwort“ statt „Beleg“ (ein Lesevorgang ist kein Nachweis der Richtigkeit).
    pruefe("beleg_im_thinking_panel", f"Herkunft der Antwort: {beleg['text']}" in mit and "Beleg:" not in mit
           and "Quelle: Notizsuche „Mathe“: gefunden – Mathe Formeln" in mit and "Chat beendet · Status: completed" in mit)
    ohne = panel_nach({"answer": "1914.", "status": "completed", "tool_calls": 0, "errors": []})
    pruefe("ohne_beleg_keine_belegzeile", "Herkunft der Antwort:" not in ohne and "Chat beendet · Status: completed" in ohne)

    # E34 Paket D: Reiter „Postfach“ im echten Kommunikationszentrum. Testumgebung ohne Mailkonto (Umgebung leer,
    # frischer Datenordner) → kein Netz; „Konto …“ führt zum Formular der Zugangsdaten.
    g["_seiten_befehle"]["Kommunikation"]()                          # Seitenleiste „Kommunikation“
    pump()
    zentrum = g["kommunikation"]
    postfach = zentrum.seite("Postfach")
    pruefe("postfach_reiter_ohne_konto", zentrum._reiter.get() == "Postfach" and postfach._postfach is None
           and postfach.status.cget("text").startswith("⚠") and "So richtest du" in postfach.text.get("1.0", "end"))
    postfach._einrichten_klick()                                      # „Konto …“
    pump()
    befehle = zentrum.seite("DLive-Befehle")
    pruefe("postfach_konto_fuehrt_zum_formular", zentrum._reiter.get() == "DLive-Befehle" and befehle._formular_sichtbar
           and befehle._formular.winfo_ismapped())

    # E34 Paket E: Bereich „Passwörter“ – Tresor mit den echten Standardwerten (Argon2id) anlegen, Eintrag über das
    # Formular speichern, sperren und wieder entsperren; die Datei enthält keinen Klartext.
    def warten(bedingung, sekunden: float = 20.0) -> bool:
        ende = time.monotonic() + sekunden
        while time.monotonic() < ende:
            pump()
            if bedingung():
                return True
            time.sleep(0.02)
        return False

    g["_seiten_befehle"]["Passwörter"]()                             # Seitenleiste „Passwörter“
    pump()
    pm = g["passwortmanager"]
    pruefe("passwoerter_zeigt_einrichtung", not pm.tresor.vorhanden and pm.wiederholen_feld.winfo_ismapped())
    satz = "Ablauf-Testsatz für den Tresor"
    pm.master_feld.insert(0, satz)
    pm.wiederholen_feld.insert(0, satz)
    pm.anlegen()
    angelegt = warten(lambda: pm._war_entsperrt and hasattr(pm, "felder"))
    pm.felder["titel"].insert(0, "Testdienst")
    pm.felder["passwort"].insert(0, "Ablauf-Geheimnis-99")
    gespeichert = pm.speichern()
    datei = Path(g["Data_Pfad"]) / "Passwortmanager" / "tresor.json"
    inhalt = datei.read_bytes() if datei.exists() else b""
    pruefe("tresor_angelegt_ohne_klartext", angelegt and gespeichert and b'"argon2id"' in inhalt
           and b"Ablauf-Geheimnis-99" not in inhalt and b"Testdienst" not in inhalt)
    pm.sperren()
    pm.master_feld.insert(0, satz)
    pm.entsperren()
    pruefe("tresor_wieder_entsperrt", warten(lambda: pm._war_entsperrt and len(pm._zeilen) == 1)
           and pm.tresor.eintraege()[0].passwort == "Ablauf-Geheimnis-99")
    g["_nach_datenwechsel_neu_laden"]()                              # wie nach „Backup wiederherstellen“
    pump()
    pruefe("tresor_gesperrt_nach_datenwechsel", not pm.tresor.entsperrt and "Daten wurden ersetzt" in pm.status.cget("text")
           and pm.master_feld.winfo_ismapped())

    # E37 F3: strukturierten Lernplan (erfunden) über den echten Import anlegen und gegliedert anzeigen
    plan_datei = Path(g["Data_Pfad"]) / "ablauf_lernplan.json"
    plan_datei.write_text(json.dumps({
        "format": "DLive-Lernplan", "version": 1, "name": "Ablauf-Lernplan", "fach": "Test", "beschreibung": "erfunden",
        "module": [{"id": "x1", "titel": "Einstieg", "zeitraum": "Woche 1", "ziele": ["anfangen"], "voraussetzungen": [],
                    "schritte": [{"text": "Erster Schritt", "art": "thema"}],
                    "videos": [{"titel": "Video", "url": "https://www.youtube.com/watch?v=ccccccccccc"}]},
                   {"id": "x2", "titel": "Weiter", "voraussetzungen": ["x1"], "schritte": [{"text": "Zweiter", "art": "praxis"}],
                    "videos": []}]}), encoding="utf-8")
    vorher = len(g["lernplan_karten"])
    antworten.append(True)                                            # „Lernplan importieren?“ → Ja
    neuer_plan = g["lernplan_importieren"](str(plan_datei))
    pump()
    pruefe("lernplan_import_legt_plan_an", neuer_plan is not None and len(g["lernplan_karten"]) == vorher + 1
           and [m["id"] for m in neuer_plan.module] == ["x1", "x2"] and len(neuer_plan.schritte) == 2)
    g["lernplan_oeffnen"](neuer_plan)
    pump()

    def text_von(widget) -> str:
        try:
            wert = widget.cget("text")
        except (ValueError, tk.TclError):                            # nicht jedes Widget hat „text“
            return ""
        return wert if isinstance(wert, str) else ""

    def texte(widget) -> list[str]:
        gefunden = []
        for kind in widget.winfo_children():
            if wert := text_von(kind):
                gefunden.append(wert)
            gefunden.extend(texte(kind))
        return gefunden
    angezeigt = texte(g["lernplan_dashboard_frame"].schritte_liste_frame)
    pruefe("lernplan_module_gegliedert", any(z.startswith("x1 · Einstieg") for z in angezeigt)
           and "Voraussetzungen offen (x1)" in angezeigt and "Erster Schritt" in angezeigt)

    # E37 F2: Startseite „Heute“ – über den echten START-Knopf, mit den Daten dieses Wegwerf-Kontos
    todo_service, startseite, app = g["todo_service"], g["startseite"], g["app"]
    todo_service.add_todo(g["ToDoDTO"](titel="Ablauf-Aufgabe heute", datum=date.today().isoformat()))
    g["start_button_main"].invoke()
    pump()
    auf_start = texte(startseite)
    pruefe("startseite_ueber_start_knopf", app.aktueller_main_frame is g["startseite_frame"]
           and any(z.startswith("Guten ") for z in auf_start) and "Ablauf-Lernplan" in auf_start
           and "Noch nicht eingerichtet." in auf_start and "Nicht verbunden." in auf_start
           and any(z.startswith("Ablauf-Aufgabe heute") for z in auf_start))
    eintrag = next(a for a in todo_service.get_all_todos(status="aktiv") if a.titel == "Ablauf-Aufgabe heute")
    startseite.aufgaben_haken[str(eintrag.id)].toggle()               # Haken auf der Startseite
    pump()
    pruefe("startseite_aufgabe_abhaken", any(a.titel == "Ablauf-Aufgabe heute"
                                             for a in todo_service.get_all_todos(status="erledigt"))
           and str(eintrag.id) not in startseite.aufgaben_haken)
    g["_seiten_befehle"]["Entwicklung"]()
    pump()
    in_entwicklung = app.aktueller_main_frame is g["human_development_frame"]
    g["_seiten_befehle"]["Start"]()
    pump()
    pruefe("seitenleiste_start_und_entwicklung", in_entwicklung and app.aktueller_main_frame is g["startseite_frame"])
    dialog = g["_startseite_neue_aufgabe"]()                          # „+ Aufgabe“
    pump()
    titel_passt = dialog.title() == "Neue Aufgabe"
    dialog.titel.insert(0, "Ablauf-Neue-Aufgabe")
    angelegt = dialog.speichern()
    pump()
    neu = [a for a in todo_service.get_all_todos(status="aktiv") if a.titel == "Ablauf-Neue-Aufgabe"]
    pruefe("startseite_neue_aufgabe_dialog", titel_passt and angelegt and len(neu) == 1 and not neu[0].beschreibung)

    # E37 F5: Aufträge per Mail an Jarvis – Reiter, ehrliche Meldung ohne Konto, echte Werkzeuge (erfundene Mails)
    from mail.postfach import BefehlsMail
    from src.application.services import mail_auftraege as ma
    steuerung = g["mail_auftrags_steuerung"]
    dashboard = zentrum.seite("DLive-Befehle").dashboard
    pruefe("befehle_reiter_zeigt_auftraege", isinstance(dashboard, g["MailDashboard"])
           and dashboard.schalter_wert.get() is False and not steuerung.dienst.automatisch and not steuerung.geplant)
    steuerung.jetzt_pruefen()
    pump()
    pruefe("befehle_ohne_konto_ehrlich", "Kein Mailkonto eingerichtet" in steuerung.zustand)
    adresse, echt = "ablauf@web.de", "mx.web.de; dkim=pass header.d=web.de; dmarc=pass header.from=web.de"

    def auftrag(nr, betreff, text=""):
        return BefehlsMail(uid=str(nr), nachrichten_id=f"<ablauf-{nr}@web.de>", absender=adresse, betreff=betreff,
                           text=text, datum=datetime.now(), pruefung=echt)
    vorgaenge = steuerung.dienst.vorbereiten(
        [auftrag(1, "[DLive] Erinnere mich morgen um 9 Uhr an den Ablauf-Zahnarzt"),
         auftrag(2, "[DLive] Todo", "Ablauf-Milch kaufen"), auftrag(3, "[DLive] Welche ToDos habe ich?")],
        erlaubter_absender=adresse, vertraut=ma.pruefer("imap.web.de", adresse), code="")
    ergebnisse = [steuerung.dienst.bearbeiten(v, steuerung._ausfuehrer) for v in vorgaenge]
    pump()
    titel = [a.titel for a in todo_service.get_all_todos(status="aktiv")]
    pruefe("mail_auftrag_legt_echt_an", [e.status for e in ergebnisse[:2]] == [ma.ERLEDIGT, ma.ERLEDIGT]
           and any("Zahnarzt" in x for x in titel) and any("Milch" in x for x in titel))
    pruefe("mail_uebersicht_nur_lesend", len(ergebnisse) == 3 and ergebnisse[2].status == ma.ERLEDIGT
           and "Zahnarzt" in ergebnisse[2].meldung and len(todo_service.get_all_todos(status="aktiv")) == len(titel))

    # E37 F7: eigenes Schulziel über das Formular im Reiter „Ziele“ (Bereich Schule)
    g["_seiten_befehle"]["Schule"]()
    pump()
    ziele = g["beste_schule_frame"]._schulziele
    ziele.formular_zeigen()
    ziele.zielwert.insert(0, "2,0")
    gespeichert = ziele.speichern()
    pump()
    alle_ziele = ziele.speicher.alle()
    pruefe("schulziel_anlegen", gespeichert and len(alle_ziele) == 1 and alle_ziele[0].fach == "Gesamtschnitt"
           and (Path(g["Data_Pfad"]) / "BesteSchule_Ordner" / "schulziele.json").exists())


try:
    ablauf()
    fehler = None
except Exception:
    fehler = traceback.format_exc()
print("JARVIS_ABLAEUFE " + json.dumps({"pruefungen": pruefungen, "dialoge": dialoge, "fehler": fehler}, ensure_ascii=False),
      flush=True)
try:
    g["window"].destroy()
except Exception:
    pass
os._exit(0)
