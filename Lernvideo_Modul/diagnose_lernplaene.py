"""
EINMALIGES Diagnose-Werkzeug - KEIN Teil der App, verändert/löscht NICHTS.

Liest Daten/Lernplan_Ordner/*.json (deine echten Lernpläne) und zeigt:

1. ID-KOLLISIONEN: mehrere Dateien mit exakt derselben "id" - das ist der
   ursprünglich gemeldete Fehler (mehrere Lernpläne teilen sich eine
   Videos-Datei).
2. NAMENS-DUPLIKATE: mehrere Dateien mit demselben Lernplan-Namen, aber
   UNTERSCHIEDLICHEN IDs - ein bekannter möglicher Nebeneffekt des
   Selbstheilungs-Fixes (siehe LIESMICH.md): weil die bestehende
   Speicherlogik die alte Datei über die ID sucht, die zum Speicherzeit-
   punkt aber schon die NEUE ist, kann dabei eine zusätzliche
   "Name (2).json" statt eines Updates entstehen.

Einfach ausführen (im selben Ordner wie "DLive bis zum Ende.py"):

    python diagnose_lernplaene.py
"""
import json
from pathlib import Path

BASIS_PFAD = Path(__file__).parent
LERNPLAN_ORDNER = BASIS_PFAD / "Daten" / "Lernplan_Ordner"
VIDEO_ORDNER = LERNPLAN_ORDNER / "Videos"


def main():
    if not LERNPLAN_ORDNER.exists():
        print(f"Ordner nicht gefunden: {LERNPLAN_ORDNER}")
        print("Bitte dieses Skript im selben Ordner wie 'DLive bis zum Ende.py' ausführen.")
        return

    plaene = []
    for datei in sorted(LERNPLAN_ORDNER.glob("*.json")):
        try:
            with datei.open("r", encoding="utf-8") as f:
                daten = json.load(f)
        except (json.JSONDecodeError, OSError) as fehler:
            print(f"⚠  Konnte nicht gelesen werden: {datei.name} ({fehler})")
            continue
        plaene.append({"datei": datei, "id": daten.get("id"), "name": daten.get("lernplanname", "?")})

    print(f"{len(plaene)} Lernplan-Dateien gefunden in: {LERNPLAN_ORDNER}\n")

    # --- 1) ID-Kollisionen: mehrere Dateien mit identischer ID ---
    nach_id: dict = {}
    for p in plaene:
        nach_id.setdefault(p["id"], []).append(p)
    kollisionen = {pid: gruppe for pid, gruppe in nach_id.items() if len(gruppe) > 1}

    print("=" * 60)
    if kollisionen:
        print("🔴 ID-KOLLISIONEN (mehrere Lernpläne teilen sich dieselbe ID):\n")
        for pid, gruppe in kollisionen.items():
            print(f"  ID {pid!r} wird von {len(gruppe)} Dateien benutzt:")
            for p in gruppe:
                print(f"    - {p['datei'].name}  (Name: {p['name']})")
            print("    -> Diese Dateien teilen sich weiterhin eine Videos-Datei, bis")
            print("       jede davon einmal im 'YouTube-Videos'-Tab geöffnet wurde")
            print("       (das löst die Selbstheilung pro Karte aus).")
            print()
    else:
        print("✅ Keine doppelt vergebenen IDs zwischen verschiedenen Dateien gefunden.\n")

    # --- 2) Namens-Duplikate: gleicher Name, unterschiedliche IDs ---
    nach_name: dict = {}
    for p in plaene:
        nach_name.setdefault(p["name"], []).append(p)
    namensduplikate = {
        name: gruppe for name, gruppe in nach_name.items()
        if len(gruppe) > 1 and len({p["id"] for p in gruppe}) > 1
    }

    print("=" * 60)
    if namensduplikate:
        print("🟡 MÖGLICHE DUPLIKATE (gleicher Name, unterschiedliche IDs):\n")
        for name, gruppe in namensduplikate.items():
            print(f"  Name {name!r}:")
            for p in gruppe:
                video_datei = VIDEO_ORDNER / f"{p['id']}.json"
                anzahl_videos = 0
                if video_datei.exists():
                    try:
                        with video_datei.open("r", encoding="utf-8") as f:
                            anzahl_videos = len(json.load(f).get("videos", []))
                    except (json.JSONDecodeError, OSError):
                        pass
                print(f"    - {p['datei'].name}  (ID: {p['id']}, {anzahl_videos} Video(s))")
            print("    -> vermutlich ein Nebeneffekt der Selbstheilung. Meist ist der")
            print("       Eintrag mit 0 Videos/wenig Inhalt der überflüssige - den")
            print("       anderen behalten, den leereren manuell löschen.")
            print()
    else:
        print("✅ Keine Namens-Duplikate mit unterschiedlichen IDs gefunden.\n")

    print("=" * 60)
    if not kollisionen and not namensduplikate:
        print("Alles unauffällig - keine weitere Aktion nötig.")


if __name__ == "__main__":
    main()
