# Release-Wecker für Home Assistant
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
