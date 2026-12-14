"""``DLife-Setup-<Version>.exe`` bauen (E41) – eine einzelne Installationsdatei für Windows 10/11 (64 Bit).

Ablauf: tragbares Paket wie für den USB-Stick bauen (``usb_bauen.bauen``, mit ``DLife.exe``) → Programmteile als ZIP
→ in ``DLife-Setup.exe`` einbetten → SHA-256-Prüfsumme daneben. Ohne Downloads; alles stammt aus der Projekt-.venv
und Windows selbst. Große KI-Modelle sind nie enthalten.

Aufruf:  .venv\\Scripts\\python.exe packaging\\installer_bauen.py <Ausgabeordner außerhalb des Projekts>
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

PACKAGING = Path(__file__).resolve().parent
if str(PACKAGING) not in sys.path:
    sys.path.insert(0, str(PACKAGING))

import usb_bauen
import windows_bauen

PAKET_TEILE = ("python", "programm", "LIZENZEN", "DLife.exe", "LIESMICH.txt")


def _sha256(datei: Path) -> str:
    pruef = hashlib.sha256()
    with open(datei, "rb") as strom:
        for block in iter(lambda: strom.read(1 << 20), b""):
            pruef.update(block)
    return pruef.hexdigest()


def bauen(ausgabe: Path) -> dict:
    ausgabe = Path(ausgabe).resolve()
    if ausgabe.is_relative_to(usb_bauen.PROJEKT):
        raise usb_bauen.PaketFehler("Der Ausgabeordner darf nicht im Projektordner liegen.")
    version = windows_bauen.version()
    ausgabe.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="dlife-bau-") as tmp:
        bericht = usb_bauen.bauen(Path(tmp))                       # baut <tmp>/DLife inkl. DLife.exe
        paket = Path(bericht["ziel"])
        zip_pfad = Path(tmp) / "dlife_paket.zip"
        anzahl = 0
        with zipfile.ZipFile(zip_pfad, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archiv:
            for teil in PAKET_TEILE:
                quelle = paket / teil
                dateien = [quelle] if quelle.is_file() else sorted(p for p in quelle.rglob("*") if p.is_file())
                for datei in dateien:
                    archiv.write(datei, datei.relative_to(paket).as_posix())
                    anzahl += 1
        setup = windows_bauen.setup_bauen(zip_pfad, ausgabe / f"DLife-Setup-{version}.exe")
        pruefsumme = _sha256(setup)
        (ausgabe / f"DLife-Setup-{version}.exe.sha256").write_text(f"{pruefsumme} *{setup.name}\n", encoding="ascii",
                                                                   newline="\n")   # prüfbar mit sha256sum -c
        ergebnis = {"setup": str(setup), "version": version, "groesse_mib": round(setup.stat().st_size / 1024 ** 2, 1),
                    "sha256": pruefsumme, "dateien_im_paket": anzahl, "paket_mib": bericht["gesamt_mib"],
                    "programmstand": json.loads((paket / usb_bauen.MARKE).read_text(encoding="utf-8"))["programmstand"],
                    "gebaut": datetime.now().replace(microsecond=0).isoformat()}
        if "--paket-behalten" in sys.argv:
            shutil.copytree(paket, ausgabe / "DLife-tragbar", dirs_exist_ok=True)
    (ausgabe / "bau_bericht.json").write_text(json.dumps(ergebnis, ensure_ascii=False, indent=1), encoding="utf-8")
    return ergebnis


if __name__ == "__main__":
    argumente = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(argumente) != 1:
        sys.exit(__doc__)
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        print(json.dumps(bauen(Path(argumente[0])), ensure_ascii=False, indent=1))
    except (usb_bauen.PaketFehler, windows_bauen.BauFehler) as fehler:
        sys.exit(f"Abgebrochen: {fehler}")
