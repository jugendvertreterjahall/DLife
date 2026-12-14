"""Tests für Pfade, Logging-Filter, Passwort-Hashing und Geheimnisspeicher."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

import pytest

from src.core import paths
from src.core.logging_setup import GeheimnisFilter, redigiere
from src.infrastructure.security import passwords
from src.infrastructure.security.secret_store import SecretStore, SitzungsBackend


# --------------------------------------------------------------------------- Pfade
def test_nutzerordner_folgt_umgebungsvariable(tmp_path, monkeypatch):
    monkeypatch.setenv("DLIVE_BASE_DIR", str(tmp_path / "stamm"))
    monkeypatch.setenv("DLIVE_DATA_DIR", str(tmp_path / "stamm" / "Benutzer" / "u1"))
    assert paths.base_data_dir() == (tmp_path / "stamm").resolve()
    assert paths.user_data_dir() == (tmp_path / "stamm" / "Benutzer" / "u1").resolve()
    assert paths.system_dir().is_dir() and paths.system_dir().parent == paths.base_data_dir()


def test_primaernutzer_behaelt_altbestand_weitere_nutzer_eigenen_ordner(tmp_path, monkeypatch):
    monkeypatch.setenv("DLIVE_BASE_DIR", str(tmp_path))
    assert paths.data_dir_for_user("abc", is_primary=True) == tmp_path.resolve()
    assert paths.data_dir_for_user("abc", is_primary=False) == tmp_path.resolve() / "Benutzer" / "abc"


@pytest.mark.parametrize("boese", ["../x", "a/b", "a\\b", "", "c:"])
def test_nutzer_id_kann_nicht_aus_dem_datenstamm_ausbrechen(boese, tmp_path, monkeypatch):
    monkeypatch.setenv("DLIVE_BASE_DIR", str(tmp_path))
    with pytest.raises(ValueError):
        paths.data_dir_for_user(boese, is_primary=False)


def test_geschuetzte_ordner_nur_im_datenstamm(tmp_path, monkeypatch):
    monkeypatch.setenv("DLIVE_BASE_DIR", str(tmp_path))
    assert paths.ist_geschuetzter_stammeintrag(tmp_path / "System", tmp_path)
    assert paths.ist_geschuetzter_stammeintrag(tmp_path / "Benutzer", tmp_path)
    assert not paths.ist_geschuetzter_stammeintrag(tmp_path / "ToDo_Ordner", tmp_path)
    nutzerordner = tmp_path / "Benutzer" / "u1"
    assert not paths.ist_geschuetzter_stammeintrag(nutzerordner / "System", nutzerordner)


# --------------------------------------------------------------------------- Logging
@pytest.mark.parametrize("zeile, geheim", [
    ("Fehler bei sk-abcdefghijklmnop1234567890", "sk-abcdefghijklmnop1234567890"),
    ("Key sk-ant-api03-nicht-echt-ABCDEFGH", "sk-ant-api03-nicht-echt-ABCDEFGH"),
    ("Authorization: Bearer abcDEF1234567890.xyz", "abcDEF1234567890.xyz"),
    ("url?access_token=GEHEIMESTOKEN123&x=1", "GEHEIMESTOKEN123"),
    ('{"password": "superGeheim99"}', "superGeheim99"),
    ("client_secret=abc~DEF.123456", "abc~DEF.123456"),
    ("jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdEFGH", "eyJzdWIiOiIxMjM0NTY3ODkwIn0"),
])
def test_zugangsdaten_werden_aus_logzeilen_entfernt(zeile, geheim):
    ergebnis = redigiere(zeile)
    assert geheim not in ergebnis
    assert "<geheim>" in ergebnis


def test_harmlose_zeilen_bleiben_unveraendert():
    zeile = "ToDo 'Einkaufen' angelegt (ID 42) in 0.3 s"
    assert redigiere(zeile) == zeile


def test_filter_redigiert_auch_formatargumente_und_exceptions():
    record = logging.LogRecord("x", logging.ERROR, __file__, 1, "Token %s abgelehnt", ("sk-abcdefghijklmnop1234",), None)
    try:
        raise RuntimeError("401 für Bearer abcdefghijklmnop1234")
    except RuntimeError:
        import sys
        record.exc_info = sys.exc_info()
    assert GeheimnisFilter().filter(record) is True
    ausgabe = logging.Formatter("%(message)s").format(record)
    assert "sk-abcdefghijklmnop1234" not in ausgabe
    assert "abcdefghijklmnop1234" not in ausgabe
    assert "RuntimeError" in ausgabe


# --------------------------------------------------------------------------- Passwörter
def test_hash_ist_gesalzen_und_verifizierbar():
    eins = passwords.passwort_hashen("Ein-gutes-Passwort-7")
    zwei = passwords.passwort_hashen("Ein-gutes-Passwort-7")
    assert eins != zwei and "Ein-gutes-Passwort-7" not in eins
    assert eins.startswith("scrypt$")
    assert passwords.passwort_verifizieren("Ein-gutes-Passwort-7", eins)
    assert not passwords.passwort_verifizieren("Ein-gutes-Passwort-8", eins)
    assert not passwords.braucht_neuen_hash(eins)


@pytest.mark.parametrize("kaputt", ["", "klartext", "scrypt$1$2", "md5$1$1$1$YQ==$YQ==", "scrypt$x$8$1$YQ==$YQ=="])
def test_ungueltige_hashes_ergeben_false_statt_absturz(kaputt):
    assert passwords.passwort_verifizieren("egal", kaputt) is False


@pytest.mark.parametrize("schwach, name", [
    ("kurz", ""), ("aaaaaaaaaaaa", ""), ("1234567890", ""), ("erika-ist-toll", "Erika"), ("x" * 300, ""),
])
def test_schwache_passwoerter_werden_abgelehnt(schwach, name):
    with pytest.raises(passwords.PasswortRegelFehler):
        passwords.passwort_pruefen(schwach, name)


def test_brauchbares_passwort_wird_akzeptiert():
    passwords.passwort_pruefen("Sommer-Regen-42-Blau", "erika")


# --------------------------------------------------------------------------- Geheimnisse
def test_sitzungsbackend_speichert_nichts_auf_der_platte(tmp_path):
    store = SecretStore(tmp_path, backend=SitzungsBackend())
    store.set("openai", "geheim-123")
    assert store.get("openai") == "geheim-123" and store.has("openai")
    assert store.dauerhaft is False
    assert list(tmp_path.iterdir()) == []
    store.set("openai", "")
    assert not store.has("openai")


def test_leerer_schluesselname_wird_abgelehnt(tmp_path):
    with pytest.raises(ValueError):
        SecretStore(tmp_path, backend=SitzungsBackend()).set("  ", "x")


@pytest.mark.skipif(os.name != "nt", reason="DPAPI gibt es nur unter Windows")
def test_dpapi_datei_enthaelt_keinen_klartext_und_ueberlebt_neustart(tmp_path):
    store = SecretStore(tmp_path)
    store.set("microsoft/refresh", "sehr-geheimer-refresh-token")
    store.set("ki/anthropic", "noch-ein-geheimnis")
    inhalt = (tmp_path / SecretStore.DATEINAME).read_text(encoding="utf-8")
    assert "sehr-geheimer-refresh-token" not in inhalt and "noch-ein-geheimnis" not in inhalt
    assert json.loads(inhalt)["version"] == 1
    assert store.dauerhaft is True

    neu = SecretStore(tmp_path)
    assert neu.get("microsoft/refresh") == "sehr-geheimer-refresh-token"
    neu.delete("microsoft/refresh")
    assert SecretStore(tmp_path).get("microsoft/refresh") == ""
    assert SecretStore(tmp_path).get("ki/anthropic") == "noch-ein-geheimnis"


@pytest.mark.skipif(os.name != "nt", reason="DPAPI gibt es nur unter Windows")
def test_fremder_oder_beschaedigter_eintrag_ist_nicht_lesbar_aber_kein_absturz(tmp_path):
    (tmp_path / SecretStore.DATEINAME).write_text(
        json.dumps({"version": 1, "eintraege": {"k": "bm90LWRwYXBp"}}), encoding="utf-8"
    )
    assert SecretStore(tmp_path).get("k") == ""


@pytest.mark.skipif(os.name != "nt", reason="DPAPI gibt es nur unter Windows")
def test_keymanager_liest_gute_schluessel_trotz_eines_defekten(tmp_path):
    from KI_Module.key_manager import KeyManager

    manager = KeyManager(tmp_path)
    manager.set_key("OpenAI", "gut-1")
    datei = tmp_path / "api_keys.json"
    payload = json.loads(datei.read_text(encoding="utf-8"))
    payload["keys"]["Kaputt"] = "bm90LWRwYXBp"
    datei.write_text(json.dumps(payload), encoding="utf-8")

    neu = KeyManager(tmp_path)
    assert neu.get_key("OpenAI") == "gut-1"
    assert neu.get_key("Kaputt") == ""
    assert neu.dauerhaft is True
