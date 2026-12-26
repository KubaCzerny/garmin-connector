---
name: garmin
description: Answer questions about the user's own Garmin Connect data - runs, rides and other activities, distance totals, laps, sleep, HRV, Body Battery, stress, resting heart rate, steps, weight, VO2 max, fitness age, hydration. Use for things like "how did I sleep", "analyse my last run", "how many km did I run this year", "compare this month with last", also in Czech ("jak jsem spal", "poslední běh", "kolik jsem naběhal"), and for setting up or repairing the Garmin connector. Not for Garmin products or watch settings in general.
---

# Garmin

Data comes from the local `garmin` MCP server, which uses Garmin's official, read-only Personal API. If its tools are deferred, load them all at once with ToolSearch query `garmin`.

## Choosing a tool

| Question | Tool |
|---|---|
| One day, "how am I today", last night's sleep | `garmin_day` |
| Change over time, comparisons, averages | `garmin_trends`, only the metrics needed |
| List or total of workouts | `garmin_activities`; use its `totals`, do not add up rows |
| One workout in depth, with laps | `garmin_activities` for the id, then `garmin_activity` |
| VO2 max, fitness age, heart-rate zones | `garmin_fitness` |
| SpO2, food log, samples within a day | `garmin_other` |

Call `garmin_trends` once for a whole range rather than looping over days; the API is rate-limited.

**Not available from this API:** training status, training load balance, training readiness, race predictions, Garmin's personal-record list, gear, badges, planned calendar. Say so if asked. Best times can be estimated from `fastestSplit_1000`, `_5000`, `_10000`, `_21098` and `_42195` in `garmin_activities`; call them the best recorded in the period checked, not official records.

## Reading the data

- Distances are metres, durations seconds, speeds m/s. Report km, h:mm:ss, and min/km for running or km/h for cycling. Weights are already kilograms.
- Running totals should include every type containing `running` (`running`, `trail_running`, `treadmill_running`, ...). Leave out `activity_type` and add the matching totals.
- A night's sleep belongs to the date the user woke up.
- Today's totals are partial. Leave today out of averages, or say it is included.
- Missing days usually mean the watch was not worn or not synced. Do not count them as zero, and say how many days an average covers.
- A `[TRUNCATED: ...]` marker means the list is incomplete. Never total or average it; ask for a smaller range.
- `no data recorded` means Garmin has nothing for that period. Say so instead of guessing.
- An `errors` entry means that request failed; the other metrics are still valid.

## Answering

Lead with the answer, then the few numbers behind it. Compare with the user's own baseline over recent weeks rather than population norms. Present sleep, stress and HRV scores as the watch's estimates. Do not diagnose; for worrying heart-rate or SpO2 values, suggest a doctor.

This is private health data for personal, non-commercial use: do not send it to other services or publish it unless the user asks for exactly that.

## When it fails

- **No valid API key** (none stored, expired or revoked): the user creates one at https://connect.garmin.com/app/settings/personalApiToken and stores it themselves, in a terminal. Never ask for or accept the key in chat, and never read it from Windows Credential Manager.

  ```powershell
  uv run --directory <path-to-garmin-mcp> garmin_key.py
  ```

  Keys last 30 days to one year; Garmin e-mails a reminder about a week before. The server picks up a new key without a restart. `--delete` removes the stored key.
- **Rate-limited:** stop and try again later.
- **Tools missing:** check that `claude mcp list` shows `garmin`, then start a new session.
