"""DLive Knowledge Center – Kern ohne Oberfläche.

Schichten (von unten nach oben, jede kennt nur die darunter):

    markdown    Markdown lesen wie Obsidian (Frontmatter, Wikilinks, Tags) – reine Textfunktionen
    vault       Ordner mit Markdown-Dateien: sichere Pfade, lesen/schreiben/umbenennen
    versionen   Änderungsverlauf (Schnappschüsse)
    index       Suchindex über Vault UND klassische Notizen (SQLite FTS5) – abgeleitet, neu aufbaubar
    graph       Knoten, Kanten, Layout
    explorer    Dateiexplorer mit Schutzzonen und Papierkorb
    workspaces  Arbeitsbereiche als Sammlung von Verweisen (keine Kopien)
    dienst      Fassade je Nutzer für Oberfläche und Jarvis

Grundsatz der Datenhaltung: Jeder Inhalt liegt an genau EINEM Ort.
Klassische Notizen in SQLite, Wissensdokumente als Markdown-Dateien im Vault.
Alles andere (Index, Graph, Backlinks) wird daraus berechnet und darf jederzeit
gelöscht und neu aufgebaut werden.
"""
