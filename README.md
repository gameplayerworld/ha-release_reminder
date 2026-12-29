# Release-Wecker für Home Assistant
> **Hinweis:** Dieses Programm ist KI-generiert (mit Claude von Anthropic). Vor dem Einsatz bitte selbst prüfen; Nutzung auf eigene Verantwortung.
Amazon-Link einfügen, Erscheinungsdatum prüfen, per Pushover erinnert werden.

## Installation
1. Pushover-Integration in Home Assistant einrichten und den Namen merken (z. B. `notify.pushover`).
2. Diesen Ordner als öffentliches GitHub-Repository hochladen (`repository.yaml` ganz oben). `DEIN-NAME` anpassen.
3. Einstellungen → Apps → App-Store → ⋮ → Repositories → GitHub-URL hinzufügen.
4. „Release-Wecker“ installieren, unter Konfiguration `notify_service` eintragen, starten, „In Seitenleiste anzeigen“ aktivieren.
5. In der Oberfläche „Test senden“ drücken.

## Eigene Aktionen
Zum Erinnerungszeitpunkt wird das Ereignis `release_reminder` ausgelöst:

```yaml
alias: Film erschienen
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

Platzhalter für `push_title` und `push_text`: `{film}` `{datum}` `{tage}` `{notiz}`. Zeilenumbruch: `\n`.

## Dashboard
Entitäten: `sensor.release_wecker_naechster`, `..._bald`, `..._zukunft`, `..._erschienen` und `binary_sensor.release_wecker_heute`.
Sie werden jede Minute erneuert (nach einem HA-Neustart kurz nicht vorhanden).

Markdown-Karte:

```yaml
type: markdown
content: |
  ## Bald im Regal
  {% for f in state_attr('sensor.release_wecker_bald', 'filme') or [] %}
  - **{{ f.titel }}** in {{ f.tage }} Tagen {{ f.notiz }}
  {% else %}
  Nichts in Sicht.
  {% endfor %}
```
