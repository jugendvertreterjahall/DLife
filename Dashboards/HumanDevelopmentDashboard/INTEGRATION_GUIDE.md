# Human Development Dashboard — Integration

## Was neu ist (Stand: Eingabeformulare + Sub-Dimensionen)

```
Dashboards/HumanDevelopmentDashboard/
    __init__.py            öffentliche API
    score_engine.py         reine Berechnungslogik (Gewichtung, grade_to_score, blend_scores)
    data_store.py            liest echte DLive-Daten + eigene Einträge, kombiniert Quellen
    entries_store.py         generisches Speichern/Laden/Löschen von Log-Einträgen (JSON pro Eintrag)
    profile_settings.py      selten geänderte Einstellungen (Bildungsstufe, Schlafziel, ...)
    entry_forms.py           die 5 Eingabeformulare + Profil-Streifen
    radar_chart.py            Canvas-Radar-Widget
    ui_dashboard_frame.py     Übersicht + interne Navigation zu den 5 Formularen
test_score_engine.py         Regressionstest (läuft auch bei euch, kein Display nötig)
```

`mock_data.py` gibt es nicht mehr - sobald echte Eingabeformulare existieren,
gibt es keinen Grund mehr für Platzhalterdaten (Abschnitt 39). Sleep und
Social zeigen jetzt "Not enough data yet", bis ihr den ersten echten
Eintrag loggt - das ist gewollt, keine Regression.

**An "DLive bis zum Ende.py" hat sich seit der letzten Runde NICHTS mehr
geändert** - die neuen Unterbereiche laufen komplett intern im Dashboard-
Frame (Klick auf "+ Add entry" → eigenes Formular → "← Back" → automatischer
Reload). Die Datei liegt trotzdem bei, falls ihr sie noch nicht übernommen
habt; sie ist identisch mit der aus der letzten Runde.

## Was du jetzt siehst

Jede Säule hat einen "+ Add entry"-Button, der zu ihrem eigenen Formular
wechselt:

- **Sleep**: Bettzeit/Aufwachzeit (Dauer wird berechnet), Schlafqualität,
  oben ein editierbares Schlafziel (Standard 8h)
- **Academic**: Fach, Notenart, Note (1.0–6.0), "Verständnis" (getrennt von
  der reinen Note), oben die Bildungsstufe
- **Development**: Kategorie (Physical/Mental/Personal), Aktivität, Dauer,
  Engagement - ergibt jetzt drei ECHTE Sub-Scores statt einer Zahl
- **Social**: Kategorie (Family/Friends/Social Skills), Verbindungsgefühl,
  oben optional die Anzahl enger Freunde (sehr sanft gewichtet - 0 Freunde
  drückt den Score NICHT stark, siehe Abschnitt 16)
- **Finance**: Verfügbares Geld ODER Einkommen (mit Nachhaltigkeit/
  Skalierbarkeit), oben ein Financial-Literacy-Selbstcheck. Der Score
  bewertet weiterhin Tracking-Verhalten + Einkommensqualität + Wissen,
  NICHT die Höhe des Geldes (Abschnitt 15)

Alle Einträge sind lösch- und einsehbar über die "Recent Entries"-Liste
im jeweiligen Formular.

## Was ich getestet habe (zusätzlich zur letzten Runde)

- `profile_settings.py`: Roundtrip speichern/laden, Säulen bleiben
  gegenseitig unberührt
- Development: 3 vs. 1 Einträge in unterschiedlichen Kategorien ergeben
  tatsächlich unterschiedliche, unabhängige Sub-Scores
- Development-**Trend** ("Progress" als eigenes Konzept, Abschnitt 14):
  steigendes Engagement über Zeit ergibt nachweislich einen positiven
  Trend-Pfeil (↑) neben Physical/Mental/Personal
- Social: 0 Freunde führt nachweislich NICHT zu einem niedrigen Score;
  geübte Social Skills (z.B. "Conflict resolution") werden korrekt erfasst
  und in der Kachel angezeigt
- Academic: Geburtsjahr wird gespeichert/angezeigt, verändert den Score
  aber nachweislich NICHT (bewusst wie Balance Score als Vorbereitung
  behandelt, nicht als erfundene Formel)
- Finance: Financial-Literacy-Check verändert den Score sinnvoll, ohne dass
  der reine Betrag einfließt
- Ein vollständiges "Person pflegt alle 5 Bereiche"-Szenario end-to-end
- Formular-Navigation, Speichern, Löschen und Validierung (ungültige Note
  wird korrekt abgelehnt) mit dem GUI-Stub
- Dabei drei echte Bugs gefunden und behoben: (1) `CTkEntry`/`CTkComboBox`-
  Stubs waren inerte Platzhalter aus der ersten Runde - erst beim
  tatsächlichen Formulartest aufgefallen; (2) veraltete Testerwartung, dass
  Sleep immer Mock-Daten zeigt; (3) ein Copy-Paste-Fehler beim Einfügen des
  Trend-Helfers hatte `_generate_insights` versehentlich mit `_update_pillars`
  überschrieben (Duplikat) - beim Ausführen der Widget-Tests sofort
  aufgefallen und korrigiert
- Kompletter End-to-End-Lauf der echten Hauptdatei inkl. simuliertem
  Formular-Ausfüllen läuft weiterhin fehlerfrei durch

## Weiterhin bewusst offen

- Balance Score (Formel fehlt noch, Abschnitt 9)
- Jarvis/KI-Insights (Abschnitt 37)
- Geburtsjahr ist gespeichert und angezeigt, aber noch NICHT in die
  Academic-Formel eingerechnet - Abschnitt 13 warnt ausdrücklich davor,
  Alter blind einzurechnen, bevor eine saubere Formel dafür feststeht
- Personenvergleich (Abschnitt 24) - weiterhin optional/später

