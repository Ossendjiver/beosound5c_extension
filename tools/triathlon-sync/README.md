# BS5C triathlon sync

This user-level systemd job runs on the BS5C once an hour. It reads 42 days of completed Garmin activities, adjusts future workouts, checks Google Calendar for time conflicts and reconciles planned Garmin workouts and Calendar events. Garmin workout edits apply to structured workouts delivered via Garmin Connect. Completed activity records are used for planning.

| Race | Date | Location |
| --- | --- | --- |
| B — 2XU Race 2, Olympic | Sunday 10 January 2027 | St Kilda |
| A — 2XU Race 3, Olympic | Sunday 7 February 2027 | Sandringham |
| Half Ironman target | Sunday 21 March 2027 | |

The 12-week block runs from 7 December 2026 through 28 February 2027. A three-week 70.3 lead-in continues to the March target date. Both 2XU race dates are confirmed. [AusTriathlon Race 2](https://www.triathlon.org.au/events/2xu-triathlon-series-race-2-5/) · [AusTriathlon Race 3](https://www.triathlon.org.au/events/2xu-triathlon-series-race-3-4/)

The default template uses Friday pool swim at 6:30 am and Saturday run club at 8:30 am Melbourne time. Friday has two morning alternatives. Weekdays and Sunday have fallback times. Existing exercise events are ignored for availability using the configurable `exercise_title_pattern`. A matching existing 2XU race already on the calendar satisfies the race entry. The job manages its own training entries, so an exercise appointment already on the calendar can overlap the corresponding managed workout.

The reference plans inform progressive endurance, controlled race-effort intervals, swim sighting practice, bike-to-run bricks and tapered race weeks. The first weekend ride targets 65 minutes. The lead-in includes a 120-minute long ride and a 2,000 m pool session before tapering. These are baseline targets. Sustained increases in logged training can raise the load, while recent gaps and unusually long sessions can reduce it. Optionally add a `setback_until` object to the local config with a sport key such as `running` and an ISO date. That discipline pauses through that date and returns with an easy week.

The job credits a comparable Garmin activity toward the same week's plan even if it was completed on a different day. It can move one missed session into an open day in the same training phase. If Sunday is blocked, it tries Thursday for the long ride and paired transition run. A moved session still needs a free Calendar slot, and the job skips make-up work that would crowd the week or fall within two days of a race. The pool length and preferred times are configurable. Future workouts are recalculated from tomorrow onward. Race milestones are in Google Calendar, and the Garmin output is structured swim, bike and run sessions.

Move or resize a managed workout in Google Calendar to hold its new start time. A move alone leaves adaptive duration in effect. A resize holds the new duration and scales the timed run and bike steps. Pool workouts keep their prescribed distance sets. Deleting a managed workout from Calendar skips that workout and removes its future Garmin schedule. This tracking starts once the revised connector has published a workout. Garmin Connect schedules a date, while the time of day is shown in Google Calendar. Other busy Calendar entries still affect automatic placement.

Workout names start with the block length, week number, sport and slot number for that sport. For example, `12.01.Bike.01` is the first bike slot in week one of the 12-week block. The three-week March lead-in uses `03`. The name prefix follows the original slot when it moves.

The title shows active workout minutes. Calendar reserves 25 minutes on either side of pool swims for travel and changing. Runs and rides reserve 10 minutes on either side for up to 45 active minutes, 15 for up to 75, and 20 for longer workouts. A bike-to-run brick has preparation before the ride, one five-minute transition, and recovery after the run. The full booking is checked for availability, and its description shows the active time. Preferred swim and club times refer to the active start.

Each contiguous bike-to-run brick is one Google Calendar booking and one Garmin Connect multisport workout. Garmin keeps the ride and run targets in their own segments with the transition enabled. The Training display still tracks each leg separately. To invite a guest to managed calendar events, set `google_calendar_guest` in the private config on the BS5C.

Pool workouts and open-water pool fallbacks use 100 m steps, including warm-up and cool-down. In a 50 m pool each repeat is two lengths. The longer pool workout defaults to Friday morning. The planner uses repeated manual edits to the same workout slot across at least two weeks as day preferences. It preserves individually pinned bookings and checks availability before applying a preference. Long rides use weekends by default. A weekday can be considered when the calendar marks it as a day off or when it is listed in the private `long_ride_days_off` setting as an ISO date. Calendar conflicts still apply.

## Race estimates

Open System → Training, press GO to open the week's workouts, then press GO on Training estimates. The wheel selects Sprint, Olympic, or Half Ironman. Each graph shows estimates through the selected week's end. The sync keeps up to 12 weeks of daily estimates in the BS5C's private state and seeds the graph from Garmin's daily Race Predictor and activities when those are available.

The run uses Garmin's matching 5K, 10K, or half-marathon prediction. The model adds a bike-to-run adjustment and combines it with pace from comparable recorded swims and rides and fixed allowances for T1 and T2. It favours open-water swims when available and widens the planning range when the workouts used are short, sparse, variable, or old. The ranges are planning scenarios for a standard course with typical conditions. [Garmin Race Predictor](https://www.garmin.com/en-US/blog/fitness/free-race-day-features-on-your-garmin-running-smartwatch/) · [Open-water versus pool performance](https://doi.org/10.1111/sms.14702) · [Cycling effort and subsequent run performance](https://pubmed.ncbi.nlm.nih.gov/23347994/) · [Triathlon splits by distance](https://doi.org/10.3389/fphys.2021.654552)

The off-bike run adjustment starts at 5%, 8%, and 12% for Sprint, Olympic, and Half Ironman. It gradually learns from at least three comparable bricks at each distance, matching each run to a standalone run by heart rate, distance, terrain and waking readiness when available. Garmin multisport recordings and separate ride/run recordings with a transition of up to 20 minutes are supported. The service uses the waking Training Readiness that Garmin derives in part from sleep, HRV and recovery time. With enough matched low- and normal-readiness standalone runs, it can add a separate adjustment on low-readiness days. With sparse evidence, low readiness only widens the slow end of the range. Garmin's standalone prediction remains the fitness baseline. [Garmin Training Readiness](https://www8.garmin.com/manuals/webhelp/GUID-A315BE5B-E191-4238-9712-D9C368997ADB/EN-US/GUID-C21BE0C8-A08E-4DA1-B6C6-2E0E2DDDB372.html)

## Training level

Training level opens from the weekly workout list. Turn the wheel to switch between performance and recovery metrics and physical stats. The baseline is the highest recorded swim, ride and run volume over 28 consecutive days in the eight weeks before the 2026 70.3. The current window is the latest 28 days. The sync detects a single matching Garmin multisport race in 2026. Set the private `training_level_race_date` ISO date if more than one race matches. Typical paces and wellness metrics use medians, and the off-bike slowdown uses matched Garmin brick and standalone runs. Missing readings stay blank on the chart and show `No reading`. The comparison stays in the private BS5C snapshot.

## Strength scheduling preview

The optional `strength_preview` uses the Sunday pace checkpoint to look for three gym visits on distinct days in the next training week. It keeps the triathlon bookings and their buffers clear and reports whether at least one visit fits. Set duration, buffers and candidate times in the private config. With preview enabled, an applying sync writes the suggestions to `strength-preview.json` in the private BS5C state. This scaffold produces booking windows only. It publishes no gym events or workouts.

The revised build targets a peak around nine to nine and a half active hours in the week ending 7 March, with a 185-minute ride and a 35-minute transition run if recent work supports those durations. The two Olympic race weeks replace the normal hard sessions. Selected weeks separate Tuesday quality running and Thursday bike race-effort blocks. The Geelong taper reduces volume and retains brief race-effort efforts. Selected second swims are scheduled as supervised open-water sessions, with pool sets in the Calendar description and a Garmin Calendar note. Open-water bookings do not imply a group has been booked.

Use the optional `non_blocking_all_day_titles` setting for exact names of calendar reminders that occupy an all-day slot but should not block training. Timed events with the same names remain busy.

In System → Training, the BS5C shows weekly completion by sport, active time, four-week trend, upcoming workout and race. Plan execution averages completed time or swim distance as a percentage of the matched target, capped at 100% per workout. The dashboard reads a private snapshot refreshed by the hourly sync and available only in the local kiosk.

Turn the wheel on the Training overview to browse the campaign and recorded Garmin weeks. GO opens that week's list, and GO again opens the selected workout's target, steps, recorded results and forecast. Use LEFT to go back. The first sync backfills the available swim, bike and run history from up to one year before the campaign. New weeks are kept in the on-device archive.

The first successful hourly sync each Melbourne day refreshes the weather using Open-Meteo. It checks active workout times through seven days ahead and flags rain risk, thunderstorms, strong gusts and heat in the dashboard. It uses Melbourne city coordinates by default, with optional latitude and longitude in a `weather_location` object. The forecast is regional and cannot assess open-water conditions. Weather flags leave the schedule in place. [Open-Meteo forecast documentation](https://open-meteo.com/en/docs)

The starting speed references are 1:55/100 m for swimming, 4:50/km for running and 27 km/h for cycling. Calendar, Garmin and the Training details show ranges appropriate to the prescribed step. Pool rests have no pace target. The optional `training_speeds` config sets the initial values in seconds per 100 m, seconds per km and km/h. The connector reviews the Monday–Sunday training week once, after 3 pm Melbourne time and after Sunday's last scheduled workout. Each sport needs eligible sessions on two distinct days before its reference changes. Race days and incompatible routes or modes are excluded, and changes are capped at 2 sec/100 m, 5 sec/km and 0.5 km/h per review.

Open `http://localhost/softarc/training-settings.html` on the BS5C. For a browser on another computer, forward a local port to the BS5C over SSH with `ssh -N -L 8780:127.0.0.1:80 thomas@<bs5c-host>` and open `http://localhost:8780/softarc/training-settings.html`. Settings saves apply on the next hourly sync. The default goals are a steady 1:40/100 m pool pace, 33 km/h at 70.3 bike effort, and a steady 4:20/km over 15–25 km. The easy-work targets are calibrated separately.

An automatic short-term reduction requires a completed session at least 20% above its matched planned active time (or planned distance for swims) and at least 24 hours of remaining Garmin recovery time measured after that session. The browser settings control both thresholds. Race tapers, scheduled post-race recovery and explicit setbacks still follow the plan.

Training references are Dermott Hayes’s 12-week *Conquer Your First 70.3!* (April 2020) and eight-week *Middle Prep in 8 Weeks!* (July 2017).

## Install on the BS5C

Copy this directory to the Pi or use the repository checkout there. Run these commands as the regular device user. The installer uses Python 3.12 or later in an isolated virtual environment. On Raspberry Pi OS Bookworm, use `uv` on PATH to provision Python 3.12 if the system only has Python 3.11. The installer preserves an existing local config.

```sh
cd ~/beosound5c/tools/triathlon-sync
bash install.sh
app="$HOME/.local/share/bs5c-triathlon"
"$app/venv/bin/python" "$app/sync.py" auth-garmin
```

Garmin sign-in prompts for your credentials and MFA on the device. The background job uses the local session file to refresh access. This connector uses the unofficial Python Garmin Connect client for personal account access. [Garmin client and methods](https://github.com/cyberjunky/python-garminconnect) · [Garmin official Training API](https://developer.garmin.com/gc-developer-program/enterprise/training-api/)

Enable the Google Calendar API in the same Google Cloud project that issues the Desktop app OAuth client. Google’s Personal mode supports a single account and avoids the seven-day refresh token expiry of External apps in Testing. Copy the OAuth client JSON to a private path on the BS5C. From your own computer, open the SSH session with loopback forwarding and use the printed URL in your browser. [Google Personal mode setup](https://support.google.com/cloud/answer/15544987) · [Google desktop OAuth](https://developers.google.com/identity/protocols/oauth2/native-app)

```sh
ssh -L 18765:127.0.0.1:18765 YOUR_BS5C_USER@beosound5c
app="$HOME/.local/share/bs5c-triathlon"
"$app/venv/bin/python" "$app/sync.py" auth-google "$HOME/.config/bs5c-triathlon/google-client.json"
"$app/venv/bin/python" "$app/sync.py" sync
```

`sync` reads live activity and calendar data and prints a preview. When the preview is right, apply it and enable the timer. User lingering lets it run without an SSH session. The timer skips the job while either account session file is missing.

```sh
"$app/venv/bin/python" "$app/sync.py" sync --apply
sudo loginctl enable-linger "$USER"
systemctl --user enable --now bs5c-triathlon.timer
systemctl --user list-timers bs5c-triathlon.timer
journalctl --user-unit=bs5c-triathlon.service -n 30
```

Account sessions live in `~/.local/state/bs5c-triathlon/`. Configuration lives in `~/.config/bs5c-triathlon/config.json`. To pause automatic updates, run `systemctl --user disable --now bs5c-triathlon.timer`. For an offline preview, run `python sync.py preview --as-of 2026-12-07` in this source directory.

## Home Assistant summary

On a BS5C already connected to Home Assistant's MQTT broker, install the optional publisher under the same account that runs the triathlon sync. It uses the system Python's `paho-mqtt` package and the BS5C's existing MQTT settings.

```sh
sudo install -D -m 644 training_ha.py /usr/local/lib/beosound5c/training_ha.py
sudo install -m 644 bs5c-training-ha@.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl start "bs5c-training-ha@$USER.service"
sudo systemctl enable --now "bs5c-training-ha@$USER.timer"
```

Add [the HomeMedia Markdown card](homemedia-training-card.yaml) in Home Assistant once MQTT discovers `sensor.bs5c_training_summary`. The publisher checks the local snapshot every ten minutes, publishes weekly totals and upcoming sessions, and reports the sensor unavailable if the snapshot is older than three hours.

The same publisher discovers `sensor.bs5c_training_graphs` for the HomeMedia Training subview. It sends the four-week activity totals, a compact current-week workout list, race estimate trends and splits, and the recorded Training level comparisons. The HomeMedia repository holds the Lovelace card and dashboard fragment. The publisher selects only the fields used by the graphs.
