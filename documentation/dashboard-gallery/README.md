# Dashboard gallery · Dashboard-Galerie

Seven copyable Home Assistant dashboard examples for Schulmanager Online.
The YAML and example labels are in German. **All preview data is fictional.**
Images are generated from the same YAML templates in an offline renderer,
with custom preview styling. They do not show a live Home Assistant instance;
spacing and styling in Lovelace depend on your theme and screen.

| Beispiel | Zeigt | Einrichtung |
| --- | --- | --- |
| [01 · Schnellstart](#01--schnellstart) | Aktuelle/nächste Stunde und heutige Einträge | Standardkarten und drei Stundenplansensoren |
| [02 · Tag und Woche](#02--tag-und-woche) | Änderungen, Ausfälle, Prüfungen, Schultermine und AGs | Standardkarten, zwei Stundenplansensoren, optional zwei Prüfungssensoren |
| [03 · Kalenderregeln](#03--kalenderregeln) | Zusatzunterricht, ausgeblendete Stunden und Ersatztermine | Standardkarte, ein Stundenplansensor und ein separater Kalender mit Template-Helfer |
| [04 · Badges](#04--badges) | Laufende Stunde, Stundenanzahl, Schulende, Änderungen und nächste Prüfung | Standard-Badges und fünf berechnete Template-Sensoren |
| [05 · Wochentafel](#05--wochentafel) | Mo–Fr als Spalten und Stunden als Zeilen | Standardkarte, ein Wochensensor und optional ein Prüfungssensor |
| [06 · Noten](#06--noten) | Einzelnoten, Notenbereiche, Endnoten und eigener Durchschnitt je Fach | Standardkarte und der Sensor „Grades Overview“ (Option „Noten einbeziehen“) |
| [07 · Hausaufgaben](#07--hausaufgaben) | Hausaufgaben nach Datum, optional eine lokale Abhak-Liste | Standardkarte, der Sensor „Homework Overview“ und optional die To-do-Liste |

## Einbau in Home Assistant

1. Lege unter **Einstellungen → Dashboards** ein neues Dashboard an.
2. Öffne das neue Dashboard. Wähle **Bearbeiten → ⋮ → Rohkonfigurationseditor** und füge eine der Dashboard-Dateien vollständig ein. In einem bestehenden Dashboard ergänze nur die Ansichten unter `views:`, damit du keine vorhandene Ansicht überschreibst.
3. Ersetze die Platzhalter laut Tabelle mit den tatsächlichen IDs aus **Einstellungen → Geräte & Dienste → Schulmanager Online → Gerät → Entitäten**. Die verwendeten Attribute kannst du unter **Entwicklerwerkzeuge → Zustände** prüfen.
4. Speichere. Die Karten in den Beispielen 01–03 und 05 verwenden die [Markdown-Standardkarte](https://www.home-assistant.io/dashboards/markdown/). Mushroom, Button Card und die experimentelle Schulmanager-Karte sind dafür nicht erforderlich.

| YAML-Platzhalter | Entität je Schüler | Beispiele |
| --- | --- | --- |
| `sensor.example_current_lesson` | Aktuelle Stunde | 01, 04 |
| `sensor.example_next_lesson` | Nächste Stunde | 01 |
| `sensor.example_lessons_today` | Unterricht heute, Attribut `lessons` | 01–04 |
| `sensor.example_lessons_this_week` | Unterricht diese Woche, Attribut `lessons` | 02, 05 |
| `sensor.example_exams_today` | Prüfungen heute, Attribut `exams` | 02, optional |
| `sensor.example_exams_this_week` | Prüfungen diese Woche, Attribut `exams` | 02, 05; optional |
| `sensor.example_lessons_changes_today` | Änderungen heute, Attribut `count` | 04 |
| `sensor.example_lessons_next_school_day` | Unterricht am nächsten Schultag, Attribut `lessons` | 04 |
| `sensor.example_exams_upcoming` | Kommende Prüfungen, Attribut `exams` | 04, optional |
| `calendar.example_school_overrides` | Eigener Kalender für lokale Termine | 03 |
| `sensor.example_grades_overview` | Notenübersicht, Attribut `subjects` | 06 |
| `sensor.example_homework_overview` | Hausaufgabenübersicht, Attribut `by_date` | 07 |
| `todo.example_homework` | Hausaufgaben-Liste (lokaler Erledigungsstatus) | 07, optional |

### 01 · Schnellstart

![Schnellstart mit aktueller und nächster Stunde und der Tagesübersicht – Pseudodaten](screenshots/01-einstieg.png)

**[Dashboard-YAML: 01-quick-start.yaml](examples/01-quick-start.yaml)**

Die Tagesliste lässt Ausfälle und Freistunden weg; in Beispiel 02 sind sie sichtbar.
Die Kennzahl zählt aktive Unterrichtseinträge, keine eindeutigen Schulstunden.
Wenn du die Termine auch als Kalender sehen willst, ergänze unter dem
`cards:`-Block eine [HA-Kalenderkarte](https://www.home-assistant.io/dashboards/calendar/):

```yaml
      - type: calendar
        initial_view: listWeek
        entities:
          - calendar.example_schedule
```

Ersetze `calendar.example_schedule` durch den generierten Stundenplankalender
der Integration. Die optionale Kalenderkarte ist in der Vorschau nicht abgebildet.

### 02 · Tag und Woche

![Tagesplan mit Raumänderung, Ausfall und Prüfung – Pseudodaten](screenshots/02-tagesplan.png)

![Wochenplan mit Schultermin und unnummerierter AG – Pseudodaten](screenshots/02-wochenplan.png)

**[Dashboard-YAML: 02-day-and-week.yaml](examples/02-day-and-week.yaml)**

🟠 **Änderung** · 🔴 **Ausfall** · 🟣 **Prüfung** · 🔵 **Schultermin**. In der Tagesansicht stehen Raum und Lehrkraft direkt am Eintrag. Geänderte Fächer, Räume und Lehrkräfte zeigen auch den ursprünglichen Wert, wenn der Sensor ihn liefert. Prüfungen werden über Datum, Fach und Stundennummer zugeordnet; ohne Treffer zeigt die Karte kein Prüfungslabel an. Die Wochenansicht zeigt unnummerierte AGs mit Uhrzeit. Beide Ansichten bleiben auch ohne Prüfungssensor nutzbar.

### 03 · Kalenderregeln

![Tagesplan mit Projekttag, ausgeblendeter Stunde und zusätzlicher Roboter-AG – Pseudodaten](screenshots/03-kalenderregeln.png)

**[Kalender-Helfer: 03-calendar-bridge.yaml](examples/03-calendar-bridge.yaml)** ·
**[Dashboard-YAML: 03-calendar-overrides.yaml](examples/03-calendar-overrides.yaml)**

1. Lege einen **separaten** Kalender an, etwa über **Einstellungen → Geräte & Dienste → Integration hinzufügen → Local Calendar**.
2. Ersetze `calendar.example_school_overrides` an allen drei Stellen der Bridge-Datei.
3. Lege die Bridge z. B. als `packages/schulmanager_gallery_calendar.yaml` ab. Verwende deinen bestehenden [Package-Eintrag](https://www.home-assistant.io/docs/configuration/packages/) oder, falls noch keiner existiert, ergänze unter dem bestehenden `homeassistant:`-Block:
   ```yaml
   homeassistant:
     packages: !include_dir_named packages
   ```
   Lege keinen zweiten `homeassistant:`-Block an. Alternativ übernimm den Inhalt der Bridge unter einem vorhandenen `template:`-Block. Prüfe die Konfiguration, bevor du sie lädst. Der Helfer liest den Kalender beim Start, bei Zustandsänderung und alle 15 Minuten über `calendar.get_events`.
4. Prüfe in **Entwicklerwerkzeuge → Zustände**, ob `sensor.schulmanager_gallery_calendar_rules` den Zustand `ready` hat. Wenn HA die ID anders vergeben hat, ändere `helper` im Dashboard-YAML.
5. Lade das Dashboard-YAML wie oben beschrieben. Drei Beispieltermine zum Nachbauen: Wähle beim Anlegen **heute** und gib Start und Ende am selben Tag ein.

| Titel | Zeit | Beschreibung, jede Angabe in einer eigenen Zeile |
| --- | --- | --- |
| Projekttag Weltraum | 08:10–09:45 | `Action: replace`<br>`Class Hour: 1-2`<br>`Room: Demo-Aula`<br>`Teacher: Demo-Projektteam` |
| Privater Platzhalter | 10:00–10:45 | `Action: hide`<br>`Class Hour: 3` |
| Roboter-AG | 14:17–15:42 | `Class Hour: 8`<br>`Raum: D-408`<br>`Lehrer: Demo-AG-Team` |

Diese Variante wirkt nur auf den **heutigen Dashboard-Plan**. Sie ersetzt einen
Zeitraum in der Anzeige durch **einen** Eintrag, sofern mindestens eine
vorhandene nummerierte Stunde in den Bereich fällt. Für `hide` und `replace`
ist eine Stundennummer oder ein Bereich nötig. Überlappende Regeln möglichst
vermeiden: Pro Stunde gewinnt der erste passende Termin nach Startzeit.
Zusatztermine behalten die Kalenderzeiten. Die Regel ändert weder Schulmanager
noch dessen erzeugten Kalender; sie schreibt auch nichts in den separaten
Kalender. Bei nicht erreichbarem Kalender bleibt der Schulplan sichtbar.
Das [erweiterte Dashboard](../Dashboard_Extensions.md) beschreibt darüber hinaus
eine andere, individuell aufgebaute Konfiguration mit Regeln für mehrere Ansichten.

### 04 · Badges

![Fünf Badges für Schulstatus und berechnetes Schulende – Pseudodaten](screenshots/04-badges.png)

**[Template-Sensoren: 04-badge-sensors.yaml](examples/04-badge-sensors.yaml)** ·
**[Dashboard-YAML: 04-badges.yaml](examples/04-badges.yaml)**

Lege die Template-Sensoren wie in Beispiel 03 als eigenes Package ab.
Passe die `source`-IDs anhand der Tabelle an und lade die Template-Entitäten
nach der Konfigurationsprüfung neu. Danach kannst du den Block `badges:` aus
der Beispieldatei in **jede Dashboard-Ansicht mit Badge-Unterstützung**
kopieren, etwa direkt über die Wochentafel aus Beispiel 05. Dafür reichen die
[nativen Entitäts-Badges](https://www.home-assistant.io/dashboards/badges/);
Mushroom und weitere Frontend-Plugins sind nicht nötig. Falls HA eine
Helfer-ID abweichend vergeben hat, verwende im Badge die tatsächliche ID.

| Badge | Daten und Berechnung |
| --- | --- |
| **Jetzt** | Fach und Raum aus dem Sensor für die aktuell laufende Stunde. Ohne laufende Stunde steht dort „Kein Unterricht“. |
| **Heute** | Zählt jede belegte, nummerierte Stunde einmal. Ausfälle und Freistunden werden übersprungen; nummerierte Schultermine zählen mit. „Aus“ ist das späteste gültige Ende eines aktiven Eintrags, einschließlich AGs ohne Stundennummer. |
| **Änderungen heute** | Übernimmt `count` aus dem Änderungssensor. Wie ein Ausfall mitgezählt wird, richtet sich nach der Integration. |
| **Nächster Schultag** | Dieselbe Berechnung wie „Heute“, mit dem Sensor für den nächsten Schultag statt mit „Morgen“. |
| **Nächste Prüfung** | Frühester anstehender Prüfungstermin, sortiert nach Datum und Zeit. Heutige Prüfungen mit bereits vergangener bekannter Startzeit werden übersprungen. Ohne Uhrzeit zählt der heutige Termin noch mit. |

Fehlende oder als veraltet markierte Daten ergeben **„Keine Daten“**.
Eine belegte Zeit ohne Stundennummer kann das Schulende verschieben und erhöht
die Stundenzahl nicht. Ohne gültige Endzeit wird kein „Aus“ angezeigt. Die Badges
berechnen den Schulplan aus den Schulmanager-Sensoren; lokale Änderungen aus
Beispiel 03 fließen separat in dessen Tagesansicht ein.
Wer den Prüfungs-Badge nicht benötigt, lässt ihn weg. Unter **Sichtbarkeit**
lässt sich ein Badge auch abhängig vom Zustand seines Helfers ein- und ausblenden.

### 05 · Wochentafel

![Vollständige Wochentafel Montag bis Freitag, Stunden 1–7 und weitere Termine – Pseudodaten](screenshots/05-wochentafel.png)

**[Dashboard-YAML: 05-week-grid.yaml](examples/05-week-grid.yaml)**

Die Tafel zeigt Montag bis Freitag nebeneinander. Sie enthält mindestens sieben
Stundenzeilen und erweitert sie bei Bedarf bis 24. Unnummerierte AGs und
Einträge außerhalb dieses Rasters erscheinen unten unter **Weitere** mit ihren
tatsächlichen Zeiten. Mehrere Einträge in derselben Stunde bleiben in einer
Zelle sichtbar. Die Tafel markiert den heutigen Tag, laufende Stunden,
Änderungen, Ausfälle, Schultermine und Prüfungen mit Symbol und Text.
„Frei“ ist eine explizite Freistunde, „–“ eine leere Zelle. Prüfungen werden
über Datum, Fach und Stundennummer zugeordnet. Auf schmalen Displays kann die
Listenansicht aus Beispiel 02 besser lesbar sein.

Die neutrale Vorschau verwendet farbige Flächen zusätzlich zu den
Statusmarkierungen. Die native Karte übernimmt die Tabellenstruktur, Symbole
und Texte; die Zellgestaltung oben ist Teil der Offline-Vorschau.

### 06 · Noten

![Noten nach Fach mit Notenbereichen, Endnoten und gekennzeichnetem Durchschnitt – Pseudodaten](screenshots/06-noten.png)

**[Dashboard-YAML: 06-grades.yaml](examples/06-grades.yaml)**

Die Karte gruppiert nach Fach und zeigt Einzelnoten mit Notenbereich und Gewichtung, Endnoten mit
Bewertungszeitraum und den Durchschnitt. **Der Durchschnitt ist eine eigene, ungewichtete Berechnung
der Integration** aus den Noten 1–6, nicht der offizielle Schulmanager-Durchschnitt; die Gewichtungen
der Schule sind nicht berücksichtigt. Notenpunkte (0–15) erhalten keinen Durchschnitt und sind mit „P.“
markiert. Gibt die Schule keine Durchschnitte frei, erscheint stattdessen ein Hinweis. Eigene Texte gibt
es außerdem für „Modul nicht aktiv“, „nicht freigegeben“, „keine Noten“, „keine Daten“ und veraltete Daten.

### 07 · Hausaufgaben

![Hausaufgaben nach Datum gruppiert – Pseudodaten](screenshots/07-hausaufgaben.png)

**[Dashboard-YAML: 07-homework.yaml](examples/07-homework.yaml)**

Das Datum ist der Tag der Unterrichtsstunde, zu der die Hausaufgabe eingetragen wurde. Schulmanager
liefert weder ein Fälligkeitsdatum noch einen Erledigungsstatus; die Karte behauptet deshalb nichts
davon. Die zweite Karte (To-do-Liste) ist optional und dient nur als **lokale** Abhak-Liste: Der Status wird
lokal gespeichert und bleibt bei einem Neustart von Home Assistant erhalten. In der
Offline-Vorschau erscheint nur die Markdown-Karte.

## Ausschließlich mit Pseudodaten ausprobieren

In einer **separaten Testinstanz** kannst du
[`00-demo-sensors.yaml`](examples/00-demo-sensors.yaml) als Package einbinden
und die Dashboard-Dateien 01, 02, 05, 06 und 07 unverändert einfügen (die optionale To-do-Karte in 07 hat dort keine Entität und entfällt). Für 04 kommt das Package mit den Badge-Sensoren hinzu; die IDs in der Badge-Datei passen dann zu diesem Beispiel. Die Beispielsensoren
ziehen die gespeicherten Pseudodaten auf den aktuellen Tag bzw. die aktuelle
Woche. Für 03 legst du zusätzlich den Kalender und die drei Termine von oben
an. Die Vorschau zeigt als festes Beispiel Montag, den 03.02.2031. Das
Demo-Paket kennt keine Zugangsdaten und greift auf keine externen Dienste zu.

Renderings reproduzieren (aus dem Repository-Stamm, in einer Python-Umgebung):

```sh
python -m pip install -r documentation/dashboard-gallery/preview/requirements.txt
python documentation/dashboard-gallery/preview/render.py
python documentation/dashboard-gallery/preview/render.py --dry-run
```

Mit `--html-dir <Zielordner>` wird zusätzlich eine statische HTML-Vorschau
erzeugt, die sich offline öffnen lässt. Die Prüfungen parsen das YAML und
führen die Originalvorlagen in einem Jinja-Modell mit synthetischen
HA-Zuständen aus. Das ist keine Prüfung der Karten in einer laufenden
Lovelace-Instanz. Die PNGs zeigen ausschließlich die Vorlagenausgabe mit
eigenem Vorschau-Styling. `preview/` und die Beispieldateien werden nicht als
Teil der Integration installiert.

[Zurück zur README](../../README.md)
