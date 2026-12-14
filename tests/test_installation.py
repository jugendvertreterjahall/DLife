"""E41 – Windows-Installation: installieren, aktualisieren (Daten bleiben), deinstallieren (Daten nur auf Wunsch),
Umzug aus der tragbaren Fassung (nur mit geprüfter Sicherung, Quelle unverändert), Pfade je Fassung.
Alles in Wegwerf-Ordnern; Verknüpfungen und Registry werden durch Attrappen ersetzt (kein Eingriff ins System)."""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from src.core import paths
from src.installation import installation as inst


def _paket(wurzel: Path, version: str = "0.9.0") -> Path:
    paket = wurzel / "paket"
    for datei, inhalt in (("python/pythonw.exe", "exe"), ("python/python.exe", "exe"), ("python/Lib/os.py", "os"),
                          ("programm/launcher.py", "start"), ("programm/src/core/version.py", f'__version__ = "{version}"'),
                          ("programm/src/installation/deinstallieren.py", "x"), ("DLife.exe", "exe"),
                          ("LIZENZEN/Python-LICENSE.txt", "lizenz"), ("LIESMICH.txt", "lies mich"),
                          ("Daten/geheim.json", "darf nicht mit"), (".dlife_paket", "{}")):
        (paket / datei).parent.mkdir(parents=True, exist_ok=True)
        (paket / datei).write_text(inhalt, encoding="utf-8")
    return paket


class _Verknuepfungen:
    def __init__(self):
        self.angelegt: list[tuple] = []

    def __call__(self, lnk, ziel, argumente, arbeitsordner, symbol, beschreibung):
        lnk.parent.mkdir(parents=True, exist_ok=True)
        lnk.write_text(json.dumps({"ziel": str(ziel), "argumente": argumente, "symbol": str(symbol)}), encoding="utf-8")
        self.angelegt.append((lnk.name, Path(ziel).name, Path(symbol).name))


@pytest.fixture
def umgebung(tmp_path):
    ziel = inst.test_zielorte(tmp_path / "Benutzer")
    registry = inst.ProtokollRegistrierung(tmp_path / "registry.json")
    return _paket(tmp_path), ziel, registry, _Verknuepfungen()


def test_installation_trennt_programm_daten_und_sicherungen(umgebung):
    quelle, ziel, registry, lnk = umgebung
    stand = []
    bericht = inst.installieren(quelle, ziel, inst.Optionen(), verknuepfung=lnk, registrierung=registry,
                                fortschritt=lambda n, g, d: stand.append((n, g)))
    assert (ziel.programm / "DLife.exe").is_file() and (ziel.programm / "programm" / "launcher.py").is_file()
    assert not (ziel.programm / "Daten").exists() and not (ziel.programm / ".dlife_paket").exists()
    assert ziel.daten.is_dir() and ziel.sicherungen.is_dir() and not any(ziel.daten.iterdir())
    marke = json.loads((ziel.programm / inst.MARKE).read_text(encoding="utf-8"))
    assert marke["version"] == "0.9.0" and marke["daten"] == str(ziel.daten)
    assert (ziel.programm / inst.DIAGNOSE_DATEI).read_bytes().count(b"\r\n") > 5          # Windows-Zeilenenden
    namen = {name for name, *_ in lnk.angelegt}
    assert namen == {"DLife.lnk", "DLife (mit Fehlerausgabe).lnk", "DLife deinstallieren.lnk"}
    assert all(symbol == "DLife.exe" for *_, symbol in lnk.angelegt)                       # DLife-Symbol überall
    assert (ziel.desktop / "DLife.lnk").is_file() and (ziel.startmenue / "DLife.lnk").is_file()
    eintrag = json.loads((registry.datei).read_text(encoding="utf-8"))
    assert eintrag["DisplayName"] == "DLife" and "deinstallieren.py" in eintrag["UninstallString"]
    assert bericht.dateien == stand[-1][0] == stand[-1][1] and not bericht.aktualisiert_von


def test_ohne_desktop_verknuepfung(umgebung):
    quelle, ziel, registry, lnk = umgebung
    inst.installieren(quelle, ziel, inst.Optionen(desktop_verknuepfung=False), verknuepfung=lnk, registrierung=registry)
    assert not (ziel.desktop / "DLife.lnk").exists() and (ziel.startmenue / "DLife.lnk").exists()


