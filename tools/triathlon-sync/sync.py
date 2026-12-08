import argparse
from contextlib import contextmanager
from dataclasses import asdict, replace
from datetime import date, datetime, time
from getpass import getpass
import json
import os
from pathlib import Path
import re
import sys
from zoneinfo import ZoneInfo

from destinations import (CalendarWatch, GarminWorkouts, GoogleCalendar, SCOPE, apply_calendar_timing,
                          calendar_legs, calendar_preferences, digest, google_time, private)
from plan import Activity, DAY, SPORTS, build_plan, from_garmin, place_sessions, plan_end
from race_estimates import EVIDENCE_DAYS, HISTORY_DAYS, refresh_estimates
from training_level import refresh_training_level
from strength_preview import strength_preview
from training_status import training_history
from training_speed import BASE, LIMITS, review_baselines, session_target
from training_weather import daily_forecast


HERE = Path(__file__).resolve().parent
STATE = Path.home() / ".local" / "state" / "bs5c-triathlon"
CONFIG = Path.home() / ".config" / "bs5c-triathlon" / "config.json"


def load_config(path):
    config = json.loads(path.read_text(encoding="utf-8-sig"))
    start = date.fromisoformat(config["start"])
    race_a = date.fromisoformat(config["races"]["A"]["date"])
    race_b = date.fromisoformat(config["races"]["B"]["date"])
    if not start < race_b < race_a:
        raise ValueError("Dates must be ordered plan start, Race B, Race A")
    if "H" in config["races"] and date.fromisoformat(config["races"]["H"]["date"]) <= race_a:
        raise ValueError("The half-distance race must follow Race A")
    if not 0 <= config["recovery_days"] <= 30:
        raise ValueError("Recovery days must be between 0 and 30")
    if not 15 <= config["pool_length_m"] <= 100:
        raise ValueError("Pool length must be between 15 and 100 metres")
    morning = config["morning_sessions"]
    for key, times in {"weekday_times": config["weekday_times"], "weekend_times":
                       config["weekend_times"], **morning}.items():
        if not times:
            raise ValueError(f"{key} needs at least one time")
        for value in times:
            if time.fromisoformat(value).tzinfo:
                raise ValueError(f"{key} uses local times without offsets")
            if key in morning and time.fromisoformat(value) >= time(12):
                raise ValueError(f"{key} must use morning times")
    re.compile(config["exercise_title_pattern"])
    for sport, day in config.get("setback_until", {}).items():
        if sport not in SPORTS:
            raise ValueError(f"Unsupported setback sport: {sport}")
        date.fromisoformat(day)
    for sport, target in config.get("training_speeds", {}).items():
        if sport not in BASE or not isinstance(target, (float, int)) or not LIMITS[sport][0] <= target <= LIMITS[sport][1]:
            raise ValueError(f"Invalid training speed for {sport}")
    gym = config.get("strength_preview", {})
    for key, default, minimum in (("duration_minutes", 45, 1), ("before_minutes", 0, 0), ("after_minutes", 0, 0)):
        value = gym.get(key, default)
        if type(value) is not int or value < minimum:
            raise ValueError(f"Invalid strength preview {key}")
    for key in ("weekday_times", "weekend_times"):
        if any(time.fromisoformat(value).tzinfo for value in gym.get(key, [])):
            raise ValueError(f"Strength preview {key} must use local times without offsets")
    return config


