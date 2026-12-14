"""E39 (12.12.2026): große Offline-Videos – Backup, Wiederherstellung und Import zuverlässig und speichersparend.

Gemessen mit einer echten 2,25-GiB-Datei (Protokoll: AI_HANDOFF.md §9.21): vorher lehnte die Prüfung jedes Archiv
über 2 GiB als „entpackt zu groß“ ab – ein selbst angelegtes Backup mit Videos ließ sich nie zurückspielen; Videos
wurden sinnlos gepackt (≈ 60 s statt ≈ 5 s). Diese Tests kommen ohne Gigabyte-Dateien aus.
"""
from __future__ import annotations

import shutil
import zipfile
from collections import namedtuple

import pytest

from src.application.services import backup_service as bs

Belegung = namedtuple("Belegung", "total used free")


def _daten(tmp_path):
    daten, backups = tmp_path / "Daten", tmp_path / "Daten" / "Backups"
    (daten / "Lernplan_Ordner" / "Videos" / "Dateien").mkdir(parents=True)
    (daten / "Lernplan_Ordner" / "Videos" / "Dateien" / "film.mp4").write_bytes(b"\x00\x01video" * 1000)
    (daten / "notiz.json").write_text('{"titel": "Text komprimiert gut"}' * 200, encoding="utf-8")
    return daten, backups


def test_videos_werden_nur_gespeichert_text_gepackt(tmp_path):
    daten, backups = _daten(tmp_path)
    archiv = bs.backup_erstellen(daten, backups)
    with zipfile.ZipFile(archiv) as z:
        assert z.getinfo("Lernplan_Ordner/Videos/Dateien/film.mp4").compress_type == zipfile.ZIP_STORED
        assert z.getinfo("notiz.json").compress_type == zipfile.ZIP_DEFLATED
    assert bs.backup_pruefen(archiv) == 2


def test_grosse_echte_daten_ja_zip_bombe_nein(tmp_path):
    assert not bs._zu_stark_gepackt(3 * 1024 ** 3, 3 * 1024 ** 3)          # 3 GiB Video, gespeichert → in Ordnung
    assert not bs._zu_stark_gepackt(40 * 1024 ** 2, 10)                     # klein: Verhältnis egal
    bombe = tmp_path / "bombe.zip"
    with zipfile.ZipFile(bombe, "w", zipfile.ZIP_DEFLATED) as z, z.open("nullen.bin", "w") as datei:
        block = bytes(1024 * 1024)
        for _ in range(100):                                                 # 100 MiB Nullen → ≈ 100 KiB gepackt
            datei.write(block)
    assert bombe.stat().st_size < 1024 ** 2
    with pytest.raises(bs.BackupFehler, match="ungewöhnlich stark gepackt"):
        bs.backup_pruefen(bombe)


def test_zu_wenig_platz_wird_vorher_erkannt(tmp_path, monkeypatch):
    daten, backups = _daten(tmp_path)
    archiv = bs.backup_erstellen(daten, backups)
    vorher = sorted(p.relative_to(daten).as_posix() for p in daten.rglob("*") if p.is_file())
    monkeypatch.setattr(shutil, "disk_usage", lambda _ort: Belegung(10 ** 12, 10 ** 12, 1024))
    with pytest.raises(bs.BackupFehler, match="Nicht genug freier Speicher für das Backup"):
        bs.backup_erstellen(daten, backups)
    with pytest.raises(bs.BackupFehler, match="Nicht genug freier Speicher für die Wiederherstellung"):
        bs.backup_wiederherstellen(archiv, daten, backups)
    nachher = sorted(p.relative_to(daten).as_posix() for p in daten.rglob("*") if p.is_file())
    assert nachher == vorher and not list(backups.glob("*.tmp"))             # nichts verändert, nichts liegen geblieben


def test_video_import_prueft_platz_und_laesst_keine_halbe_kopie(tmp_path, monkeypatch):
    from config import settings
    from Lernvideo_Modul import video_store as vs
    monkeypatch.setattr(settings, "DATA_PFAD", tmp_path / "Daten")
    monkeypatch.setattr(vs, "_ALTER_VIDEO_ORDNER", tmp_path / "alt")
    quelle = tmp_path / "eigen.mp4"
    quelle.write_bytes(b"video" * 10_000)
    daten = vs.LernplanVideoDaten(learning_plan_id="plan-1")
    echte_belegung = shutil.disk_usage
    monkeypatch.setattr(shutil, "disk_usage", lambda _ort: Belegung(10 ** 12, 10 ** 12, 1024))
    with pytest.raises(OSError, match="Nicht genug freier Speicher"):
        vs.lokale_datei_hinzufuegen(daten, quelle)
    monkeypatch.setattr(shutil, "disk_usage", echte_belegung)

    def stick_voll(_quelle, ziel):
        with open(ziel, "wb") as datei:
            datei.write(b"halb")
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(shutil, "copyfile", stick_voll)
    with pytest.raises(OSError, match="No space left"):
        vs.lokale_datei_hinzufuegen(daten, quelle)
    ordner = tmp_path / "Daten" / "Lernplan_Ordner" / "Videos"
    assert not list(ordner.rglob("*.tmp")) and not daten.videos                 # keine halbe Kopie, kein Eintrag