def test_update_ersetzt_nur_das_programm(umgebung, tmp_path):
    quelle, ziel, registry, lnk = umgebung
    inst.installieren(quelle, ziel, inst.Optionen(), verknuepfung=lnk, registrierung=registry)
    (ziel.daten / "Notizen_Ordner").mkdir()
    (ziel.daten / "Notizen_Ordner" / "wichtig.json").write_text("meine Notiz", encoding="utf-8")
    (ziel.sicherungen / "DLive_Backup_alt.zip").write_bytes(b"PK")
    (ziel.programm / "programm" / "veraltet.py").write_text("weg", encoding="utf-8")
    neu = _paket(tmp_path / "neu", version="0.10.0")
    bericht = inst.installieren(neu, ziel, inst.Optionen(), verknuepfung=lnk, registrierung=registry)
    assert bericht.aktualisiert_von == "0.9.0"
    assert (ziel.daten / "Notizen_Ordner" / "wichtig.json").read_text(encoding="utf-8") == "meine Notiz"
    assert (ziel.sicherungen / "DLive_Backup_alt.zip").exists()
    assert not (ziel.programm / "programm" / "veraltet.py").exists()
    assert json.loads((ziel.programm / inst.MARKE).read_text(encoding="utf-8"))["version"] == "0.10.0"


def test_fremder_ordner_und_vermischte_ziele_werden_abgelehnt(umgebung, tmp_path):
    quelle, ziel, registry, lnk = umgebung
    ziel.programm.mkdir(parents=True)
    (ziel.programm / "urlaub.jpg").write_bytes(b"x")
    with pytest.raises(inst.InstallationsFehler, match="nicht leer"):
        inst.installieren(quelle, ziel, inst.Optionen(), verknuepfung=lnk, registrierung=registry)
    assert (ziel.programm / "urlaub.jpg").exists() and not registry.datei.exists()
    vermischt = inst.Zielorte(tmp_path / "A", tmp_path / "A" / "Daten", tmp_path / "S", tmp_path / "M", tmp_path / "D")
    with pytest.raises(inst.InstallationsFehler, match="getrennt"):
        inst.installieren(quelle, vermischt, inst.Optionen(), verknuepfung=lnk, registrierung=registry)


def test_unvollstaendiges_paket(tmp_path):
    with pytest.raises(inst.InstallationsFehler, match="unvollständig"):
        inst.paket_pruefen(tmp_path)


def test_deinstallation_behaelt_daten_und_sicherungen(umgebung):
    quelle, ziel, registry, lnk = umgebung
    inst.installieren(quelle, ziel, inst.Optionen(), verknuepfung=lnk, registrierung=registry)
    (ziel.daten / "todo.json").write_text("bleibt", encoding="utf-8")
    geloescht = []
    ergebnis = inst.deinstallieren(ziel.programm, registrierung=registry, ordner_loeschen=geloescht.append)
    assert geloescht == [ziel.programm] and not registry.datei.exists()
    assert not ziel.startmenue.exists() and not (ziel.desktop / "DLife.lnk").exists()
    assert (ziel.daten / "todo.json").read_text(encoding="utf-8") == "bleibt" and not ergebnis["daten_entfernt"]
    assert ziel.sicherungen.exists()


def test_deinstallation_mit_daten_loeschen_nur_auf_wunsch(umgebung):
    quelle, ziel, registry, lnk = umgebung
    inst.installieren(quelle, ziel, inst.Optionen(), verknuepfung=lnk, registrierung=registry)
    (ziel.daten / "todo.json").write_text("weg", encoding="utf-8")
    (ziel.sicherungen / "sicherung.zip").write_bytes(b"PK")
    ergebnis = inst.deinstallieren(ziel.programm, daten_loeschen=True, registrierung=registry,
                                   ordner_loeschen=lambda _p: None)
    assert ergebnis["daten_entfernt"] and not ziel.daten.exists()
    assert (ziel.sicherungen / "sicherung.zip").exists()                    # Sicherungen bleiben immer


