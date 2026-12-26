"""Read-only MCP server for Garmin's official Connect Personal API.

The API key comes from Windows Credential Manager (see garmin_key.py); access
tokens are kept in memory only. The API itself offers no way to change data.
"""

import io
import json
import os
import threading
import time
import zipfile
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

import requests
from garmin_fit_sdk import Decoder, Stream
from garmin_personal_api import GarminPersonalApiClient, HttpError
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations

from garmin_key import exchange, stored_key

MAX_CHARS = 40_000
TOKEN_SECONDS = 23 * 3600  # Garmin's tokens last 24 hours
PAGE = 100
NOISE = {
    "id", "userProfilePK", "userProfilePk", "userProfileId", "userId", "uuid", "userInfoDto",
    "samplePk", "activityUUID", "activityUuid", "rulePK", "deviceMetaDataDTO", "deviceMetaData",
    "accessControlRuleDTO",
}
KEY_HELP = (
    "Garmin has no valid API key from this computer: none is stored, or it has expired or been "
    "revoked. The user must create one at https://connect.garmin.com/app/settings/personalApiToken "
    "and then run `uv run garmin_key.py` themselves, in a terminal, in the folder "
    f"{os.path.dirname(os.path.abspath(__file__))}. Never ask for the key in chat."
)
RATE_HELP = "Garmin is rate-limiting requests. Stop and try again later."

mcp = MCPServer(
    "garmin",
    instructions=(
        "The user's own Garmin Connect data through Garmin's official Personal API, read-only. "
        "Dates are YYYY-MM-DD, 'today' or 'yesterday'. Use garmin_trends for ranges instead of "
        "calling garmin_day repeatedly. Never retry after a rate-limit error."
    ),
    log_level="WARNING",
)
READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=True)

_lock = threading.Lock()
_client: GarminPersonalApiClient | None = None
_renew_at = 0.0


# --- session -----------------------------------------------------------------

def session(stale: GarminPersonalApiClient | None = None) -> GarminPersonalApiClient:
    """A client with a live token; a new token is requested when the old one is stale."""
    global _client, _renew_at
    with _lock:
        if _client is None or _client is stale or time.time() >= _renew_at:
            key = stored_key()
            if not key:
                raise ToolError(KEY_HELP)
            try:
                token = exchange(key)
            except HttpError as e:
                if e.status_code == 429:
                    raise ToolError(RATE_HELP) from e
                if e.status_code < 500:
                    raise ToolError(KEY_HELP) from e
                raise ToolError(f"Garmin's sign-in is unavailable (HTTP {e.status_code}).") from e
            _client = GarminPersonalApiClient(token)
            _renew_at = time.time() + TOKEN_SECONDS
        return _client


def fetch(method: str, *args: Any, **kwargs: Any) -> Any:
    """Call one client method, turning failures into readable tool errors."""
    try:
        client = session()
        try:
            return getattr(client, method)(*args, **kwargs)
        except HttpError as e:
            if e.status_code != 401:
                raise
            return getattr(session(stale=client), method)(*args, **kwargs)
    except HttpError as e:
        if e.status_code == 401:
            raise ToolError(KEY_HELP) from e
        if e.status_code == 429:
            raise ToolError(RATE_HELP) from e
        if e.status_code == 404:
            return None
        raise ToolError(f"Garmin request {method} failed: HTTP {e.status_code} "
                        f"{e.response_text[:200]}") from e
    except requests.RequestException as e:
        raise ToolError(f"Could not reach Garmin: {type(e).__name__}") from e


def in_chunks(method: str, first: str, last: str, days: int) -> list[Any]:
    """Garmin caps the length of a range, so split longer ones. One result per request."""
    results: list[Any] = []
    start, end = date.fromisoformat(first), date.fromisoformat(last)
    while start <= end:
        stop = min(start + timedelta(days=days - 1), end)
        results.append(fetch(method, start.isoformat(), stop.isoformat()))
        start = stop + timedelta(days=1)
    return results


def gather(calls: dict[str, Callable[[], Any]]) -> dict[str, Any]:
    """Run several queries; one failing metric must not hide the others."""
    out: dict[str, Any] = {}
    errors: dict[str, str] = {}
    for name, call in calls.items():
        try:
            value = clean(call())
            # Say it outright: a silently absent metric reads like a failure.
            out[name] = "no data recorded" if value in (None, {}, []) else value
        except ToolError as e:
            if str(e) in (KEY_HELP, RATE_HELP):
                raise
            errors[name] = str(e)
    if errors:
        out["errors"] = errors
    return out


# --- shaping -----------------------------------------------------------------

def day(value: str | None) -> str:
    if value in (None, "", "today"):
        return date.today().isoformat()
    if value == "yesterday":
        return (date.today() - timedelta(days=1)).isoformat()
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as e:
        raise ToolError(f"Not a date: {value!r}. Use YYYY-MM-DD, 'today' or 'yesterday'.") from e