@contextmanager
def exclusive_state(state):
    state.mkdir(parents=True, mode=0o700, exist_ok=True)
    with (state / "sync.lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def authorize_garmin(state):
    from garminconnect import Garmin

    token_dir = state / "garmin"
    token_dir.mkdir(mode=0o700, exist_ok=True)
    garmin = Garmin(input("Garmin Connect email: ").strip(), getpass("Garmin password: "),
                    prompt_mfa=lambda: getpass("Garmin MFA code: ").strip())
    garmin.login()
    garmin.client.dump(str(token_dir))
    print("Garmin session saved.")


def save_state(path, content):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(path)


def authorize_google(state, client_secret, port):
    from google_auth_oauthlib.flow import InstalledAppFlow

    flow = InstalledAppFlow.from_client_secrets_file(str(client_secret), SCOPE,
                                                     autogenerate_code_verifier=True)
    credentials = flow.run_local_server(host="127.0.0.1", port=port, open_browser=False,
                                        prompt="consent", timeout_seconds=300)
    if not credentials.refresh_token:
        raise RuntimeError("Google did not return an offline refresh token")
    save_state(state / "google-token.json", credentials.to_json())
    print("Google Calendar offline access saved.")


def connect_garmin(state):
    from garminconnect import Garmin

    token_dir = state / "garmin"
    if not (token_dir / "garmin_tokens.json").is_file():
        raise RuntimeError("Run auth-garmin in the installed user account")
    client = Garmin()
    client.login(str(token_dir))
    return client, token_dir


def connect_calendar(state, config, tz):
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2.credentials import Credentials

    path = state / "google-token.json"
    if not path.is_file():
        raise RuntimeError("Run auth-google in the installed user account")
    credentials = Credentials.from_authorized_user_file(str(path), SCOPE)
    return GoogleCalendar(AuthorizedSession(credentials), config["google_calendar_id"], tz,
                          guest=config.get("google_calendar_guest")), credentials


def show_plan(sessions):
    for session in sessions:
        when = session.start.strftime("%Y-%m-%d %H:%M") if session.start else session.day.isoformat()
        length = f" ({session.minutes} min)" if session.minutes else ""
        title = f"{session.prefix} {session.title}" if session.prefix else session.title
        target = session_target(session)
        print(f"{when}  {title}{length}" + (f" · {target.label}" if target else ""))


def run_sync(config, state, apply):
    tz = ZoneInfo(config["timezone"])
    now = datetime.now(tz)
    today = now.date()
    first = today + DAY
    last = plan_end(config)
    horizon_file = state / "garmin-horizon"
    moves_file = state / "weekly-moves.json"
    watch_file = state / f"calendar-watch-{digest(config['google_calendar_id'])[:16]}.json"
    records = json.loads(watch_file.read_text(encoding="utf-8")) if watch_file.exists() else {}
    watch = CalendarWatch(records, lambda records: save_state(watch_file, json.dumps(records)))
    saved_moves = json.loads(moves_file.read_text(encoding="utf-8")) if moves_file.exists() else {}
    moves = {key: date.fromisoformat(value) for key, value in saved_moves.items()}
    previous_end = date.fromisoformat(horizon_file.read_text().strip()) if horizon_file.exists() else last
    scan_end = max(last, previous_end)
    garmin, token_dir = connect_garmin(state)
    calendar, google_credentials = connect_calendar(state, config, tz)
    try:
        history_start = today - 42 * DAY
        archive_path = state / "training-activities.json"
        archive = json.loads(archive_path.read_text()) if apply and archive_path.exists() else {}
        estimates_path = state / "race-estimates.json"
        estimates = json.loads(estimates_path.read_text()) if apply and estimates_path.exists() else {}
        if apply:
            estimate_lookback = EVIDENCE_DAYS if estimates.get("backfilled") else EVIDENCE_DAYS + HISTORY_DAYS
            history_start = min(history_start, today - estimate_lookback * DAY)
            if archive:
                history_start = min(history_start, date.fromisoformat(archive["through"]) + DAY)
            else:
                history_start = min(history_start, date.fromisoformat(config["start"]) - 364 * DAY)
        rows = garmin.get_activities_by_date(history_start.isoformat(), today.isoformat())
        history = from_garmin(rows, history_start, today)
        if apply:
            historical = [Activity(**(a | {"day": date.fromisoformat(a["day"])}))
                          for a in archive.get("activities", []) if a["day"] < history_start.isoformat()]
            history = historical + history
            save_state(archive_path, json.dumps({"through": today.isoformat(), "activities": [
                asdict(a) | {"day": a.day.isoformat()} for a in history
            ]}))
        planned = [s for s in build_plan(config, today, history, moves) if s.day >= first]
        events = calendar.managed()
        legs = calendar_legs(events, tz)
        preferences_path = state / "calendar-preferences.json"
        saved_preferences = json.loads(preferences_path.read_text()) if preferences_path.exists() else {}
        preferences, observations = calendar_preferences(legs, tz, today, saved_preferences)
        if apply and observations != saved_preferences:
            save_state(preferences_path, json.dumps(observations))
        sunday_end = None
        if today.weekday() == 6:
            sunday_end = max((google_time(e["end"], tz) for e in events
                              if "dateTime" in e["start"]
                              and not private(e).get("slot", "").startswith("race-")
                              and google_time(e["start"], tz).astimezone(tz).date() == today), default=None)
        speed_path = state / "training-speeds.json"
        previous_speeds = json.loads(speed_path.read_text()) if speed_path.exists() else {}
        speeds = review_baselines(config, now, rows, previous_speeds, sunday_end)
        suppressed = watch.deletions(events, today, commit=apply)

        def restore_slot(key):
            origin = key.removesuffix("-reflow")
            day = date.fromisoformat(origin[:10])
            return next((replace(s, key=key) for s in build_plan(config, day, [])
                         if s.key == origin), None)

        planned, edited = apply_calendar_timing(planned, legs, suppressed, now, restore_slot)
        planned = [replace(s, speed_baseline=speeds["baselines"].get(s.sport)) for s in planned]
        desired_end = max([last, *(s.day for s in planned)])
        scan_end = max(scan_end, desired_end)
        days_off = {date.fromisoformat(day) for day in config.get("long_ride_days_off", [])}
        busy, existing_races = (calendar.availability(today, desired_end, config, days_off=days_off)
                                if today <= desired_end else ([], set()))
        sessions = place_sessions(planned, config, now, busy, preferences, days_off)
        print(f"{len(rows)} Garmin activities read. {len(sessions)} future sessions and races. "
              f"{len(planned) - len(sessions)} sessions skipped due to calendar conflicts.")
        if config.get("strength_preview", {}).get("enabled"):
            gym_path = state / "strength-preview.json"
            gym = json.loads(gym_path.read_text()) if apply and gym_path.exists() else {}
            if gym.get("reviewed_through") != speeds["through"]:
                gym = strength_preview(config, now, speeds["through"], sessions, busy)
                if apply:
                    save_state(gym_path, json.dumps(gym))
                print(f"Gym preview for {gym['week_start']}: {len(gym['visits'])}/{gym['target']} available visits.")
                if not apply:
                    for visit in gym["visits"]:
                        print(f"  Gym booking window {visit['start']} to {visit['end']}")
        if not apply:
            show_plan(sessions)
            return
        if speeds != previous_speeds:
            save_state(speed_path, json.dumps(speeds))
            print(f"Training speed review through {speeds['through']}: {speeds['baselines']}")
        # Apply Garmin first. A retry reads both services again and repairs an interrupted sync.
        if (today if edited else first) <= scan_end:
            # Record the expanded horizon before publishing, so retries can still find
            # stale schedules if a write fails and the race date is then moved earlier.
            save_state(horizon_file, scan_end.isoformat())
            GarminWorkouts(garmin).reconcile(sessions, first, scan_end, config["pool_length_m"], edited)
            save_state(horizon_file, desired_end.isoformat())
        calendar.reconcile([s for s in sessions if s.key not in existing_races], first, events, watch, edited)
        training_slots = state / "training-week-slots.json"
        previous = json.loads(training_slots.read_text()) if training_slots.exists() else []
        forecast = daily_forecast(config, now, state / "training-forecast.json", save_state)
        status, slots = training_history(config, now, history, legs, sessions, suppressed, previous, forecast)
        try:
            updated_estimates = refresh_estimates(garmin, today, rows, estimates)
            if updated_estimates != estimates:
                save_state(estimates_path, json.dumps(updated_estimates))
            estimates = updated_estimates
        except Exception as error:
            print(f"Race estimates refresh failed ({type(error).__name__}); retaining cached estimates.")
        status["race_estimates"] = estimates.get("points", [])
        level_path = state / "training-level.json"
        comparison = {}
        try:
            comparison = json.loads(level_path.read_text()) if level_path.exists() else {}
            level = refresh_training_level(garmin, today, rows, estimates.get("readiness", {}), comparison,
                                           config.get("training_level_race_date"))
            if level != comparison:
                save_state(level_path, json.dumps(level))
            comparison = level
        except Exception as error:
            print(f"Training level refresh failed ({type(error).__name__}); retaining cached comparison.")
        status["training_level"] = {field: comparison.get(field) for field in ("peak", "current")}
        save_state(training_slots, json.dumps(slots))
        save_state(state / "training-status.json", json.dumps(status))
        moves = {key: day for key, day in moves.items() if today - 7 * DAY <= day <= today}
        moves.update({s.key.removesuffix("-reflow"): s.day for s in sessions if s.sport != "race"
                      and s.day != date.fromisoformat(s.key[:10])})
        save_state(moves_file, json.dumps({key: day.isoformat() for key, day in moves.items()}))
        print("Garmin workouts and Google Calendar reconciled.")
    finally:
        garmin.client.dump(str(token_dir))
        # Retain refresh-token rotation and the cached access token across runs.
        save_state(state / "google-token.json", google_credentials.to_json())
        calendar.client.close()


def main():
    parser = argparse.ArgumentParser(description="Synchronise the BS5C triathlon training plan.")
    parser.add_argument("--config", type=Path, default=CONFIG)
    parser.add_argument("--state", type=Path, default=STATE)
    commands = parser.add_subparsers(dest="command", required=True)
    preview = commands.add_parser("preview", help="Render an offline plan")
    preview.add_argument("--as-of", type=date.fromisoformat)
    preview.add_argument("--history", type=Path, help="Optional JSON list of day, sport and minutes")
    sync = commands.add_parser("sync", help="Read both accounts and preview or apply future changes")
    sync.add_argument("--apply", action="store_true")
    commands.add_parser("auth-garmin")
    google = commands.add_parser("auth-google")
    google.add_argument("client_secret", type=Path)
    google.add_argument("--port", type=int, default=18765)
    args = parser.parse_args()

    os.umask(0o077)
    if args.command == "preview":
        config = load_config(args.config if args.config != CONFIG or CONFIG.exists()
                             else HERE / "config.example.json")
        tz = ZoneInfo(config["timezone"])
        now = (datetime.combine(args.as_of, time.min, tz) if args.as_of else datetime.now(tz))
        rows = json.loads(args.history.read_text(encoding="utf-8")) if args.history else []
        history = [Activity(date.fromisoformat(row["day"]), row["sport"], row["minutes"],
                            row.get("distance", 0))
                   for row in rows]
        show_plan(place_sessions(build_plan(config, now.date(), history), config, now, []))
        return

    with exclusive_state(args.state):
        if args.command == "auth-garmin":
            authorize_garmin(args.state)
        elif args.command == "auth-google":
            authorize_google(args.state, args.client_secret, args.port)
        else:
            run_sync(load_config(args.config), args.state, args.apply)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        status = getattr(getattr(error, "response", None), "status_code", None)
        detail = f" (HTTP {status})" if status else ""
        if isinstance(error, (RuntimeError, ValueError, FileNotFoundError)):
            detail = f": {error}"
        print(f"Triathlon sync failed ({type(error).__name__}){detail}", file=sys.stderr)
        sys.exit(1)