def test_umzug_vom_stick_mit_gepruefter_sicherung(umgebung, tmp_path):
    _quelle, ziel, _registry, _lnk = umgebung
    stick = tmp_path / "Stick" / "DLife"
    (stick / "Daten" / "Notizen_Ordner").mkdir(parents=True)
    (stick / ".dlife_paket").write_text("{}", encoding="utf-8")
    (stick / "Daten" / "Notizen_Ordner" / "a.json").write_text("A", encoding="utf-8")
    (stick / "Daten" / "dlive_main.db").write_bytes(b"SQLite format 3\x00" + b"x" * 100)
    daten = inst.tragbare_daten_finden(stick)
    assert daten == stick / "Daten" and inst.tragbare_daten_finden(stick / "Daten") == daten
    protokoll = inst.tragbare_daten_uebernehmen(daten, ziel.daten, ziel.sicherungen)
    assert (ziel.daten / "Notizen_Ordner" / "a.json").read_text(encoding="utf-8") == "A"
    assert (stick / "Daten" / "Notizen_Ordner" / "a.json").exists()            # Quelle unverändert
    with zipfile.ZipFile(protokoll["sicherung"]) as archiv:
        assert archiv.testzip() is None and sorted(archiv.namelist()) == ["Notizen_Ordner/a.json", "dlive_main.db"]
    with pytest.raises(inst.InstallationsFehler, match="schon Daten"):        # nie überschreiben
        inst.tragbare_daten_uebernehmen(daten, ziel.daten, ziel.sicherungen)
    with pytest.raises(inst.InstallationsFehler, match="kein tragbares"):
        inst.tragbare_daten_finden(tmp_path)


