# Release-Wecker für Home Assistant
> **Hinweis:** Dieses Programm ist KI-generiert (mit Claude von Anthropic). Vor dem Einsatz bitte selbst prüfen; Nutzung auf eigene Verantwortung.
Erinnert an Releases aller Art: Kinostarts, Serien, Streaming, Videospiele, Brettspiele, Blu-rays.

## Installation
1. Pushover-Integration in Home Assistant einrichten und den Namen merken (z. B. `notify.pushover`).
2. Diesen Ordner als öffentliches GitHub-Repository hochladen (`repository.yaml` ganz oben). `DEIN-NAME` anpassen.
3. Einstellungen → Apps → App-Store → ⋮ → Repositories → GitHub-URL hinzufügen.
4. „Release-Wecker“ installieren, unter Konfiguration `notify_service` eintragen, starten, „In Seitenleiste anzeigen“ aktivieren.
5. In der Oberfläche „Test senden“ drücken.

## Eigene Aktionen
Zum Erinnerungszeitpunkt wird das Ereignis `release_reminder` ausgelöst:

```yaml
alias: Release erschienen
triggers:
  - trigger: event
    event_type: release_reminder
actions:
  - action: persistent_notification.create
    data:
      title: "{{ trigger.event.data.title }}"
      message: "Erscheint am {{ trigger.event.data.date }}"
```

Benötigt Home Assistant OS (bzw. eine Installation mit App-Store).

## Benachrichtigungen
Jeder ausgefüllte Kanal in der Konfiguration ist aktiv.

| Kanal | Felder | Bild |
|---|---|---|
| Pushover | `pushover_user`, `pushover_token` (eigene Anwendung auf pushover.net) | ja, mit farbigem Titel im Text |
| ntfy | `ntfy_url` (z. B. https://ntfy.sh/mein-geheimes-thema), `ntfy_token` | nur Amazon-Bild |
| Telegram | `telegram_token`, `telegram_chat` | ja |
| Pushbullet | `pushbullet_token` | nur Amazon-Bild |
| Home Assistant | `notify_service` | je nach Dienst |

Platzhalter für `push_title` und `push_text`: `{titel}` `{datum}` `{kategorie}` `{tage}` `{notiz}`. Zeilenumbruch: `\n`.

## Dashboard
Entitäten: `sensor.release_wecker_naechster`, `..._bald`, `..._zukunft`, `..._erschienen` und `binary_sensor.release_wecker_heute`.
Sie werden jede Minute erneuert (nach einem HA-Neustart kurz nicht vorhanden).

Markdown-Karte:

```yaml
type: markdown
content: |
  ## Bald verfügbar
  {% for f in state_attr('sensor.release_wecker_bald', 'eintraege') or [] %}
  - **{{ f.titel }}** in {{ f.tage }} Tagen {{ f.notiz }}
  {% else %}
  Nichts in Sicht.
  {% endfor %}
```

## Aktionen, Prüfung, Löschen
- Bei Erinnerung, am Release-Tag und bei Verschiebung kann je eine Entität eingeschaltet werden (`light`, `switch`, `input_boolean`, `scene`, `script`). Farbe nur bei farbfähigen Lampen.
- Die Terminprüfung funktioniert nur mit Amazon-Links und nur, wenn Amazon den Abruf zulässt. Bei Änderung: Nachricht und Ereignis `release_moved`.
- Einträge werden standardmäßig ab 10 Tagen nach Release gelöscht.

## Titelsuche
Titel eingeben, Kategorie antippen, Vorschlag übernehmen, bearbeiten, hinzufügen.

- Filme und Serien: kostenloser Schlüssel von themoviedb.org (`tmdb_key`, der kurze API Key).
- Videospiele: kostenloser Schlüssel von rawg.io/apidocs (`rawg_key`).
- Brettspiele und Sonstiges: Wikidata, ohne Schlüssel, oft ohne Bild oder Termin.

Daten: TMDB, RAWG.io, Wikidata. This product uses the TMDB API but is not endorsed or certified by TMDB.

Die Schlüssel lassen sich auch in der Oberfläche unter „API-Schlüssel“ eintragen. Sie haben Vorrang vor der Konfiguration.
