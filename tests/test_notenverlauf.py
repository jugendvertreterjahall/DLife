"""E30 Phase 1.1 – Notenverlauf im Schulmodul (10.12.2026).

Vorher: Noten gab es nur live von beste.schule (ohne Konto gar nicht), ohne Historie, ohne Verlauf über die Zeit.
Jetzt: lokale Historie, die nur ergänzt wird (Korrektur/Ausblenden = neue Fassung, nie überschrieben oder gelöscht),
Übernahme der API-Noten mit stabilem Schlüssel, Auswertungen je Fach/gesamt/Schuljahr mit Filtern.

Nachweisarten: Logik mit Wegwerfordnern (tmp_path) und künstlichen Noten; Rohdaten im Format der beste.schule-API
(wie ``noten_logik`` sie liest), ohne Netzwerk.
"""
from __future__ import annotations

import json
from datetime import date

import pytest

from Dashboards.BesteSchule import notenverlauf as nv
from Dashboards.BesteSchule.notenverlauf import Filter, Notenverlauf

HEUTE = date(2026, 12, 10)


@pytest.fixture
def verlauf(tmp_path):
    return Notenverlauf(tmp_path)


def _zeilen(verlauf):
    return verlauf.datei.read_text(encoding="utf-8").splitlines()


def _api_note(kennung, fach, wert, datum, art="KA", gewicht=1, intervall=None):
    eintrag = {"id": kennung, "value": wert, "given_at": f"{datum}T08:00:00",
               "subject": {"name": fach}, "collection": {"type": art, "name": f"{art} {fach}", "weighting": gewicht}}
    if intervall:
        eintrag["interval"] = {"name": intervall}
    return eintrag


# ------------------------------------------------------------------ Grundlagen
@pytest.mark.parametrize("tag, schuljahr, halbjahr", [
    (date(2026, 8, 1), "2026/27", 1), (date(2026, 12, 10), "2026/27", 1), (date(2027, 1, 31), "2026/27", 1),
    (date(2027, 2, 1), "2026/27", 2), (date(2027, 7, 31), "2026/27", 2), (date(2027, 8, 1), "2027/28", 1),
    (date(2099, 9, 1), "2099/00", 1),
])
def test_schuljahr_und_halbjahr(tag, schuljahr, halbjahr):
    assert (nv.schuljahr_von(tag), nv.halbjahr_von(tag)) == (schuljahr, halbjahr)


@pytest.mark.parametrize("text, system, erwartet", [
    ("2", "noten", (2.0, 11.0)), ("2+", "noten", (1.7, 11.9)), ("2-", "noten", (2.3, 10.1)),
    ("2,5", "noten", (2.5, 9.5)), ("11", "punkte", (2.0, 11.0)), ("0", "punkte", (17 / 3, 0.0)),
])
def test_wert_lesen_wie_noten_logik(text, system, erwartet):
    wert, punkte = nv.wert_lesen(text, system)
    assert (round(wert, 4), round(punkte, 4)) == (round(erwartet[0], 4), round(erwartet[1], 4))


@pytest.mark.parametrize("text, system", [("7", "noten"), ("0", "noten"), ("16", "punkte"), ("11+", "punkte"),
                                          ("gut", "noten"), ("", "noten")])
def test_wert_lesen_lehnt_ungueltige_werte_ab(text, system):
    with pytest.raises(ValueError):
        nv.wert_lesen(text, system)


# ------------------------------------------------------------------ Historie: nur anhängen
def test_eintragen_korrigieren_ausblenden_ueberschreibt_nie(verlauf):
    mathe = verlauf.eintragen(fach="Mathe", wert_text="3", datum=date(2026, 11, 3), art="KA", heute=HEUTE)
    verlauf.eintragen(fach="Deutsch", wert_text="2+", datum=date(2026, 11, 5), heute=HEUTE)
    assert len(_zeilen(verlauf)) == 2

    korrigiert = verlauf.korrigieren(mathe.schluessel, wert_text="2", heute=HEUTE)
    assert (korrigiert.version, korrigiert.wert, korrigiert.schluessel) == (2, 2.0, mathe.schluessel)
    assert verlauf.korrigieren(mathe.schluessel, wert_text="2", heute=HEUTE) == korrigiert   # gleich → keine Fassung
    verlauf.ausblenden(mathe.schluessel)

    zeilen = _zeilen(verlauf)
    assert len(zeilen) == 4                                         # nur angehängt
    assert json.loads(zeilen[0])["wert_text"] == "3"                # Original unverändert in der Datei
    assert [f.wert_text for f in verlauf.historie(mathe.schluessel)] == ["3", "2", "2"]
    assert [l.fach for l in verlauf.aktuell()] == ["Deutsch"]       # ausgeblendet zählt nicht mehr
    assert [l.fach for l in verlauf.aktuell(mit_ausgeblendeten=True)] == ["Mathe", "Deutsch"]
    verlauf.ausblenden(mathe.schluessel, False)
    assert {l.fach for l in verlauf.aktuell()} == {"Mathe", "Deutsch"}