def test_pfade_je_fassung(tmp_path, monkeypatch):
    """Die Markierung neben ``programm`` entscheidet: installiert → %LOCALAPPDATA%\\DLife, tragbar → ``Daten``."""
    huelle = tmp_path / "Programs" / "DLife"
    programm = huelle / "programm"
    programm.mkdir(parents=True)
    monkeypatch.setattr(paths, "app_root", lambda: programm)
    monkeypatch.delenv("DLIVE_BASE_DIR", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Lokal"))
    assert paths.installationsart() == "entwicklung" and paths.base_data_dir() == programm / "Daten"
    (huelle / paths.PAKET_MARKE).write_text("{}", encoding="utf-8")
    assert paths.installationsart() == "tragbar" and paths.base_data_dir() == huelle / "Daten"
    assert paths.sicherungs_ordner(huelle / "Daten") == huelle / "Daten" / "Backups"
    (huelle / paths.INSTALLATIONS_MARKE).write_text(json.dumps({"daten": str(tmp_path / "X" / "Daten"),
                                                                "sicherungen": str(tmp_path / "X" / "Sich")}),
                                                    encoding="utf-8")
    assert paths.installationsart() == "installiert" and paths.base_data_dir() == tmp_path / "X" / "Daten"
    assert paths.sicherungs_ordner(tmp_path / "X" / "Daten") == tmp_path / "X" / "Sich"
    assert paths.sicherungs_ordner(tmp_path / "X" / "Daten" / "Benutzer" / "abc") == tmp_path / "X" / "Sich" / "Benutzer" / "abc"
    (huelle / paths.INSTALLATIONS_MARKE).write_text("{}", encoding="utf-8")
    assert paths.base_data_dir() == tmp_path / "Lokal" / "DLife" / "Daten"
    monkeypatch.setenv("DLIVE_BASE_DIR", str(tmp_path / "Test"))           # Umgebung hat Vorrang (Tests, Starter)
    assert paths.base_data_dir() == (tmp_path / "Test").resolve()


def test_reste_einer_frueheren_installation_blockieren_nicht(umgebung, monkeypatch):
    """Abnahmetest B3: gesperrte, identische Reste (z. B. geladene Schriften) verhindern die Neuinstallation nicht;
    ein gesperrter Rest mit anderem Inhalt führt zu einer verständlichen Meldung."""
    quelle, ziel, registry, lnk = umgebung
    rest = ziel.programm / "python" / "Lib" / "os.py"
    rest.parent.mkdir(parents=True)
    rest.write_text("os", encoding="utf-8")                                   # identisch mit der Paketdatei
    assert inst.nur_dlife_reste(ziel.programm)
    echt = inst.shutil.copy2

    def gesperrt(q, z, *a, **k):
        if Path(z) == rest:
            raise PermissionError(32, "wird verwendet")
        return echt(q, z, *a, **k)

    monkeypatch.setattr(inst.shutil, "copy2", gesperrt)
    monkeypatch.setattr(inst.shutil, "rmtree", lambda *a, **k: None)          # Rest lässt sich nicht löschen
    inst.installieren(quelle, ziel, inst.Optionen(), verknuepfung=lnk, registrierung=registry)
    assert inst.bestehende_installation(ziel.programm) and rest.read_text(encoding="utf-8") == "os"
    (ziel.programm / inst.MARKE).unlink()
    rest.write_text("anders", encoding="utf-8")
    with pytest.raises(inst.InstallationsFehler, match="noch von einem anderen Programm"):
        inst.installieren(quelle, ziel, inst.Optionen(), verknuepfung=lnk, registrierung=registry)


def test_gesperrte_verknuepfung_bricht_die_deinstallation_nicht_ab(umgebung, monkeypatch):
    """Abnahmetest B2: die Startmenü-Verknüpfung, über die der Deinstaller gerade läuft, hält die Deinstallation nicht
    mehr auf – sie wird nach dem Beenden entfernt, alles andere sofort."""
    quelle, ziel, registry, lnk = umgebung
    inst.installieren(quelle, ziel, inst.Optionen(), verknuepfung=lnk, registrierung=registry)
    echt = inst.shutil.rmtree

    def gesperrt(pfad, *a, **k):
        if Path(pfad) == ziel.startmenue:
            raise PermissionError(32, "wird verwendet")
        return echt(pfad, *a, **k)

    monkeypatch.setattr(inst.shutil, "rmtree", gesperrt)
    monkeypatch.setattr(inst.time, "sleep", lambda _s: None)
    programm, spaeter = [], []
    ergebnis = inst.deinstallieren(ziel.programm, registrierung=registry, ordner_loeschen=programm.append,
                                   reste_spaeter_loeschen=lambda *p: spaeter.extend(p))
    assert programm == [ziel.programm] and not registry.datei.exists()
    assert not (ziel.desktop / "DLife.lnk").exists()
    assert spaeter == [ziel.startmenue] and ergebnis["spaeter"] == [str(ziel.startmenue)]


def test_deinstallation_entfernt_nur_die_markierte_demo(umgebung):
    """Abnahmetest B16: die erfundenen Demo-Daten verschwinden mit DLife, fremde Ordner und echte Daten bleiben."""
    quelle, ziel, registry, lnk = umgebung
    inst.installieren(quelle, ziel, inst.Optionen(), verknuepfung=lnk, registrierung=registry)
    demo, fremd = ziel.daten.parent / "Demo", ziel.daten.parent / "Eigenes"
    demo.mkdir()
    (demo / ".dlife_demo").write_text("{}", encoding="utf-8")
    fremd.mkdir()
    inst.deinstallieren(ziel.programm, registrierung=registry, ordner_loeschen=lambda _p: None)
    assert not demo.exists() and fremd.exists() and ziel.daten.exists()


def test_spaeter_loeschen_wartet_auf_das_ende_des_deinstallierers(monkeypatch, tmp_path):
    """Abnahmetest B3: der Programmordner wird erst nach dem Ende des Deinstallierers gelöscht (nicht nach 3 s)."""
    aufrufe = []
    monkeypatch.setattr(inst.subprocess, "Popen", lambda befehl, **k: aufrufe.append(befehl))
    inst._spaeter_loeschen(tmp_path / "Programm", tmp_path / "O'Brien", warten_auf=4242)
    befehl = aufrufe[0]
    assert befehl[0] == "powershell.exe" and "Wait-Process -Id 4242" in befehl[-1]
    assert str(tmp_path / "Programm") in befehl[-1] and "O''Brien" in befehl[-1]


def test_deinstaller_scheitert_nie_still(monkeypatch, tmp_path):
    """Abnahmetest B2: unerwartete Fehler erscheinen als Meldung und landen im Protokoll statt zu verschwinden."""
    from types import SimpleNamespace

    from src.installation import deinstallieren as dei
    meldungen = []
    monkeypatch.setattr(dei, "ausfuehren", lambda *a, **k: (_ for _ in ()).throw(OSError("Datei wird verwendet")))
    monkeypatch.setattr(dei.messagebox, "showerror", lambda titel, text, **k: meldungen.append(text))
    monkeypatch.setattr(dei.tempfile, "gettempdir", lambda: str(tmp_path))
    fenster = SimpleNamespace(daten_loeschen=SimpleNamespace(get=lambda: False), installation=tmp_path,
                              _registrierung=None, angaben={}, ergebnis={"status": "abgebrochen"})
    dei.Deinstallation._los(fenster)
    assert meldungen and "nicht vollständig" in meldungen[0] and "Datei wird verwendet" in meldungen[0]
    assert "Datei wird verwendet" in (tmp_path / "DLife-Deinstallation.log").read_text(encoding="utf-8")
    assert fenster.ergebnis["status"] == "abgebrochen"
