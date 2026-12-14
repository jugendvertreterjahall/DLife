"""Diagnose: warum findet DLive die Mail-Zugangsdaten nicht?

Einfach ausführen (mit derselben Python-Umgebung wie DLive, also z.B.
über die venv): python mail_env_check.py

Muss im selben Ordner liegen wie das DLive-Hauptprogramm (und damit auch
neben der .env-Datei).

Die Ausgabe zeigt bewusst KEINE Werte: Ein Diagnoseprotokoll wird gern kopiert
und weitergegeben, und die .env enthält das Mailpasswort. Angezeigt werden nur
die Schlüsselnamen, ob ein Wert vorhanden ist und wie lang er ist.
"""
import sys
from pathlib import Path

BASIS_PFAD = Path(__file__).parent
sys.path.insert(0, str(BASIS_PFAD))

env_pfad = BASIS_PFAD / ".env"

print(f"Suche .env unter: {env_pfad}")
print(f"Existiert diese Datei? {env_pfad.exists()}")

if env_pfad.exists():
    roh_bytes = env_pfad.read_bytes()
    print(f"\nDateigroesse: {len(roh_bytes)} Bytes")
    if roh_bytes.startswith(b"\xef\xbb\xbf"):
        print(">>> BOM (Byte-Order-Mark) am Dateianfang gefunden. DLive kommt damit zurecht.")
    else:
        print(">>> Kein BOM am Dateianfang.")

    print("\n--- Zeilen der Datei (Werte ausgeblendet) ---")
    for nummer, zeile in enumerate(roh_bytes.decode("utf-8-sig", errors="replace").splitlines(), start=1):
        text = zeile.strip()
        if not text:
            print(f"{nummer:>3}: (leer)")
        elif text.startswith("#"):
            print(f"{nummer:>3}: (Kommentar)")
        elif "=" not in text:
            print(f"{nummer:>3}: (kein KEY=WERT – diese Zeile wird ignoriert)")
        else:
            schluessel, wert = text.split("=", 1)
            wert = wert.strip().strip('"').strip("'")
            hinweis = "Leerzeichen im Schlüsselnamen! " if schluessel != schluessel.strip() else ""
            print(f"{nummer:>3}: {schluessel.strip()} = <{len(wert)} Zeichen>" + (f"  {hinweis}" if hinweis else ""))

print("\n--- Was mail.config daraus macht ---")
from mail.config import lade_mail_config  # noqa: E402

config = lade_mail_config(basis_pfad=BASIS_PFAD)
print(f"Adresse vorhanden: {'ja' if config.adresse else 'NEIN'}")
print(f"Passwort vorhanden: {'ja (' + str(len(config.passwort)) + ' Zeichen)' if config.passwort else 'NEIN'}")
print(f"IMAP-Server: {config.imap_host}:{config.imap_port}")
print(f"ist_konfiguriert: {config.ist_konfiguriert}")