def test_korrektur_des_datums_setzt_schuljahr_und_halbjahr_neu(verlauf):
    note = verlauf.eintragen(fach="Bio", wert_text="2", datum=date(2026, 12, 1), heute=HEUTE)
    assert (note.schuljahr, note.halbjahr) == ("2026/27", 1)
    neu = verlauf.korrigieren(note.schluessel, datum=date(2026, 6, 20), heute=HEUTE)
    assert (neu.schuljahr, neu.halbjahr) == ("2025/26", 2)


@pytest.mark.parametrize("felder, meldung", [
    ({"fach": " ", "wert_text": "2", "datum": date(2026, 12, 1)}, "Fach"),
    ({"fach": "Mathe", "wert_text": "2", "datum": date(2026, 12, 11)}, "Zukunft"),
    ({"fach": "Mathe", "wert_text": "9", "datum": date(2026, 12, 1)}, "1 bis 6"),
    ({"fach": "Mathe", "wert_text": "2", "datum": date(2026, 12, 1), "gewicht": 0}, "Gewicht"),
])
def test_eintragen_prueft_eingaben_und_schreibt_dann_nichts(verlauf, felder, meldung):
    with pytest.raises(ValueError, match=meldung):
        verlauf.eintragen(heute=HEUTE, **felder)
    assert not verlauf.datei.exists()


def test_defekte_zeile_wird_uebersprungen_und_nicht_geloescht(verlauf):
    verlauf.eintragen(fach="Mathe", wert_text="2", datum=date(2026, 12, 1), heute=HEUTE)
    with verlauf.datei.open("a", encoding="utf-8") as datei:
        datei.write('{"schluessel": "lokal:kaputt", "fach": "Ma')         # abgebrochener Schreibvorgang
    vorher = verlauf.datei.read_bytes()
    assert [l.fach for l in verlauf.aktuell()] == ["Mathe"] and verlauf.defekte_zeilen == 1
    assert verlauf.datei.read_bytes() == vorher


def test_notensystem_einstellung(verlauf):
    assert verlauf.notensystem() == "noten"
    verlauf.notensystem_setzen("punkte")
    assert verlauf.notensystem() == "punkte"
    note = verlauf.eintragen(fach="Mathe", wert_text="11", datum=date(2026, 12, 1), system="punkte", heute=HEUTE)
    assert (note.wert, note.punkte) == (2.0, 11.0)
    with pytest.raises(ValueError):
        verlauf.notensystem_setzen("prozent")


# ------------------------------------------------------------------ Übernahme von beste.schule
def test_api_noten_uebernehmen_aendern_verschwinden(verlauf):
    roh = [_api_note(1, "Mathe", "2", "2026-10-01"), _api_note(2, "Englisch", "3-", "2026-10-02", art="SO"),
           {"id": 3, "value": "entschuldigt", "subject": {"name": "Sport"}}]
    assert verlauf.aus_beste_schule_uebernehmen(roh) == {"neu": 2, "geaendert": 0, "unveraendert": 0, "ohne_wert": 1}
    assert verlauf.aus_beste_schule_uebernehmen(roh)["unveraendert"] == 2
    assert len(_zeilen(verlauf)) == 2

    verlauf.ausblenden("bs:2")
    geaendert = [_api_note(1, "Mathe", "1-", "2026-10-01")]                  # beste.schule korrigiert, Englisch fehlt
    assert verlauf.aus_beste_schule_uebernehmen(geaendert)["geaendert"] == 1
    assert [f.wert_text for f in verlauf.historie("bs:1")] == ["2", "1-"]
    alle = {l.schluessel: l for l in verlauf.aktuell(mit_ausgeblendeten=True)}
    assert set(alle) == {"bs:1", "bs:2"}                                     # verschwundene Note bleibt
    assert alle["bs:2"].ausgeblendet                                         # Ausblendung bleibt

    verlauf.aus_beste_schule_uebernehmen([_api_note(2, "Englisch", "4", "2026-10-02", art="SO")])
    assert verlauf.historie("bs:2")[-1].ausgeblendet                         # auch nach Änderung durch die API


def test_api_noten_nur_ausblenden_nicht_aendern(verlauf):
    verlauf.aus_beste_schule_uebernehmen([_api_note(1, "Mathe", "2", "2026-10-01")])
    with pytest.raises(PermissionError):
        verlauf.korrigieren("bs:1", wert_text="1")