def period(start: str, end: str | None) -> tuple[str, str]:
    first, last = day(start), day(end)
    if first > last:
        raise ToolError(f"start {first} is after end {last}")
    return first, last


def clean(value: Any) -> Any:
    """Drop empty values and account-identifier noise."""
    if isinstance(value, dict):
        items = ((k, clean(v)) for k, v in value.items() if k not in NOISE)
        return {k: v for k, v in items if v is not None and v != {} and v != []}
    if isinstance(value, list):
        return [clean(v) for v in value]
    return value


def shorten(value: Any, cap: int) -> Any:
    """Cut long lists to `cap` items and say so; sample series are thinned evenly."""
    if isinstance(value, dict):
        return {k: shorten(v, cap) for k, v in value.items()}
    if not isinstance(value, list):
        return value
    total = len(value)
    if total <= cap:
        return [shorten(v, cap) for v in value]
    if isinstance(value[0], dict):
        kept, how = value[:cap], "first"
    else:
        kept, how = [value[i * total // cap] for i in range(cap)], "evenly spaced"
    return [*(shorten(v, cap) for v in kept), f"[TRUNCATED: {how} {cap} of {total} items]"]


def render(data: Any) -> str:
    def dump(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)

    data = clean(data)
    text = dump(data)
    for cap in (365, 100, 40, 15, 5):
        if len(text) <= MAX_CHARS:
            return text
        text = dump(shorten(data, cap))
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS] + " [TRUNCATED: response too large, ask for a smaller range]"
    return text


def pick(source: Any, *keys: str) -> dict[str, Any]:
    return {k: source[k] for k in keys if k in source} if isinstance(source, dict) else {}


def slim_activity(a: dict[str, Any]) -> dict[str, Any]:
    out = pick(
        a, "activityId", "activityName", "startTimeLocal", "distance", "duration",
        "movingDuration", "elevationGain", "averageSpeed", "averageHR", "maxHR", "calories",
        "avgPower", "normPower", "averageRunningCadenceInStepsPerMinute",
        "aerobicTrainingEffect", "anaerobicTrainingEffect", "trainingEffectLabel",
        "activityTrainingLoad", "vO2MaxValue", "totalSets", "totalReps", "locationName", "isPR",
        "fastestSplit_1000", "fastestSplit_5000", "fastestSplit_10000", "fastestSplit_21098",
        "fastestSplit_42195",
    )
    out["type"] = (a.get("activityType") or {}).get("typeKey")
    return {k: round(v, 2) if isinstance(v, float) else v for k, v in out.items()}


def slim_sleep(dto: Any) -> dict[str, Any]:
    if not isinstance(dto, dict) or not dto.get("sleepTimeSeconds"):
        return {}
    out = {k: v for k, v in dto.items()
           if not isinstance(v, (dict, list)) and "Timestamp" not in k}
    for name, key in (("asleepLocal", "sleepStartTimestampLocal"), ("awakeLocal", "sleepEndTimestampLocal")):
        stamp = dto.get(key)
        if str(stamp).isdigit():  # epoch ms already shifted to local time
            stamp = datetime.fromtimestamp(int(stamp) / 1000, UTC).strftime("%Y-%m-%d %H:%M")
        out[name] = stamp
    scores = dto.get("sleepScores") or {}
    out["scores"] = {k: pick(v, "value", "qualifierKey") for k, v in scores.items()}
    return out


def slim_day(row: dict[str, Any]) -> dict[str, Any]:
    movement = row.get("movement") or {}
    return {
        "date": row.get("calendarDate"),
        "steps": pick(movement.get("steps"), "value", "goal", "distanceInMeters"),
        "floors": (movement.get("floorsAscended") or {}).get("value"),
        "calories": pick(row.get("calories"), "burnedActive", "burnedTotal"),
        "heartRate": pick(row.get("heartRate"), "minValue", "maxValue", "restingValue"),
        "intensityMinutes": pick(row.get("intensityMinutes"), "moderate", "vigorous"),
        "stress": pick(row.get("stress"), "avgLevel", "maxLevel"),
        "bodyBattery": pick(row.get("bodyBattery"), "minValue", "maxValue", "chargedValue", "drainedValue"),
    }


def daily_summaries(first: str, last: str) -> list[dict[str, Any]]:
    return [slim_day(row) for part in in_chunks("get_daily_summaries", first, last, 365)
            for row in (part or {}).get("data") or []]


def one_field(first: str, last: str, field: str) -> list[dict[str, Any]]:
    return [{"date": r["date"], field: r[field]} for r in daily_summaries(first, last) if r[field]]


def weights(first: str, last: str) -> list[dict[str, Any]]:
    """Latest weigh-in of each day, converted from Garmin's grams."""
    rows = []
    for part in in_chunks("get_weight_measurements", first, last, 364):
        for row in (part or {}).get("dailyWeightSummaries") or []:
            w = row.get("latestWeight") or {}
            rows.append({
                "date": row.get("summaryDate"),
                "weightKg": round(w["weight"] / 1000, 2) if w.get("weight") else None,
                "muscleKg": round(w["muscleMass"] / 1000, 2) if w.get("muscleMass") else None,
                **pick(w, "bmi", "bodyFat", "bodyWater"),
            })
    return sorted(rows, key=lambda r: r["date"] or "")


def flat(parts: list[Any]) -> list[Any]:
    return [row for part in parts for row in part or []]


def activities(first: str, last: str, activity_type: str | None = None) -> list[dict[str, Any]]:
    rows: dict[Any, dict[str, Any]] = {}
    start = 0
    while True:
        page = fetch("search_activities", start=start, limit=PAGE, start_date=first, end_date=last,
                     activity_type=activity_type) or []
        rows |= {a["activityId"]: a for a in page}
        if len(page) < PAGE:
            return list(rows.values())
        start += PAGE


def fit_details(archive: bytes) -> dict[str, Any]:
    """Laps and time in heart-rate zones, read from the original activity file."""
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        name = next((n for n in z.namelist() if n.lower().endswith(".fit")), None)
        if name is None:
            return {}
        raw = z.read(name)
    messages, _ = Decoder(Stream.from_byte_array(bytearray(raw))).read()
    laps = [
        {"lap": i} | {
            k: round(v, 2) if isinstance(v, float) else v
            for k, v in pick(
                lap, "total_distance", "total_timer_time", "avg_heart_rate", "max_heart_rate",
                "enhanced_avg_speed", "avg_running_cadence", "avg_power", "total_ascent",
                "total_descent", "intensity",
            ).items()
        }
        for i, lap in enumerate(messages.get("lap_mesgs", []), 1)
    ]
    session_zones = next((m for m in messages.get("time_in_zone_mesgs", [])
                          if m.get("reference_mesg") in ("session", 18)), {})
    seconds = session_zones.get("time_in_hr_zone") or []
    bounds = session_zones.get("hr_zone_high_boundary") or []
    # The first entry is the time below zone 1; zone N starts at bounds[N-1].
    zones = [{"zone": i, "from_bpm": bounds[i - 1], "seconds": round(seconds[i])}
             for i in range(1, min(len(seconds), len(bounds) + 1, 6))]
    return {"laps": laps, "hr_zones": zones}


# --- tools -------------------------------------------------------------------

@mcp.tool(annotations=READ_ONLY)
def garmin_day(date: str = "today") -> str:
    """One day's health overview: steps, calories, heart rate, stress, Body Battery, sleep,
    HRV and that day's activities. Sleep is filed under the wake-up date. Durations are
    seconds, distances metres."""
    d = day(date)
    return render({"date": d} | gather({
        "summary": lambda: next(iter(daily_summaries(d, d)), None),
        "sleep": lambda: slim_sleep(fetch("get_daily_sleep", d)),
        "hrv": lambda: (fetch("get_daily_hrv", d) or {}).get("hrvSummary"),
        "activities": lambda: [slim_activity(a) for a in activities(d, d)],
    }))


TRENDS: dict[str, Callable[[str, str], Any]] = {
    "daily_summary": daily_summaries,
    "steps": lambda a, b: one_field(a, b, "steps"),
    "resting_hr": lambda a, b: one_field(a, b, "heartRate"),
    "stress": lambda a, b: one_field(a, b, "stress"),
    "body_battery": lambda a, b: one_field(a, b, "bodyBattery"),
    "intensity_minutes": lambda a, b: one_field(a, b, "intensityMinutes"),
    "calories": lambda a, b: one_field(a, b, "calories"),
    "sleep": lambda a, b: [s for s in map(slim_sleep, flat(
        in_chunks("get_daily_sleep_summaries", a, b, 31))) if s],
    "hrv": lambda a, b: [pick(s, "calendarDate", "lastNightAvg", "weeklyAvg", "lastNight5MinHigh", "status")
                         for part in in_chunks("get_daily_hrv_summaries", a, b, 90)
                         for s in (part or {}).get("hrvSummaries") or []],
    "vo2max": lambda a, b: flat(in_chunks("get_daily_vo2_max", a, b, 90)),
    "weight": weights,
    "hydration": lambda a, b: flat(in_chunks("get_daily_hydration", a, b, 31)),
}
Metric = Literal[
    "daily_summary", "steps", "resting_hr", "stress", "body_battery", "intensity_minutes",
    "calories", "sleep", "hrv", "vo2max", "weight", "hydration",
]


@mcp.tool(annotations=READ_ONLY)
def garmin_trends(metrics: list[Metric], start: str, end: str = "today") -> str:
    """Day-by-day values of one or more metrics over a date range. Ask only for the metrics
    needed. daily_summary combines steps, calories, heart rate, stress and Body Battery in one
    request, but is large: for more than about 90 days use the single metrics. Days the watch
    was not worn are missing or empty, not zero."""
    first, last = period(start, end)
    return render({"start": first, "end": last}
                  | gather({m: (lambda m=m: TRENDS[m](first, last)) for m in metrics}))


@mcp.tool(annotations=READ_ONLY)
def garmin_activities(start: str, end: str = "today", activity_type: str | None = None) -> str:
    """Activities in a date range, newest first, with key figures, activityId and totals per
    type. The totals always cover every activity, even if the list is cut. activity_type:
    running, cycling, swimming, walking, hiking, multi_sport, fitness_equipment or other.
    Distance is metres, duration seconds, averageSpeed m/s. fastestSplit_N is the quickest
    N metres within that activity, in seconds."""
    first, last = period(start, end)
    rows = [slim_activity(a) for a in activities(first, last, activity_type)]
    totals: dict[str, dict[str, float]] = {}
    for r in rows:
        t = totals.setdefault(r["type"] or "unknown", {"count": 0, "km": 0.0, "hours": 0.0})
        t["count"] += 1
        t["km"] += (r.get("distance") or 0) / 1000
        t["hours"] += (r.get("duration") or 0) / 3600
    for t in totals.values():
        t["km"], t["hours"] = round(t["km"], 2), round(t["hours"], 2)
    return render({"start": first, "end": last, "count": len(rows), "totals": totals, "activities": rows})


@mcp.tool(annotations=READ_ONLY)
def garmin_activity(activity_id: int) -> str:
    """Full detail of one activity: summary, laps, time in heart-rate zones and the planned
    workout if there was one. Distances are metres, durations seconds, speeds m/s. Running
    cadence in laps counts one leg: double it for steps per minute."""
    def original() -> dict[str, Any]:
        archive = fetch("download_activity", activity_id)
        try:
            return fit_details(archive) if archive else {}
        except Exception as e:  # damaged or unusual file: keep the rest of the answer
            raise ToolError(f"Could not read the activity file: {type(e).__name__}") from e

    result = gather({
        "activity": lambda: fetch("get_activity", activity_id),
        "file": original,
        "planned_workout": lambda: fetch("get_activity_workouts", activity_id),
    })
    return render(result)


@mcp.tool(annotations=READ_ONLY)
def garmin_fitness() -> str:
    """Current fitness: latest VO2 max, fitness age and heart-rate zones. Garmin's API has no
    training status, training readiness, race predictions or personal-record list."""
    today = day("today")
    start = (date.today() - timedelta(days=89)).isoformat()

    def vo2max() -> Any:
        rows = fetch("get_daily_vo2_max", start, today) or []
        return max(rows, key=lambda r: max((v or {}).get("calendarDate") or ""
                                           for v in [*r.values(), None] if isinstance(v, dict) or v is None),
                   default=None)

    return render({"date": today} | gather({
        "vo2max": vo2max,
        "fitness_age": lambda: fetch("get_fitness_age", today),
        "heart_rate_zones": lambda: fetch("get_heart_rate_zones"),
    }))


OTHER: dict[str, Callable[[str, str], Any]] = {
    "heart_rate_samples": lambda a, b: fetch("get_daily_heart_rate", a),
    "hrv_samples": lambda a, b: fetch("get_daily_hrv", a),
    "spo2": lambda a, b: fetch("get_daily_spo2", a),
    "food_log": lambda a, b: fetch("get_daily_food_logs", a),
    "menstrual_cycle": lambda a, b: fetch("get_menstrual_cycle_day_view", a, day("today")),
    "weight_goals": lambda a, b: fetch("get_effective_weight_goals", a, b),
    "health_snapshots": lambda a, b: fetch("get_wellness_activity_summaries", a, b),
    "profile_settings": lambda a, b: fetch("get_user_profile_settings"),
}
Dataset = Literal[
    "heart_rate_samples", "hrv_samples", "spo2", "food_log", "menstrual_cycle", "weight_goals",
    "health_snapshots", "profile_settings",
]


@mcp.tool(annotations=READ_ONLY)
def garmin_other(dataset: Dataset, date: str = "today", end: str | None = None) -> str:
    """Less common data. heart_rate_samples, hrv_samples, spo2, food_log and menstrual_cycle
    cover the single day `date`; weight_goals and health_snapshots cover `date` to `end`."""
    first, last = period(date, end or date)
    return render({"start": first, "end": last} | gather({dataset: lambda: OTHER[dataset](first, last)}))


if __name__ == "__main__":
    mcp.run()
