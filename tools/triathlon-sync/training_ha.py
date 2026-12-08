"""Publish the weekly BS5C training summary for Home Assistant over MQTT."""

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path


TOPIC = "beosound5c/training"
DISCOVERY_TOPIC = "homeassistant/sensor/bs5c_training_summary/config"
MAX_SNAPSHOT_AGE = timedelta(hours=3)
FIELDS = ("updated", "week_number", "completed", "required", "active_minutes",
          "planned_minutes", "execution")


def read_summary(path, now):
    try:
        snapshot = json.loads(path.read_text())
        updated = datetime.fromisoformat(snapshot["updated"])
        if now - updated > MAX_SNAPSHOT_AGE:
            return None
        summary = {field: snapshot[field] for field in FIELDS}
        summary["sports"] = [
            {key: sport[key] for key in ("sport", "completed", "required")}
            for sport in snapshot["sports"]
        ]
        for field, keys in (("next_workout", ("title", "sport", "start")),
                            ("next_race", ("title", "days"))):
            item = snapshot.get(field)
            summary[field] = {key: item[key] for key in keys} if item else None
        return summary
    except (OSError, KeyError, TypeError, ValueError):
        return None


def messages(summary):
    config = {
        "name": "BS5C Training Summary",
        "unique_id": "bs5c_training_summary",
        "default_entity_id": "sensor.bs5c_training_summary",
        "state_topic": f"{TOPIC}/summary",
        "value_template": "{{ value_json.completed }}",
        "json_attributes_topic": f"{TOPIC}/summary",
        "availability_topic": f"{TOPIC}/availability",
        "expire_after": 1800,
        "icon": "mdi:run",
    }
    yield DISCOVERY_TOPIC, json.dumps(config), 1, True
    if summary is not None:
        yield f"{TOPIC}/summary", json.dumps(summary, ensure_ascii=True), 1, True
    yield f"{TOPIC}/availability", "online" if summary is not None else "offline", 1, True


def main():
    from paho.mqtt.publish import multiple

    settings = json.loads(Path("/etc/beosound5c/config.json").read_text())["transport"]
    username = os.environ.get("MQTT_USER")
    auth = {"username": username, "password": os.environ.get("MQTT_PASSWORD")} if username else None
    snapshot = Path.home() / ".local/state/bs5c-triathlon/training-status.json"
    summary = read_summary(snapshot, datetime.now(timezone.utc))
    multiple(list(messages(summary)), hostname=settings["mqtt_broker"],
             port=int(settings.get("mqtt_port") or 1883), auth=auth)


if __name__ == "__main__":
    main()
