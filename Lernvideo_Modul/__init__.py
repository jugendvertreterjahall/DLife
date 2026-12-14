"""
Lernvideo_Modul - YouTube-Lernplan-Import für den DLive-Lernplaner.

Öffentliche Bausteine:

- youtube_parser:   deterministische YouTube-URL-Erkennung (kein KI-Aufruf)
- youtube_metadata: Titel/Kanal/Thumbnail über YouTube-oEmbed (kein API-Key)
- dokument_import:  TXT/MD/PDF/DOCX einlesen + in Abschnitte/Videos zerlegen
- video_store:      Datenmodell (LernVideo, LernVideoAbschnitt) + JSON-Persistenz
- import_vorschau:  Vorschau bauen (inkl. Duplikat-Kennzeichnung) + übernehmen
"""
