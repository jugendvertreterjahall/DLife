"""Konten, Rollen, Anmeldung, Sitzungsübergabe, Mandantentrennung, Nutzungszähler."""
from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta, timezone

import pytest

from src.application import sitzung as sitzung_modul
from src.application.services import benutzer as b
from src.application.services import telemetrie

PW = "Sommer-Regen-42-Blau"
PW2 = "Winter-Schnee-17-Rot"


class Uhr:
    def __init__(self):
        self.jetzt = datetime(2026, 11, 15, 12, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.jetzt

    def vor(self, **kwargs):
        self.jetzt += timedelta(**kwargs)


@pytest.fixture
def stamm(tmp_path, monkeypatch):
    monkeypatch.setenv("DLIVE_BASE_DIR", str(tmp_path))
    monkeypatch.setenv("DLIVE_DATA_DIR", str(tmp_path))
    return tmp_path


@pytest.fixture
def verwaltung(stamm):
    uhr = Uhr()
    v = b.BenutzerVerwaltung(uhr=uhr)
    v.uhr = uhr
    yield v
    v.close()


@pytest.fixture
def admin(verwaltung):
    return verwaltung.ersteinrichtung("Erika", PW)


# --------------------------------------------------------------------------- Einrichtung & Rollen
def test_erstes_konto_ist_admin_und_behaelt_den_altbestand(verwaltung, stamm):
    assert not verwaltung.hat_konten()
    admin = verwaltung.ersteinrichtung("Erika", PW)
    assert admin.ist_admin and admin.primaer and admin.datenordner == stamm.resolve()
    assert verwaltung.hat_konten() and verwaltung.namen() == ["Erika"]
    with pytest.raises(b.BenutzerFehler):
        verwaltung.ersteinrichtung("Zweiter", PW)                       # nur einmal möglich


def test_weitere_konten_bekommen_eigenen_ordner_und_rollenrechte(verwaltung, admin, stamm):
    nutzer = verwaltung.konto_anlegen(admin, "Lena", PW, "standard")
    kind = verwaltung.konto_anlegen(admin, "Tim", PW, "eingeschraenkt")
    assert nutzer.datenordner == stamm.resolve() / "Benutzer" / nutzer.id and nutzer.datenordner.is_dir()
    assert nutzer.datenordner != kind.datenordner != admin.datenordner

    assert not nutzer.ist_admin and nutzer.darf(b.RECHT_KOMMUNIKATION) and nutzer.darf(b.RECHT_KI_CLOUD)
    assert not nutzer.darf(b.RECHT_SYSTEM_EINSEHEN)
    assert kind.darf(b.RECHT_JARVIS) and not kind.darf(b.RECHT_KI_CLOUD) and not kind.darf(b.RECHT_KOMMUNIKATION)
    assert admin.darf(b.RECHT_NUTZER_VERWALTEN) and admin.rollen_titel == "Besitzer"      # E41: Besitzerkonto


@pytest.mark.parametrize("name, passwort, rolle", [
    ("ab", PW, "standard"), ("../boese", PW, "standard"), ("Erika", PW, "standard"), ("erika", PW, "standard"),
    ("Lena", "kurz", "standard"), ("Lena", "lena-ist-super-toll", "standard"), ("Lena", PW, "superadmin"),
])
def test_ungueltige_konten_werden_abgelehnt(verwaltung, admin, name, passwort, rolle):
    with pytest.raises(ValueError):
        verwaltung.konto_anlegen(admin, name, passwort, rolle)
    assert verwaltung.anzahl() == 1


def test_passwoerter_liegen_nur_als_hash_in_der_datenbank(verwaltung, admin, stamm):
    roh = (stamm / "System" / b.DB_NAME).read_bytes()
    assert PW.encode() not in roh and b"scrypt$" in roh


# --------------------------------------------------------------------------- Autorisierung
def test_nur_admins_duerfen_konten_verwalten(verwaltung, admin):
    lena = verwaltung.konto_anlegen(admin, "Lena", PW)
    for aktion in (
        lambda: verwaltung.liste(lena),
        lambda: verwaltung.konto_anlegen(lena, "Tim", PW),
        lambda: verwaltung.rolle_setzen(lena, lena.id, "admin"),                 # sich selbst befördern
        lambda: verwaltung.passwort_zuruecksetzen(lena, admin.id, PW2),
        lambda: verwaltung.aktiv_setzen(lena, admin.id, False),
        lambda: verwaltung.konto_loeschen(lena, admin.id, daten_loeschen=True),
        lambda: verwaltung.audit_lesen(lena),
    ):
        with pytest.raises(PermissionError):
            aktion()
    assert verwaltung.holen(lena.id).rolle == "standard"
    assert verwaltung.anmelden("Erika", PW).ist_admin                           # Admin-Passwort unverändert


def test_deaktiviertes_admin_objekt_hat_keine_rechte_mehr(verwaltung, admin):
    zweiter = verwaltung.konto_anlegen(admin, "Chef", PW)
    verwaltung.rolle_setzen(admin, zweiter.id, "admin", besitzer_passwort=PW)    # E41: nur mit Besitzer-Passwort
    verwaltung.aktiv_setzen(admin, zweiter.id, False)
    veraltet = verwaltung.holen(zweiter.id)
    assert not veraltet.ist_admin
    with pytest.raises(PermissionError):
        verwaltung.liste(veraltet)


def test_letzter_admin_bleibt_erhalten(verwaltung, admin):
    lena = verwaltung.konto_anlegen(admin, "Lena", PW)
    with pytest.raises(b.BenutzerFehler):
        verwaltung.rolle_setzen(admin, admin.id, "standard")
    with pytest.raises(b.BenutzerFehler):
        verwaltung.aktiv_setzen(admin, admin.id, False)
    with pytest.raises(b.BenutzerFehler):
        verwaltung.konto_loeschen(admin, admin.id, daten_loeschen=False)
    verwaltung.rolle_setzen(admin, lena.id, "admin", besitzer_passwort=PW)
    verwaltung.rolle_setzen(admin, lena.id, "standard")                          # mit zwei Admins erlaubt
    assert verwaltung.holen(admin.id).ist_admin


# --------------------------------------------------------------------------- Anmeldung
def test_anmeldung_und_gleiche_meldung_fuer_falsches_passwort_und_unbekannten_namen(verwaltung, admin):
    assert verwaltung.anmelden("erika", PW).id == admin.id                      # Name ohne Groß-/Kleinschreibung
    assert verwaltung.holen(admin.id).letzte_anmeldung.startswith("2026-11-15")
    meldungen = set()
    for name, passwort in (("Erika", "falsch-falsch-1"), ("GibtEsNicht", PW), ("", "")):
        with pytest.raises(b.AnmeldungFehlgeschlagen) as fehler:
            verwaltung.anmelden(name, passwort)
        meldungen.add(str(fehler.value))
    assert meldungen == {"Benutzername oder Passwort stimmt nicht."}


def test_sperre_nach_fehlversuchen_und_ablauf_der_sperre(verwaltung, admin):
    for _ in range(b.MAX_FEHLVERSUCHE):
        with pytest.raises(b.AnmeldungFehlgeschlagen):
            verwaltung.anmelden("Erika", "falsch-falsch-1")
    with pytest.raises(b.AnmeldungFehlgeschlagen) as fehler:
        verwaltung.anmelden("Erika", PW)                                        # richtiges Passwort hilft während der Sperre nicht
    assert "Fehlversuche" in str(fehler.value)
    verwaltung.uhr.vor(minutes=6)
    assert verwaltung.anmelden("Erika", PW).id == admin.id
    assert any(e["aktion"] == "anmeldung_gesperrt" for e in verwaltung.audit_lesen(admin))


def test_deaktiviertes_konto_kann_sich_nicht_anmelden(verwaltung, admin):
    lena = verwaltung.konto_anlegen(admin, "Lena", PW)
    verwaltung.aktiv_setzen(admin, lena.id, False)
    with pytest.raises(b.AnmeldungFehlgeschlagen) as fehler:
        verwaltung.anmelden("Lena", PW)
    assert "deaktiviert" in str(fehler.value) and verwaltung.namen() == ["Erika"]


def test_passwort_aendern_und_zuruecksetzen(verwaltung, admin):
    lena = verwaltung.konto_anlegen(admin, "Lena", PW)
    with pytest.raises(b.BenutzerFehler):
        verwaltung.passwort_aendern(lena, "falsches-altes-1", PW2)
    with pytest.raises(ValueError):
        verwaltung.passwort_aendern(lena, PW, "kurz")
    verwaltung.passwort_aendern(lena, PW, PW2)
    assert verwaltung.anmelden("Lena", PW2).id == lena.id
    verwaltung.passwort_zuruecksetzen(admin, lena.id, PW)
    assert verwaltung.anmelden("Lena", PW).id == lena.id
    with pytest.raises(b.AnmeldungFehlgeschlagen):
        verwaltung.anmelden("Lena", PW2)


# --------------------------------------------------------------------------- Sitzungstoken
def test_sitzungstoken_ist_einmalig_kurzlebig_und_nur_als_hash_gespeichert(verwaltung, admin, stamm):
    token = verwaltung.sitzung_ausstellen(admin)
    assert token.encode() not in (stamm / "System" / b.DB_NAME).read_bytes()
    assert verwaltung.sitzung_einloesen(token).id == admin.id
    assert verwaltung.sitzung_einloesen(token) is None                           # zweites Einlösen scheitert
    assert verwaltung.sitzung_einloesen("") is None and verwaltung.sitzung_einloesen("erfunden") is None

    abgelaufen = verwaltung.sitzung_ausstellen(admin)
    verwaltung.uhr.vor(minutes=3)
    assert verwaltung.sitzung_einloesen(abgelaufen) is None


def test_token_eines_inzwischen_deaktivierten_kontos_ist_wertlos(verwaltung, admin):
    lena = verwaltung.konto_anlegen(admin, "Lena", PW)
    token = verwaltung.sitzung_ausstellen(lena)
    verwaltung.aktiv_setzen(admin, lena.id, False)
    assert verwaltung.sitzung_einloesen(token) is None


# --------------------------------------------------------------------------- Löschen & Audit
def test_konto_loeschen_entfernt_daten_nur_im_eigenen_ordner(verwaltung, admin, stamm):
    (stamm / "ToDo_Ordner").mkdir()
    (stamm / "ToDo_Ordner" / "admin.json").write_text("admin-daten", encoding="utf-8")
    lena = verwaltung.konto_anlegen(admin, "Lena", PW)
    tim = verwaltung.konto_anlegen(admin, "Tim", PW)
    (lena.datenordner / "notiz.txt").write_text("lena", encoding="utf-8")
    (tim.datenordner / "notiz.txt").write_text("tim", encoding="utf-8")

    verwaltung.konto_loeschen(admin, lena.id, daten_loeschen=True)
    verwaltung.konto_loeschen(admin, tim.id, daten_loeschen=False)
    assert not lena.datenordner.exists()
    assert (tim.datenordner / "notiz.txt").read_text(encoding="utf-8") == "tim"   # Daten bewusst behalten
    assert (stamm / "ToDo_Ordner" / "admin.json").exists()
    assert verwaltung.namen() == ["Erika"]
    with pytest.raises(b.AnmeldungFehlgeschlagen):
        verwaltung.anmelden("Lena", PW)


def test_admin_aktionen_stehen_im_audit_ohne_geheimnisse(verwaltung, admin):
    lena = verwaltung.konto_anlegen(admin, "Lena", PW)
    verwaltung.rolle_setzen(admin, lena.id, "eingeschraenkt")
    verwaltung.passwort_zuruecksetzen(admin, lena.id, PW2)
    verwaltung.aktiv_setzen(admin, lena.id, False)
    verwaltung.audit_eintragen(admin, "fehlerprotokoll_eingesehen")
    eintraege = verwaltung.audit_lesen(admin)
    aktionen = [e["aktion"] for e in eintraege]
    assert aktionen[:5] == ["fehlerprotokoll_eingesehen", "konto_deaktiviert", "passwort_zurueckgesetzt", "rolle_geaendert", "konto_angelegt"]
    assert eintraege[3]["details"] == "standard → eingeschraenkt" and eintraege[3]["akteur"] == "Erika"
    assert PW not in str(eintraege) and PW2 not in str(eintraege)


# --------------------------------------------------------------------------- Sitzungsaufbau der Anwendung
def test_ohne_konten_startet_dlive_im_einzelnutzerbetrieb(stamm):
    umgebung = {"DLIVE_DATA_DIR": "C:/irgendwo/anders"}
    sitzung = sitzung_modul.sitzung_aufbauen(umgebung)
    assert not sitzung.mehrbenutzer and sitzung.benutzer.ist_admin
    assert umgebung["DLIVE_DATA_DIR"] == str(stamm.resolve())


def test_mit_konten_ist_ein_gueltiges_token_pflicht_und_bestimmt_den_datenordner(stamm):
    v = b.BenutzerVerwaltung()
    admin = v.ersteinrichtung("Erika", PW)
    lena = v.konto_anlegen(admin, "Lena", PW)
    token = v.sitzung_ausstellen(lena)
    v.close()

    for umgebung in ({}, {"DLIVE_SESSION_TOKEN": "erfunden"}):
        with pytest.raises(sitzung_modul.AnmeldungNoetig):
            sitzung_modul.sitzung_aufbauen(dict(umgebung))

    # Ein von außen untergeschobener Datenordner wird vom Token überstimmt.
    umgebung = {"DLIVE_SESSION_TOKEN": token, "DLIVE_DATA_DIR": str(admin.datenordner)}
    sitzung = sitzung_modul.sitzung_aufbauen(umgebung)
    assert sitzung.mehrbenutzer and sitzung.benutzer.name == "Lena" and not sitzung.darf(b.RECHT_NUTZER_VERWALTEN)
    assert umgebung["DLIVE_DATA_DIR"] == str(lena.datenordner)
    assert "DLIVE_SESSION_TOKEN" not in umgebung                                  # wird nicht an Kindprozesse vererbt
    with pytest.raises(sitzung_modul.AnmeldungNoetig):
        sitzung_modul.sitzung_aufbauen({"DLIVE_SESSION_TOKEN": token})           # Token ist verbraucht


# --------------------------------------------------------------------------- Nutzungszähler & Systemstatus
def test_nutzungszaehler_liefert_summen_und_speichert_keine_inhalte(stamm):
    tag = [date(2026, 11, 15)]
    zaehler = telemetrie.Nutzungszaehler(heute=lambda: tag[0])
    for nutzer, modul, mal in (("u1", "Todo", 3), ("u1", "Jarvis", 1), ("u2", "Todo", 2)):
        for _ in range(mal):
            zaehler.erfassen(nutzer, modul)
    zaehler.start_erfassen("u1")
    tag[0] = date(2026, 11, 10)
    zaehler.erfassen("u3", "Kalender")
    tag[0] = date(2026, 10, 1)
    zaehler.erfassen("u4", "Notizen")                                             # älter als 30 Tage
    tag[0] = date(2026, 11, 15)

    k = zaehler.kennzahlen(registriert=5)
    assert (k.registriert, k.aktiv_7_tage, k.aktiv_30_tage, k.starts_30_tage) == (5, 3, 3, 1)
    assert k.modul_aufrufe_30_tage == (("Todo", 5), ("Jarvis", 1), ("Kalender", 1))   # Summe, nicht je Konto
    assert k.aktive_tage_je_konto == {"u1": 1, "u2": 1, "u3": 1}
    assert k.aufrufe_je_tag[-1] == ("2026-11-15", 6) and len(k.aufrufe_je_tag) == 14

    spalten = {z[1] for z in sqlite3.connect(stamm / "System" / "dlive_system.db").execute("PRAGMA table_info(nutzung)")}
    assert spalten == {"tag", "benutzer_id", "modul", "aufrufe"}                  # keine Zeitstempel, keine Inhalte
    zaehler.konto_entfernen("u1")
    assert "u1" not in zaehler.kennzahlen(5).aktive_tage_je_konto
    zaehler.close()


def test_alte_zaehler_werden_beim_start_geloescht(stamm):
    tag = [date(2026, 1, 1)]
    alt = telemetrie.Nutzungszaehler(heute=lambda: tag[0])
    alt.erfassen("u1", "Todo")
    alt.close()
    tag[0] = date(2026, 11, 15)
    neu = telemetrie.Nutzungszaehler(heute=lambda: tag[0])
    assert neu._conn.execute("SELECT COUNT(*) FROM nutzung").fetchone()[0] == 0
    neu.close()


def test_systemstatus_und_hilfsfunktionen(stamm):
    status = telemetrie.systemstatus()
    assert status.cpu_kerne >= 1 and status.platte_gesamt_gb > 0 and status.python and status.version
    assert status.ram_gesamt_mb is None or status.ram_gesamt_mb > 100
    assert status.datenstamm == str(stamm.resolve()) and status.portabel is False

    ordner = stamm / "x"
    (ordner / "Backups").mkdir(parents=True)
    (ordner / "a.bin").write_bytes(b"0" * 2 ** 20)
    (ordner / "Backups" / "b.bin").write_bytes(b"0" * 2 ** 20)
    assert telemetrie.ordnergroesse_mb(ordner) == 2.0 and telemetrie.ordnergroesse_mb(ordner, ausser=("Backups",)) == 1.0
    assert telemetrie.ordnergroesse_mb(stamm / "gibt-es-nicht") == 0.0

    jetzt = datetime(2026, 11, 15, 12, 0)
    zeilen = ["2026-11-15 11:00:00 ERROR   x: a", "2026-11-15 10:00:00 WARNING x: b", "2026-11-13 10:00:00 ERROR   x: alt",
              "kaputte zeile", "2026-11-15 09:00:00 INFO    x: ok"]
    assert telemetrie.fehler_im_protokoll(zeilen, jetzt=jetzt) == (1, 1)


# --------------------------------------------------------------------------- E41: Besitzer und Verwaltungsrechte
def test_neue_konten_bekommen_nie_verwaltungsrechte(verwaltung, admin):
    with pytest.raises(b.BenutzerFehler, match="keine Verwaltungsrechte"):
        verwaltung.konto_anlegen(admin, "Chef", PW, "admin")
    assert verwaltung.anzahl() == 1 and b.ROLLEN_BEIM_ANLEGEN == ("standard", "eingeschraenkt")


def test_verwaltungsrecht_nur_vom_besitzer_mit_passwort(verwaltung, admin):
    lena = verwaltung.konto_anlegen(admin, "Lena", PW)
    tim = verwaltung.konto_anlegen(admin, "Tim", PW)
    with pytest.raises(b.BenutzerFehler, match="Passwort des Besitzers"):
        verwaltung.rolle_setzen(admin, lena.id, "admin")                           # ohne Passwort
    with pytest.raises(b.BenutzerFehler, match="Passwort des Besitzers"):
        verwaltung.rolle_setzen(admin, lena.id, "admin", besitzer_passwort=PW2)    # falsches Passwort
    assert verwaltung.holen(lena.id).rolle == "standard"
    verwaltung.rolle_setzen(admin, lena.id, "admin", besitzer_passwort=PW)
    lena = verwaltung.holen(lena.id)
    assert lena.ist_admin and not lena.ist_besitzer and lena.rollen_titel == "Mitverwaltung (alle Rechte)"
    with pytest.raises(PermissionError, match="nur der Besitzer"):                 # Mitverwaltung darf nicht befördern
        verwaltung.rolle_setzen(lena, tim.id, "admin", besitzer_passwort=PW)
    assert verwaltung.holen(tim.id).rolle == "standard"
    aktionen = [e["aktion"] for e in verwaltung.audit_lesen(admin)]
    assert "verwaltungsrecht_vergeben" in aktionen                             # nachvollziehbar im Audit


def test_besitzer_behaelt_seine_rolle(verwaltung, admin):
    lena = verwaltung.konto_anlegen(admin, "Lena", PW)
    verwaltung.rolle_setzen(admin, lena.id, "admin", besitzer_passwort=PW)
    lena = verwaltung.holen(lena.id)
    for rolle in ("standard", "eingeschraenkt"):
        with pytest.raises(b.BenutzerFehler, match="Besitzer behält"):
            verwaltung.rolle_setzen(lena, admin.id, rolle)
    assert verwaltung.holen(admin.id).ist_besitzer


def test_kein_standardkonto_und_kein_standardpasswort(verwaltung):
    assert not verwaltung.hat_konten() and verwaltung.namen() == []
    for name, passwort in (("admin", "admin"), ("Administrator", "admin"), ("admin", "passwort"), ("root", "root")):
        with pytest.raises(b.AnmeldungFehlgeschlagen):
            verwaltung.anmelden(name, passwort)
