"""Publish the weekly BS5C training summary for Home Assistant over MQTT."""

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path


TOPIC = "beosound5c/training"
DISCOVERY_TOPIC = "homeassistant/sensor/bs5c_training_summary/config"
GRAPHS_DISCOVERY_TOPIC = "homeassistant/sensor/bs5c_training_graphs/config"
MAX_SNAPSHOT_AGE = timedelta(hours=3)
FIELDS = ("updated", "week_number", "completed", "required", "active_minutes",
          "planned_minutes", "execution")
DISTANCES = ("sprint", "olympic", "half")
METRICS = ("swim", "bike", "run", "brick", "hrv", "readiness", "mass", "rhr", "vo2_run", "vo2_bike", "fat")


def read_snapshot(path, now):
    try:
        snapshot = json.loads(path.read_text())
        updated = datetime.fromisoformat(snapshot["updated"])
        if now - updated > MAX_SNAPSHOT_AGE:
            return None
        return snapshot
    except (OSError, KeyError, TypeError, ValueError):
        return None


def training_summary(snapshot):
    try:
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
    except (KeyError, TypeError):
        return None


def training_graphs(snapshot):
    def fields(row, keys):
        return {key: row[key] for key in keys if key in row}

    history = snapshot.get("race_estimates", [])[-84:]
    current = history[-1]["formats"] if history else {}
    level = snapshot.get("training_level", {})
    comparison = {}
    for period in ("peak", "current"):
        item = level.get(period)
        if item:
            comparison[period] = fields(item, ("start", "end", "brick_pairs")) | {
                "metrics": fields(item.get("metrics", {}), METRICS)}
    return {
        "week_start": snapshot["week_start"],
        "weeks": [fields(row, ("date", "minutes")) for row in snapshot.get("weeks", [])[-4:]],
        "workouts": [fields(row, ("title", "sport", "state", "day", "execution"))
                     for row in snapshot.get("activities", [])[:16]],
        "estimate_date": history[-1]["date"] if history else None,
        "estimates": {key: fields(current.get(key, {}), ("total", "low", "high")) | {
            "legs": fields(current.get(key, {}).get("legs", {}), ("swim", "t1", "bike", "t2", "run"))}
            for key in DISTANCES},
        "trend": [[row["date"], *(row["formats"].get(key, {}).get("total") for key in DISTANCES)]
                  for row in history],
        "comparison": comparison,
    }


def messages(summary, graphs=None):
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
    graph_config = config | {
        "name": "BS5C Training Graphs", "unique_id": "bs5c_training_graphs",
        "default_entity_id": "sensor.bs5c_training_graphs",
        "state_topic": f"{TOPIC}/graphs", "json_attributes_topic": f"{TOPIC}/graphs",
        "value_template": "{{ value_json.week_start }}", "icon": "mdi:chart-line",
    }
    yield GRAPHS_DISCOVERY_TOPIC, json.dumps(graph_config), 1, True
    if summary is not None:
        yield f"{TOPIC}/summary", json.dumps(summary, ensure_ascii=True), 1, True
    if graphs is not None:
        yield f"{TOPIC}/graphs", json.dumps(graphs, ensure_ascii=True), 1, True
    yield f"{TOPIC}/availability", "online" if summary is not None else "offline", 1, True


def main():
    from paho.mqtt.publish import multiple

    settings = json.loads(Path("/etc/beosound5c/config.json").read_text())["transport"]
    username = os.environ.get("MQTT_USER")
    auth = {"username": username, "password": os.environ.get("MQTT_PASSWORD")} if username else None
    snapshot = Path.home() / ".local/state/bs5c-triathlon/training-status.json"
    data = read_snapshot(snapshot, datetime.now(timezone.utc))
    summary = training_summary(data) if data else None
    graphs = training_graphs(data) if summary else None
    multiple(list(messages(summary, graphs)), hostname=settings["mqtt_broker"],
             port=int(settings.get("mqtt_port") or 1883), auth=auth)


if __name__ == "__main__":
    main()
