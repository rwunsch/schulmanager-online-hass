# Dashboard gallery · Dashboard-Galerie

Three copyable Home Assistant dashboard examples for Schulmanager Online.
The YAML and example labels are in German. **All preview data is fictional.**
Images are generated from the same YAML templates in an offline renderer,
with custom preview styling. They do not show a live Home Assistant instance;
spacing and styling in Lovelace depend on your theme and screen.

| Beispiel | Zeigt | Einrichtung |
| --- | --- | --- |
| [01 · Schnellstart](#01--schnellstart) | Aktuelle/nächste Stunde und heutige Einträge | Standardkarten und drei Stundenplansensoren |
| [02 · Tag und Woche](#02--tag-und-woche) | Änderungen, Ausfälle, Prüfungen, Schultermine und AGs | Standardkarten, zwei Stundenplansensoren, optional zwei Prüfungssensoren |
| [03 · Kalenderregeln](#03--kalenderregeln) | Zusatzunterricht, ausgeblendete Stunden und Ersatztermine | Standardkarte, ein Stundenplansensor und ein separater Kalender mit Template-Helfer |

## Einbau in Home Assistant

1. Lege unter **Einstellungen → Dashboards** ein neues Dashboard an.
2. Öffne das neue Dashboard. Wähle **Bearbeiten → ⋮ → Rohkonfigurationseditor** und füge eine der Dashboard-Dateien vollständig ein. In einem bestehenden Dashboard ergänze nur die Ansichten unter `views:`, damit du keine vorhandene Ansicht überschreibst.
3. Ersetze die Platzhalter laut Tabelle mit den tatsächlichen IDs aus **Einstellungen → Geräte & Dienste → Schulmanager Online → Gerät → Entitäten**. Die verwendeten Attribute kannst du unter **Entwicklerwerkzeuge → Zustände** prüfen.
4. Speichere. Die Dateien verwenden die [Markdown-Standardkarte](https://www.home-assistant.io/dashboards/markdown/). Mushroom, Button Card und die experimentelle Schulmanager-Karte sind dafür nicht erforderlich.

| YAML-Platzhalter | Entität je Schüler | Beispiele |
| --- | --- | --- |
| `sensor.example_current_lesson` | Aktuelle Stunde | 01 |
| `sensor.example_next_lesson` | Nächste Stunde | 01 |
| `sensor.example_lessons_today` | Unterricht heute, Attribut `lessons` | 01, 02, 03 |
| `sensor.example_lessons_this_week` | Unterricht diese Woche, Attribut `lessons` | 02 |
| `sensor.example_exams_today` | Prüfungen heute, Attribut `exams` | 02, optional |
| `sensor.example_exams_this_week` | Prüfungen diese Woche, Attribut `exams` | 02, optional |
| `calendar.example_school_overrides` | Eigener Kalender für lokale Termine | 03 |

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

## Ausschließlich mit Pseudodaten ausprobieren

In einer **separaten Testinstanz** kannst du
[`00-demo-sensors.yaml`](examples/00-demo-sensors.yaml) als Package einbinden
und die Dashboard-Dateien 01 und 02 unverändert einfügen. Die Beispielsensoren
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
