"""Cache the Melbourne forecast daily and compare it with active workout windows."""

from datetime import datetime, timedelta
import json
from urllib.parse import urlencode
from urllib.request import urlopen


FORECAST_FIELDS = ("precipitation_probability", "precipitation", "wind_gusts_10m",
                   "temperature_2m", "weather_code")


def daily_forecast(config, now, path, save):
    try:
        cached = json.loads(path.read_text()) if path.exists() else {}
    except (ValueError, OSError):
        cached = {}
    today = now.date().isoformat()
    if cached.get("day") == today:
        return cached
    # Record attempts as well as successes so an outage does not trigger hourly requests.
    result = cached | {"day": today}
    location = config.get("weather_location", {})
    url = "https://api.open-meteo.com/v1/forecast?" + urlencode({
        "latitude": location.get("latitude", -37.8136),
        "longitude": location.get("longitude", 144.9631),
        "timezone": config["timezone"], "forecast_days": 8,
        "hourly": ",".join(FORECAST_FIELDS),
    })
    try:
        with urlopen(url, timeout=12) as response:
            hourly = json.load(response)["hourly"]
        if not hourly["time"] or not all(len(hourly[k]) == len(hourly["time"]) for k in FORECAST_FIELDS):
            raise ValueError("Incomplete hourly forecast")
        result = {"day": today, "checked": now.isoformat(), "hourly": hourly}
    except (OSError, ValueError, KeyError, TypeError):
        print("Training forecast unavailable; keeping the previous successful forecast.")
    save(path, json.dumps(result))
    return result


def workout_weather(entry, forecast, now):
    outdoor = entry["sport"] in ("cycling", "running") or entry.get("open_water")
    if not outdoor or not entry.get("start") or not forecast.get("hourly"):
        return None
    start = datetime.fromisoformat(entry["start"]).astimezone(now.tzinfo)
    if start <= now or start.date() > now.date() + timedelta(days=7):
        return None
    start = start.replace(tzinfo=None)
    end = start + timedelta(minutes=entry["minutes"])
    hourly = forecast["hourly"]
    samples = [index for index, stamp in enumerate(hourly["time"])
               if start - timedelta(hours=1) < datetime.fromisoformat(stamp) < end]
    if not samples:
        return None
    values = {key: max((hourly[key][i] for i in samples if hourly[key][i] is not None), default=None)
              for key in FORECAST_FIELDS}
    probability, rain, wind, heat, code = (values[key] for key in FORECAST_FIELDS)
    reasons = []
    if code is not None and code >= 95:
        reasons.append("Thunderstorms forecast")
    if (probability or 0) >= 60 or (rain or 0) >= 1:
        reasons.append(f"Rain risk {round(probability)}%" if probability is not None else "Rain forecast")
    if (wind or 0) >= (35 if entry.get("open_water") else 45):
        reasons.append(f"Gusts up to {round(wind)} km/h")
    if (heat or 0) >= 35:
        reasons.append(f"Heat up to {round(heat)}°C")
    return {"reasons": reasons, "rain": probability, "gust": wind, "temperature": heat}