def test_api_halbjahr_aus_dem_zeitraum_sonst_aus_dem_datum(verlauf):
    verlauf.aus_beste_schule_uebernehmen([
        _api_note(1, "Mathe", "2", "2027-01-28", intervall="2. Halbjahr 2026/27"),
        _api_note(2, "Mathe", "3", "2027-01-28"),
    ])
    halbjahre = {l.schluessel: l.halbjahr for l in verlauf.aktuell()}
    assert halbjahre == {"bs:1": 2, "bs:2": 1}


def test_api_punkte_werden_erkannt(verlauf):
    verlauf.aus_beste_schule_uebernehmen([_api_note(1, "Mathe", "13", "2026-10-01"),
                                          _api_note(2, "Physik", "5", "2026-10-02")])
    punkte = {l.fach: (l.punkte, round(l.wert, 2)) for l in verlauf.aktuell()}
    assert punkte == {"Mathe": (13.0, 1.33), "Physik": (5.0, 4.0)}


# ------------------------------------------------------------------ Auswertung
def _bestand(verlauf):
    for fach, wert, tag, art in [
        ("Mathe", "3", date(2025, 9, 10), "KA"), ("Mathe", "1", date(2025, 11, 5), "SO"),
        ("Mathe", "2", date(2026, 3, 2), "KA"), ("Deutsch", "2", date(2025, 10, 1), "KA"),
        ("Mathe", "4", date(2026, 9, 15), "KA"), ("Deutsch", "3", date(2026, 10, 20), "KA"),
    ]:
        verlauf.eintragen(fach=fach, wert_text=wert, datum=tag, art=art, heute=HEUTE)
    return verlauf.aktuell()


def test_verlauf_je_fach_beginnt_je_schuljahr_neu(verlauf):
    daten = nv.verlauf_je_fach(_bestand(verlauf))
    mathe_alt, mathe_neu = daten["Mathe"]
    assert mathe_alt == [(date(2025, 9, 10), 3.0), (date(2025, 11, 5), 2.0),     # KA 3 und SO 1 → 0,5·3 + 0,5·1
                         (date(2026, 3, 2), 1.75)]                                # KA (3+2)/2 = 2,5 · 0,5 + SO 1 · 0,5
    assert mathe_neu == [(date(2026, 9, 15), 4.0)]                               # neues Schuljahr: neu begonnen
    assert daten["Deutsch"] == [[(date(2025, 10, 1), 2.0)], [(date(2026, 10, 20), 3.0)]]


def test_gesamtverlauf_mittelt_die_bekannten_fachschnitte(verlauf):
    gesamt = nv.gesamtverlauf(nv.verlauf_je_fach(_bestand(verlauf)))
    assert gesamt[0] == [(date(2025, 9, 10), 3.0), (date(2025, 10, 1), 2.5), (date(2025, 11, 5), 2.0),
                         (date(2026, 3, 2), 1.875)]
    assert gesamt[1] == [(date(2026, 9, 15), 4.0), (date(2026, 10, 20), 3.5)]


def test_schuljahresvergleich(verlauf):
    vergleich = nv.schuljahresvergleich(_bestand(verlauf))
    assert vergleich == {"2025/26": {"Deutsch": 2.0, "Mathe": 1.75, "Gesamt": 1.875},
                         "2026/27": {"Deutsch": 3.0, "Mathe": 4.0, "Gesamt": 3.5}}
    assert nv.schuljahre(_bestand(verlauf)) == ["2026/27", "2025/26"]


def test_filter_schuljahr_halbjahr_art_und_faecher(verlauf):
    bestand = _bestand(verlauf)
    assert len(nv.filtern(bestand, Filter(schuljahr="2025/26"))) == 4
    assert [l.datum for l in nv.filtern(bestand, Filter(schuljahr="2025/26", halbjahr=2))] == [date(2026, 3, 2)]
    assert {l.art for l in nv.filtern(bestand, Filter(art="ka"))} == {"KA"}
    assert {l.art for l in nv.filtern(bestand, Filter(art="so"))} == {"SO"}
    assert {l.fach for l in nv.filtern(bestand, Filter(faecher=frozenset({"Deutsch"})))} == {"Deutsch"}
    # ausgeblendete Fächer verschwinden auch aus dem Gesamtverlauf
    nur_deutsch = nv.filtern(bestand, Filter(faecher=frozenset({"Deutsch"})))
    assert nv.gesamtverlauf(nv.verlauf_je_fach(nur_deutsch))[0] == [(date(2025, 10, 1), 2.0)]


def test_leistung_ohne_datum_zaehlt_im_vergleich_aber_nicht_im_verlauf(verlauf):
    verlauf.aus_beste_schule_uebernehmen([{"id": 9, "value": "2", "subject": {"name": "Kunst"}}])
    leistungen = verlauf.aktuell()
    assert leistungen[0].datum is None and leistungen[0].schuljahr == ""
    assert nv.verlauf_je_fach(leistungen) == {} and nv.schuljahresvergleich(leistungen) == {}
