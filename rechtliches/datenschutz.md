# Datenschutzhinweise für DLife

**ENTWURF – rechtlich zu prüfen.** Dieser Text beschreibt technisch, was DLife mit Daten macht. Er ersetzt keine
geprüfte Datenschutzerklärung. Vor einem kommerziellen Einsatz müssen Verantwortlicher, Rechtsgrundlagen und
Betroffenenrechte rechtlich geprüft und ergänzt werden – insbesondere für Nutzerinnen und Nutzer unter 16 Jahren.

Version 1.1-entwurf · Stand 13.12.2026

## 1. Grundsatz: Deine Daten bleiben bei dir

DLife speichert alles lokal: auf deinem Rechner (installierte Fassung, Ordner `%LOCALAPPDATA%\DLife`) bzw. auf
deinem Stick (tragbare Fassung, Ordner `Daten`). Es gibt kein Konto beim Anbieter, keine Werbung und keine
Übertragung von Nutzungsdaten an den Anbieter oder an Dritte.

## 2. Welche Daten DLife speichert

* **Deine Inhalte:** Aufgaben, Notizen, Termine, Lernpläne, Noten, Ziele, Fitness, Hobbys, Chats mit Jarvis.
* **Einstellungen:** z. B. Farbschema, gewähltes KI-Modell.
* **Lokale Zähler:** wie oft ein Bereich geöffnet wurde (ohne Inhalte, nur für die Anzeige unter „System &
  Diagnose“ auf diesem Rechner).
* **Protokolle:** technische Fehlermeldungen; Zugangsdaten werden vor dem Schreiben herausgefiltert.
* **Bestätigungen:** wann du welche Version dieser Texte bestätigt hast.

## 3. Zugangsdaten und Passwörter

Zugangsdaten (z. B. für beste.schule, E-Mail, Microsoft, KI-Schlüssel) speichert DLife mit dem Windows-Datenschutz
(DPAPI) – sie sind an deinen Rechner und dein Windows-Konto gebunden. Der Passwort-Tresor ist mit deinem
Hauptpasswort verschlüsselt (moderne Schlüsselableitung, AES-256-GCM).

## 4. Optionale Verbindungen – nur wenn du sie einrichtest

| Verbindung | Wann | Welche Daten gehen wohin |
|---|---|---|
| beste.schule | nach Eingabe deines Tokens | Abruf deiner Noten, deines Stundenplans und Profils von beste.schule |
| E-Mail (IMAP/SMTP) | nach Eingabe deiner Zugangsdaten | Verbindung zu deinem Mailanbieter; gesendet wird nur auf deinen Klick |
| Microsoft (Outlook/Teams) | nach deiner Anmeldung | Abruf über die Microsoft-Schnittstelle mit deiner Zustimmung |
| Lokale KI (Ollama) | wenn installiert | bleibt auf diesem Rechner; Modelle werden nur auf deinen Wunsch geladen (Ollama-Modellverzeichnis) |
| Cloud-KI | nur mit deinem Schlüssel und deiner Freigabe | deine Anfrage geht an den gewählten Anbieter |
| Video-Import | wenn du ein Video hinzufügst | Abruf öffentlicher Video-Informationen |

## 5. Kontakt zum Anbieter und Nachweis der Zustimmung

Deine Bestätigung dieser Texte bleibt auf deinem Rechner; du kannst sie jederzeit als Datei speichern. DLife sendet
sie nicht von selbst. Fragen, Probleme und Vorschläge meldest du über die GitHub-Issues des Projekts (Link unter
„Hilfe & Support“). Dafür brauchst du ein GitHub-Konto; es gelten die Datenschutzbestimmungen von GitHub. Beiträge
dort sind **öffentlich** – teile keine Passwörter, Zugangsdaten oder privaten Inhalte.

## 6. Deine Möglichkeiten

* **Auskunft/Export:** Alle Daten liegen in deinem Datenordner; „Backup“ erstellt eine vollständige Kopie.
* **Löschen:** „Alle Daten löschen“ in den Einstellungen bzw. „Auch meine Daten löschen“ beim Deinstallieren.
* **Verbindungen trennen:** jederzeit unter „Einrichtung“ bzw. im jeweiligen Bereich.

## 7. Minderjährige

**Rechtlich zu prüfen.** Bist du jünger als 16 Jahre, nutze DLife bitte nur mit Zustimmung einer
erziehungsberechtigten Person – besonders bevor du Konten wie E-Mail oder Microsoft verbindest.

## 8. Verantwortlicher und Kontakt

Verantwortlich für DLife ist der Entwickler NiklasK. (GitHub: github.com/jugendvertreterjahall); vollständige Angaben
folgen vor einer kommerziellen Veröffentlichung. Fragen zum Datenschutz: über „Hilfe & Support“. Du hast außerdem das
Recht, dich bei einer Datenschutz-Aufsichtsbehörde zu beschweren.
