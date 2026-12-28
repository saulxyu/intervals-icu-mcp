"""Intervals.icu MCP server — wraps the Intervals.icu REST API."""

import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Any

import httpx
from dotenv import load_dotenv
from fastmcp import FastMCP

load_dotenv()

BASE_URL = "https://intervals.icu"
API_KEY = os.getenv("INTERVALS_ICU_API_KEY", "")
ATHLETE_ID = os.getenv("INTERVALS_ICU_ATHLETE_ID", "i0")

mcp = FastMCP(
    name="Intervals.icu",
    instructions=(
        "Tools for reading and writing athlete data via the Intervals.icu API. "
        "Most tools default to the configured athlete (INTERVALS_ICU_ATHLETE_ID). "
        "Use 'i0' (or '0') as athlete_id to reference the authenticated user. "
        "Running pace is stored as speed in m/s; tools that return pace add "
        "'*_min_km' fields alongside the raw values."
    ),
)


_READ_ONLY = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}

_IDEMPOTENT_WRITE = {
    "readOnlyHint": False,
    "destructiveHint": True,
    "idempotentHint": True,
    "openWorldHint": False,
}

_ADDITIVE_WRITE = {
    "readOnlyHint": False,
    "destructiveHint": False,
    "idempotentHint": False,
    "openWorldHint": False,
}


_PATH_ID_RE = re.compile(r"[A-Za-z0-9_-]+")


def _path_id(value: Any, name: str) -> str:
    """Validate a caller-supplied ID before it goes into a URL path.

    Only letters, digits, '-' and '_' are allowed: anything else (/, ?, #, ..)
    could escape the intended endpoint or inject query params.
    """
    v = str(value).strip()
    if not _PATH_ID_RE.fullmatch(v):
        raise ValueError(
            f"{name} must contain only letters, digits, '-' or '_'; got {value!r}"
        )
    return v


def _day(value: Any) -> str:
    """Validate a YYYY-MM-DD date before it goes into a URL path."""
    v = str(value).strip()
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
            raise ValueError
        date.fromisoformat(v)
    except ValueError:
        raise ValueError(
            f"day must be a date in YYYY-MM-DD format; got {value!r}"
        ) from None
    return v


def _aid(athlete_id: str) -> str:
    """Normalise and validate the athlete ID for URLs.

    The API answers 403 for 'i0' but accepts '0' as the authenticated athlete,
    so 'i0' (the documented self-reference) is mapped to '0'.
    """
    aid = "0" if athlete_id.strip().lower() == "i0" else athlete_id.strip()
    return _path_id(aid, "athlete_id")


def _client() -> httpx.Client:
    if not API_KEY:
        raise RuntimeError("INTERVALS_ICU_API_KEY is not set")
    return httpx.Client(
        base_url=BASE_URL,
        auth=("API_KEY", API_KEY),
        headers={"Accept": "application/json"},
        timeout=30,
    )


def _clean(params: dict | None) -> dict | None:
    """Drop None/"" values so optional filters are never sent as empty query params."""
    if params is None:
        return None
    return {k: v for k, v in params.items() if v is not None and v != ""}


def _json_or_status(r: httpx.Response) -> Any:
    """Return the JSON body, or a status dict when the API answers with an empty body."""
    if not r.content:
        return {"status": "ok", "code": r.status_code}
    return r.json()


def _get(path: str, params: dict | None = None) -> Any:
    with _client() as c:
        r = c.get(path, params=_clean(params))
        r.raise_for_status()
        return r.json()


def _post(path: str, json: Any = None, data: Any = None, files: Any = None) -> Any:
    with _client() as c:
        r = c.post(path, json=json, data=data, files=files)
        r.raise_for_status()
        return _json_or_status(r)


def _put(path: str, json: Any, params: dict | None = None) -> Any:
    with _client() as c:
        r = c.put(path, json=json, params=_clean(params))
        r.raise_for_status()
        return _json_or_status(r)


def _delete(path: str) -> dict:
    with _client() as c:
        r = c.delete(path)
        r.raise_for_status()
        return {"status": "deleted", "code": r.status_code}


def _csv(values: list | None) -> str | None:
    """Join a list into the comma-separated form the API expects for array params."""
    if not values:
        return None
    return ",".join(str(v) for v in values)


# ── Pace helpers ──────────────────────────────────────────────────────────────
# The API stores running pace as speed in metres per second. These helpers add
# min/km strings next to the raw values so the caller doesn't have to convert.


def _mps_to_pace(mps: float | None) -> str | None:
    """Convert metres/second to a 'm:ss' min/km string (None for missing/zero)."""
    return _secs_per_km_to_pace(1000 / mps) if mps and mps > 0 else None


def _secs_per_km_to_pace(secs: float | None) -> str | None:
    if not secs or secs <= 0:
        return None
    s = round(secs)
    return f"{s // 60}:{s % 60:02d}"


def _pace_to_mps(pace: str) -> float:
    """Parse 'm:ss' or 'm:ss/km' (min/km) into metres/second."""
    text = pace.strip().lower().removesuffix("/km").strip()
    m = re.fullmatch(r"(\d+):([0-5]?\d(?:\.\d+)?)", text)
    if not m:
        raise ValueError(
            f"Pace must look like '4:55' (min/km, seconds 0-59), got {pace!r}"
        )
    total = int(m.group(1)) * 60 + float(m.group(2))
    # Sanity range for running paces; catches slips like '0:30' for '4:30'.
    if not 120 <= total <= 900:
        raise ValueError(
            f"Pace {pace!r} is outside the plausible running range 2:00-15:00/km; check the value"
        )
    return 1000 / total


_SPEED_KEYS = (
    "average_speed",
    "min_speed",
    "max_speed",
    "gap",
    "pace",
    "threshold_pace",
)


def _add_paces(obj: Any, keys: tuple[str, ...] = _SPEED_KEYS) -> Any:
    """Add '<key>_min_km' next to every m/s speed field found in a dict (in place)."""
    if isinstance(obj, dict):
        for k in keys:
            v = obj.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                obj[f"{k}_min_km"] = _mps_to_pace(v)
    return obj


# ── Activities ────────────────────────────────────────────────────────────────


@mcp.tool(annotations=_READ_ONLY)
def list_activities(
    oldest: str,
    newest: str | None = None,
    athlete_id: str = ATHLETE_ID,
    fields: list[str] | None = None,
    limit: int | None = None,
    route_id: int | None = None,
) -> Any:
    """List activities for an athlete within a date range, newest first.

    Full activity objects are large (~150 fields each). Pass `fields` to keep
    only what you need, e.g. ["id", "start_date_local", "type", "name",
    "distance", "moving_time", "average_heartrate", "pace", "gap", "decoupling"].

    Args:
        oldest: Start date (YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS).
        newest: End date (YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS). Optional.
        athlete_id: Athlete ID (defaults to configured athlete; use 'i0' for self).
        fields: Field names to include in each activity (null values are dropped).
        limit: Return at most this many activities.
        route_id: Only return activities on this route (see an activity's route_id).
    """
    params = {
        "oldest": oldest,
        "newest": newest,
        "fields": _csv(fields),
        "limit": limit,
        "route_id": route_id,
    }
    return _get(f"/api/v1/athlete/{_aid(athlete_id)}/activities", params=params)


@mcp.tool(annotations=_READ_ONLY)
def get_activity(activity_id: str, intervals: bool = False) -> Any:
    """Get a single activity by ID, with its summary stats.

    With intervals=True the response includes icu_intervals (laps / detected
    intervals with avg HR, pace, decoupling, start_index/end_index). For data
    inside a run, use get_activity_streams (time series) or get_interval_stats
    (stats for an arbitrary index range).

    Args:
        activity_id: The activity ID.
        intervals: If True, include interval/lap data.
    """
    return _get(
        f"/api/v1/activity/{_path_id(activity_id, 'activity_id')}",
        params={"intervals": intervals},
    )


# ── Activity analysis ─────────────────────────────────────────────────────────

# Streams whose values accumulate (time, distance): each bucket reports the value
# at its first sample so it lines up with the bucket's start index.
_CUMULATIVE_STREAMS = {"time", "distance"}
# Speed streams (m/s): a parallel '<type>_min_km' array is added.
_SPEED_STREAMS = {"velocity_smooth", "ga_velocity"}
_MAX_STREAM_POINTS = 2000


# Streams that need fixed precision instead of _round's magnitude-based rule.
_STREAM_DIGITS = {"latlng": 6}


def _round(v: float, digits: int | None = None) -> float:
    if digits is not None:
        return round(v, digits)
    return round(v, 3) if abs(v) < 10 else round(v, 1)


def _bucket_value(
    values: list, start: int, end: int, cumulative: bool, digits: int | None = None
) -> float | None:
    if cumulative:
        for v in values[start:end]:
            if isinstance(v, (int, float)):
                return _round(v, digits)
        return None
    nums = [
        v
        for v in values[start:end]
        if isinstance(v, (int, float)) and not isinstance(v, bool)
    ]
    return _round(sum(nums) / len(nums), digits) if nums else None


@mcp.tool(annotations=_READ_ONLY)
def get_activity_streams(
    activity_id: str,
    types: list[str],
    start_index: int | None = None,
    end_index: int | None = None,
    resample_secs: int = 10,
) -> dict:
    """Get an activity's time-series data (streams), downsampled into compact parallel arrays.

    Use this to look inside a run: HR drift over time, whether easy running
    stayed under a Z2 HR ceiling, pace vs HR through a long run. For summary
    stats over a section, prefer get_interval_stats (one call, no arrays). For
    laps/detected intervals, use get_activity(intervals=True).

    Samples are averaged into buckets of `resample_secs` seconds (by the time
    stream). Cumulative streams (time, distance) report the value at the
    bucket's first sample. The returned `index` array holds each bucket's first
    raw sample index; these indices are the ones get_interval_stats and
    find_best_efforts expect. Speed streams (velocity_smooth, m/s) get a
    parallel '<type>_min_km' array. Buckets grow automatically if the result
    would exceed 2000 points.

    Common types: heartrate, velocity_smooth (m/s), distance (m), time (s),
    altitude, fixed_altitude, cadence, watts, ga_velocity (grade-adjusted speed,
    if present). get_activity lists what an activity has in `stream_types`.

    Args:
        activity_id: The activity ID.
        types: Streams to return, e.g. ["heartrate", "velocity_smooth", "distance"].
        start_index: First raw sample to include (inclusive). Optional.
        end_index: Last raw sample to include (exclusive). Optional.
        resample_secs: Bucket size in seconds (default 10). 1 = no downsampling.
    """
    if not types:
        raise ValueError("types is required, e.g. ['heartrate', 'velocity_smooth']")
    wanted = list(dict.fromkeys(types))
    request_types = wanted if "time" in wanted else [*wanted, "time"]
    raw = _get(
        f"/api/v1/activity/{_path_id(activity_id, 'activity_id')}/streams",
        params={"types": _csv(request_types)},
    )
    streams = {s["type"]: s for s in raw if s.get("type")}
    time_data = (streams.get("time") or {}).get("data") or []
    n_total = len(time_data) or max((len(s.get("data") or []) for s in raw), default=0)

    lo = max(0, start_index or 0)
    hi = min(n_total, end_index if end_index is not None else n_total)
    if lo >= hi:
        raise ValueError(
            f"Empty range: start_index={lo}, end_index={hi}, samples={n_total}"
        )

    # Choose bucket boundaries on the time stream so pauses don't distort buckets.
    step = max(1, int(resample_secs))
    # Origin = first numeric time in the slice; no numeric time -> index-based buckets.
    t0 = next((t for t in time_data[lo:hi] if isinstance(t, (int, float))), None)
    while True:
        starts: list[int] = []
        if t0 is not None:
            last_bucket = None
            for i in range(lo, hi):
                t = time_data[i]
                b = (
                    int((t - t0) // step)
                    if isinstance(t, (int, float))
                    else last_bucket
                )
                # Always open a bucket at lo so leading null-time samples aren't dropped.
                if i == lo or b != last_bucket:
                    starts.append(i)
                    last_bucket = b
        else:
            starts = list(range(lo, hi, step))
        if len(starts) <= _MAX_STREAM_POINTS:
            break
        step *= 2
    bounds = list(zip(starts, starts[1:] + [hi], strict=True))

    result: dict[str, Any] = {
        "activity_id": activity_id,
        "original_samples": n_total,
        "range_samples": hi - lo,
        "start_index": lo,
        "end_index": hi,
        "resample_secs": step,
        "points": len(bounds),
        "index": starts,
    }
    missing = []
    for t in wanted:
        s = streams.get(t)
        if not s or not s.get("data"):
            missing.append(t)
            continue
        cumulative = t in _CUMULATIVE_STREAMS
        digits = _STREAM_DIGITS.get(t)
        result[t] = [
            _bucket_value(s["data"], a, b, cumulative, digits) for a, b in bounds
        ]
        if s.get("data2"):
            result[f"{t}_2"] = [
                _bucket_value(s["data2"], a, b, cumulative, digits) for a, b in bounds
            ]
        if t in _SPEED_STREAMS:
            result[f"{t}_min_km"] = [_mps_to_pace(v) for v in result[t]]
    if missing:
        result["missing_streams"] = missing
    return result


@mcp.tool(annotations=_READ_ONLY)
def get_interval_stats(activity_id: str, start_index: int, end_index: int) -> Any:
    """Compute interval-style stats for any slice of an activity.

    Returns the same fields as a detected interval: average/max HR, average
    speed and GAP (with min/km), decoupling, cadence, elevation, etc. Use it for
    HR drift at goal pace inside a rep, or decoupling over the steady part of a
    long run, without pulling the full streams.

    Indices are raw stream sample indices, the same ones in
    get_activity_streams' `index` array, find_best_efforts results and
    icu_intervals start_index/end_index. end_index is exclusive.

    Args:
        activity_id: The activity ID.
        start_index: First sample index (inclusive).
        end_index: Last sample index (exclusive).
    """
    data = _get(
        f"/api/v1/activity/{_path_id(activity_id, 'activity_id')}/interval-stats",
        params={"start_index": start_index, "end_index": end_index},
    )
    return _add_paces(data)


@mcp.tool(annotations=_READ_ONLY)
def find_best_efforts(
    activity_id: str,
    stream: str,
    distance: float | None = None,
    duration: int | None = None,
    count: int = 8,
    exclude_intervals: bool = False,
    start_index: int | None = None,
    end_index: int | None = None,
    min_value: float | None = None,
) -> Any:
    """Find the best (highest-average) efforts of a fixed distance or duration in one activity.

    E.g. stream="velocity_smooth", distance=1000 finds the fastest 1 km
    segments; stream="heartrate", duration=600 finds the highest-HR 10 minutes.
    Each effort has start_index/end_index (usable with get_interval_stats) and
    its average; for speed streams the average is also given in min/km. Use
    get_activity_pace_curve for the full best-pace curve.

    Args:
        activity_id: The activity ID.
        stream: Stream to search, e.g. "velocity_smooth", "heartrate", "watts".
        distance: Effort length in metres. Give exactly one of distance/duration.
        duration: Effort length in seconds. Give exactly one of distance/duration.
        count: Number of efforts to return (default 8).
        exclude_intervals: Ignore parts of the stream inside WORK intervals.
        start_index: First sample to consider. Optional.
        end_index: Last sample to consider (exclusive). Optional.
        min_value: Minimum average for each effort; efforts expand while above it.
    """
    if (distance is None) == (duration is None):
        raise ValueError("Give exactly one of distance (metres) or duration (seconds)")
    params = {
        "stream": stream,
        "distance": distance,
        "duration": duration,
        "count": count,
        "excludeIntervals": exclude_intervals or None,
        "startIndex": start_index,
        "endIndex": end_index,
        "minValue": min_value,
    }
    data = _get(
        f"/api/v1/activity/{_path_id(activity_id, 'activity_id')}/best-efforts",
        params=params,
    )
    for e in (data or {}).get("efforts") or []:
        if stream in _SPEED_STREAMS and isinstance(e.get("average"), (int, float)):
            e["average_min_km"] = _mps_to_pace(e["average"])
    return data


def _curve_paces(
    curve: dict, dists: list | None = None, secs_key: str = "values"
) -> None:
    """Add a parallel 'pace_min_km' array to a pace curve (seconds to cover each distance)."""
    dists = curve.get("distance") if dists is None else dists
    secs = curve.get(secs_key)
    if isinstance(dists, list) and isinstance(secs, list) and len(dists) == len(secs):
        curve["pace_min_km"] = [
            _secs_per_km_to_pace(s / (d / 1000)) if d and s else None
            for d, s in zip(dists, secs, strict=True)
        ]


@mcp.tool(annotations=_READ_ONLY)
def get_activity_pace_curve(activity_id: str, gap: bool = False) -> Any:
    """Get the best-pace curve for one activity: fastest time for each distance.

    Returns parallel arrays `distance` (m) and `values` (seconds to cover that
    distance), plus an added `pace_min_km`. For a specific distance's best
    segments with indices, use find_best_efforts; for season-wide curves and
    critical speed, use get_athlete_pace_curves.

    Args:
        activity_id: The activity ID.
        gap: Use grade-adjusted pace instead of actual pace.
    """
    data = _get(
        f"/api/v1/activity/{_path_id(activity_id, 'activity_id')}/pace-curve",
        params={"gap": True if gap else None},
    )
    _curve_paces(data)
    return data


@mcp.tool(annotations=_READ_ONLY)
def get_athlete_pace_curves(
    curves: list[str] | None = None,
    type: str = "Run",
    gap: bool = False,
    pm_type: str | None = "CS",
    fields: list[str] | None = None,
    include_curves: bool = False,
    newest: str | None = None,
    athlete_id: str = ATHLETE_ID,
) -> dict:
    """Get the athlete's best-pace curves over periods, with the critical speed (CS) model.

    Main use: track threshold over the season. Each curve gets a CS model
    (criticalSpeed in m/s and dPrime in metres, fitted to the curve), which is
    summarised in `pace_models` with CS converted to min/km and the distances
    the fit used. Check `input_distances_m` and r2: a fit on only two points
    has r2=1 by construction and is weak evidence.

    By default only the model summary and curve metadata are returned. Set
    include_curves=True for the full distance/values arrays (+ pace_min_km),
    or pass `fields` (dot paths like "list.paceModels") to choose exactly.
    For per-activity bests at chosen distances over a date range, use
    get_activity_pace_curves_range.

    Args:
        curves: Periods to return, e.g. ["42d"], ["s0"] (current season),
                ["s1"], ["1y"], ["all"], ["r.2026-10-01.2026-12-31"]. Default: last year.
        type: Sport (default "Run"). Needed for the CS model to be returned.
        gap: Use grade-adjusted pace curves.
        pm_type: Pace model; only "CS" exists. None to skip.
        fields: Raw field selection passed to the API (overrides include_curves).
        include_curves: Include the full curve arrays.
        newest: Treat this date (YYYY-MM-DD) as the end of the periods.
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    default_fields = fields is None and not include_curves
    if default_fields:
        fields = [
            "list.id",
            "list.label",
            "list.start_date_local",
            "list.end_date_local",
            "list.days",
            "list.type",
            "list.distance",
            "list.paceModels",
        ]
    elif fields is not None and "list.paceModels" not in fields:
        # The CS summary is the point of this tool; keep it whatever else is trimmed.
        fields = [*fields, "list.paceModels"]
    params = {
        "curves": _csv(curves),
        "type": type,
        "gap": True if gap else None,
        "pmType": pm_type,
        "fields": _csv(fields),
        "newest": newest,
    }
    data = _get(f"/api/v1/athlete/{_aid(athlete_id)}/pace-curves", params=params)

    summary = []
    for curve in data.get("list") or []:
        dists = curve.get("distance") or []
        for m in curve.get("paceModels") or []:
            cs = m.get("criticalSpeed")
            idx = m.get("inputPointIndexes") or []
            summary.append(
                {
                    "curve": curve.get("id"),
                    "label": curve.get("label"),
                    "period": [
                        curve.get("start_date_local"),
                        curve.get("end_date_local"),
                    ],
                    "model": m.get("type"),
                    "critical_speed_mps": cs,
                    "critical_speed_min_km": _mps_to_pace(cs),
                    "d_prime_m": m.get("dPrime"),
                    "r2": m.get("r2"),
                    "input_distances_m": [dists[i] for i in idx if i < len(dists)]
                    or None,
                }
            )
        if include_curves:
            _curve_paces(curve)
        elif default_fields:
            # distance was only fetched to label the CS fit points
            curve.pop("distance", None)
    result = {"pace_models": summary, **data}
    if not summary:
        result["note"] = (
            "No critical speed model was returned. The API only fits CS when `type` "
            "is set (e.g. 'Run') and the period has enough best efforts; try a "
            "longer period such as '90d' or 'all'."
        )
    return result


@mcp.tool(annotations=_READ_ONLY)
def get_activity_pace_curves_range(
    oldest: str,
    newest: str,
    distances: list[float] | None = None,
    type: str = "Run",
    gap: bool = False,
    athlete_id: str = ATHLETE_ID,
) -> dict:
    """Get each activity's best pace at chosen distances over a date range.

    Good for trends: e.g. distances=[1000, 5000, 10000] shows how each run's
    best 1k/5k/10k moved over a block. Returns `distances` and one curve per
    activity (newest first) with `secs` per distance and added `pace_min_km`.
    Pass distances; without them every standard distance is returned.

    Args:
        oldest: Start date (YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS).
        newest: End date, inclusive.
        distances: Distances in metres, e.g. [1000, 5000, 21097.5].
        type: Sport (default "Run").
        gap: Use grade-adjusted pace.
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    params = {
        "oldest": oldest,
        "newest": newest,
        "distances": _csv(distances),
        "type": type,
        "gap": True if gap else None,
    }
    data = _get(
        f"/api/v1/athlete/{_aid(athlete_id)}/activity-pace-curves", params=params
    )
    dists = data.get("distances") or []
    for curve in data.get("curves") or []:
        _curve_paces(curve, dists, secs_key="secs")
    return data


_ACTIVITY_SUMMARY_FIELDS = (
    "id",
    "start_date_local",
    "type",
    "name",
    "distance",
    "moving_time",
    "average_heartrate",
    "max_heartrate",
    "average_speed",
    "pace",
    "gap",
    "decoupling",
    "icu_training_load",
    "interval_summary",
)
_INTERVAL_FIELDS = (
    "id",
    "type",
    "label",
    "start_index",
    "end_index",
    "elapsed_time",
    "moving_time",
    "distance",
    "average_speed",
    "gap",
    "average_heartrate",
    "max_heartrate",
    "decoupling",
    "intensity",
    "zone",
    "average_cadence",
    "total_elevation_gain",
)


def _retry_after(resp: httpx.Response, attempt: int) -> float:
    """Seconds to wait before retrying a 429: the Retry-After header (capped at 10 s) or a backoff."""
    try:
        secs = float(resp.headers.get("Retry-After", ""))
    except ValueError:
        secs = 1 + attempt
    return min(max(secs, 0.0), 10.0)


def _pick(obj: dict, keys: tuple[str, ...]) -> dict:
    return {k: obj[k] for k in keys if obj.get(k) is not None}


@mcp.tool(annotations=_READ_ONLY)
def search_intervals(
    min_secs: int,
    max_secs: int,
    min_intensity: int,
    max_intensity: int,
    type: str = "PACE",
    min_reps: int | None = None,
    max_reps: int | None = None,
    limit: int | None = None,
    include_intervals: bool = False,
    athlete_id: str = ATHLETE_ID,
) -> dict:
    """Find past activities containing intervals of a given duration and intensity.

    E.g. threshold reps: min_secs=300, max_secs=1200, min_intensity=95,
    max_intensity=105, min_reps=3. Intensity is % of threshold for the chosen
    type. Returns matching ACTIVITIES (compact summaries, newest first), not the
    intervals themselves. Follow up with get_activity(intervals=True), or set
    include_intervals=True to also fetch every match's WORK intervals (one
    small parallel request per activity, with pace in min/km).

    If a PACE (or AUTO) search comes back empty, retry with type="HR": PACE
    search can return nothing even when matching reps exist.

    Args:
        min_secs: Minimum interval duration in seconds.
        max_secs: Maximum interval duration in seconds.
        min_intensity: Minimum intensity, % of threshold.
        max_intensity: Maximum intensity, % of threshold.
        type: Interval type: PACE (default), HR, POWER or AUTO (case-insensitive).
        min_reps: Minimum number of matching intervals per activity (API default 1).
        max_reps: Maximum number of matching intervals per activity.
        limit: Max activities to return (API default 30).
        include_intervals: Also return each match's WORK intervals.
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    aid = _aid(athlete_id)
    type = type.strip().upper()
    if type not in ("AUTO", "HR", "PACE", "POWER"):
        raise ValueError(f"type must be AUTO, HR, PACE or POWER; got {type!r}")
    params = {
        "minSecs": min_secs,
        "maxSecs": max_secs,
        "minIntensity": min_intensity,
        "maxIntensity": max_intensity,
        "type": type,
        "minReps": min_reps,
        "maxReps": max_reps,
        "limit": limit,
    }
    found = _get(f"/api/v1/athlete/{aid}/activities/interval-search", params=params)
    activities = [_add_paces(_pick(a, _ACTIVITY_SUMMARY_FIELDS)) for a in found]

    if include_intervals and activities:
        # The per-activity intervals endpoint honours `fields` (the bulk
        # activities endpoint doesn't), so fetch only the interval fields needed.
        ivl_fields = _csv([f"icu_intervals.{f}" for f in _INTERVAL_FIELDS])

        def fetch(act_id: str) -> list | str:
            """Return the intervals, or an error string so one failure doesn't sink the rest."""
            for attempt in range(2):
                try:
                    data = _get(
                        f"/api/v1/activity/{act_id}/intervals",
                        params={"fields": ivl_fields},
                    )
                    return (data or {}).get("icu_intervals") or []
                except httpx.HTTPStatusError as e:
                    code = e.response.status_code
                    if not (code == 429 or code >= 500):
                        return f"{code}: {e.response.text[:200]}"
                    # Rate limiting and transient server errors are retried.
                    time.sleep(
                        _retry_after(e.response, attempt)
                        if code == 429
                        else 1 + attempt
                    )
                except httpx.HTTPError:  # timeouts, dropped connections
                    time.sleep(1 + attempt)
            # Final attempt: always returns, never retries.
            try:
                data = _get(
                    f"/api/v1/activity/{act_id}/intervals",
                    params={"fields": ivl_fields},
                )
                return (data or {}).get("icu_intervals") or []
            except httpx.HTTPStatusError as e:
                return f"{e.response.status_code}: {e.response.text[:200]}"
            except httpx.HTTPError as e:
                return f"{e.__class__.__name__}: {e}"

        with ThreadPoolExecutor(max_workers=4) as pool:
            all_ivs = list(pool.map(fetch, [a["id"] for a in activities]))
        for a, ivs in zip(activities, all_ivs, strict=True):
            if isinstance(ivs, str):
                a["intervals_error"] = ivs
                continue
            a["work_intervals"] = [
                _add_paces(_pick(iv, _INTERVAL_FIELDS))
                for iv in ivs
                if iv.get("type") == "WORK"
            ]

    result: dict[str, Any] = {
        "type": type,
        "count": len(activities),
        "activities": activities,
    }
    if not activities and type in ("PACE", "AUTO"):
        result["note"] = f"No matches with type={type}; try type='HR'."
    return result


@mcp.tool(annotations=_READ_ONLY)
def get_sft_analysis(activity_id: str) -> Any:
    """Analyse an activity's sub-maximal fatigue test (SFT) against previous tests.

    Returns status GREEN / WITHIN_NOISE / AMBER / RED / INSUFFICIENT_DATA with
    meaning, action, reasons, flags (RPE_UP, HR_RESPONSE_SLOW, HRR_CHANGED,
    WELLNESS_WORSE, RESTING_HR_UP, HRV_LOW) and comparisons (efficiency, HR
    response, HR rise, HR recovery, resting HR, HRV, sleep).

    The activity must contain a test as defined by the sport's sft_* settings
    (see get_sport_settings / update_sport_settings). If it doesn't, the API
    answers INSUFFICIENT_DATA with "The activity has no test"; a `hint` field is
    added explaining what to check.

    Args:
        activity_id: The activity ID.
    """
    try:
        data = _get(
            f"/api/v1/activity/{_path_id(activity_id, 'activity_id')}/sft-analysis"
        )
    except httpx.HTTPStatusError as e:
        raise RuntimeError(
            f"SFT analysis failed for {activity_id} ({e.response.status_code}): {e.response.text[:300]}"
        ) from e
    no_test = any(
        "no test" in (r.get("text") or "").lower() for r in data.get("reasons") or []
    )
    if no_test:
        data["hint"] = (
            "No SFT was detected in this activity. Check this sport's settings with "
            "get_sport_settings: sft_type must not be NONE, and the activity needs a "
            "steady effort of sft_duration seconds at sft_target_percent "
            "(± sft_tolerance_percent) of the test threshold (sft_threshold_pace for "
            "PACE tests, sft_ftp for POWER tests), starting within sft_max_start_secs."
        )
    return data


@mcp.tool(annotations=_IDEMPOTENT_WRITE)
def update_activity(activity_id: str, fields: dict) -> Any:
    """Update fields on an activity (e.g. name, description, icu_ftp).

    Args:
        activity_id: The activity ID.
        fields: Dict of fields to update, e.g. {"name": "Morning run", "icu_ftp": 250}.
    """
    return _put(f"/api/v1/activity/{_path_id(activity_id, 'activity_id')}", json=fields)


# ── Wellness ──────────────────────────────────────────────────────────────────


@mcp.tool(annotations=_READ_ONLY)
def list_wellness(
    oldest: str,
    newest: str,
    athlete_id: str = ATHLETE_ID,
    cols: str | None = None,
) -> Any:
    """Get daily wellness records for a date range.

    Args:
        oldest: Start date (YYYY-MM-DD).
        newest: End date (YYYY-MM-DD).
        athlete_id: Athlete ID (defaults to configured athlete).
        cols: Comma-separated extra columns to include, e.g.
              "ctl,atl,rampRate,ctlLoad,atlLoad,eftp" for fitness metrics.
    """
    params: dict = {"oldest": oldest, "newest": newest}
    if cols:
        params["cols"] = cols
    return _get(f"/api/v1/athlete/{_aid(athlete_id)}/wellness", params=params)


@mcp.tool(annotations=_READ_ONLY)
def get_wellness(day: str, athlete_id: str = ATHLETE_ID) -> Any:
    """Get wellness data for a specific day.

    Args:
        day: Date in YYYY-MM-DD format.
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    return _get(f"/api/v1/athlete/{_aid(athlete_id)}/wellness/{_day(day)}")


@mcp.tool(annotations=_IDEMPOTENT_WRITE)
def update_wellness(day: str, fields: dict, athlete_id: str = ATHLETE_ID) -> Any:
    """Create or update wellness data for a specific day.

    Common fields: weight (kg), restingHR, hrv, sleepSecs, sleepScore,
    mood (1-4), stress (1-4), fatigue (1-4), soreness (1-4), motivation (1-4),
    spO2, calories. Use -1 to unset a numeric field.

    Args:
        day: Date in YYYY-MM-DD format.
        fields: Dict of wellness fields to set.
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    return _put(f"/api/v1/athlete/{_aid(athlete_id)}/wellness/{_day(day)}", json=fields)


@mcp.tool(annotations=_IDEMPOTENT_WRITE)
def update_wellness_bulk(records: list[dict], athlete_id: str = ATHLETE_ID) -> dict:
    """Update wellness records for several days in one request.

    Each record must have "id" set to its date (YYYY-MM-DD). Only the fields
    you include are changed; others are left alone. Typical fields: soreness
    (1-4), fatigue (1-4), comments (free text), plus anything update_wellness
    accepts. Use update_wellness for a single day.

    null means "leave unchanged", so it cannot clear a field: use "" to empty
    a text field such as comments, or -1 to unset a numeric field.

    Example: [{"id": "2026-11-05", "soreness": 2, "comments": "tight calves"},
              {"id": "2026-11-06", "fatigue": 3}]

    Args:
        records: List of wellness dicts, each with "id" = date.
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    if not records:
        raise ValueError("records is empty")
    for rec in records:
        try:
            _day(rec.get("id"))
        except ValueError:
            raise ValueError(
                f"Each record needs id = date (YYYY-MM-DD); got {rec.get('id')!r}"
            ) from None
    _put(f"/api/v1/athlete/{_aid(athlete_id)}/wellness-bulk", json=records)
    result: dict[str, Any] = {"status": "updated", "days": [r["id"] for r in records]}
    ignored = {r["id"]: [k for k, v in r.items() if v is None] for r in records}
    ignored = {d: ks for d, ks in ignored.items() if ks}
    if ignored:
        result["unchanged_null_fields"] = ignored
        result["warning"] = (
            'Fields sent as null were left unchanged. Use "" to empty text, -1 to unset numbers.'
        )
    return result


# ── Events (Calendar) ─────────────────────────────────────────────────────────


def _add_target_paces(obj: Any) -> None:
    """Walk a resolved workout and add min/km next to m/s pace targets (in place).

    With resolve=True the API puts absolute targets in '_pace' dicts
    ({value, start, end} in m/s) and threshold_pace on the workout_doc.
    """
    if isinstance(obj, dict):
        for k, v in list(obj.items()):
            if k == "_pace" and isinstance(v, dict):
                for part in ("value", "start", "end"):
                    if isinstance(v.get(part), (int, float)):
                        v[f"{part}_min_km"] = _mps_to_pace(v[part])
            elif k == "threshold_pace" and isinstance(v, (int, float)):
                obj["threshold_pace_min_km"] = _mps_to_pace(v)
            else:
                _add_target_paces(v)
    elif isinstance(obj, list):
        for v in obj:
            _add_target_paces(v)


@mcp.tool(annotations=_READ_ONLY)
def list_events(
    oldest: str,
    newest: str,
    athlete_id: str = ATHLETE_ID,
    calendar_id: str | None = None,
    category: list[str] | None = None,
    resolve: bool = False,
    fields: list[str] | None = None,
    limit: int | None = None,
) -> Any:
    """List calendar events (planned workouts, races, notes) for a date range.

    With resolve=True, %-of-threshold targets in workout_doc steps are resolved
    to absolute values ('_hr' in bpm, '_pace' in m/s with added min/km,
    '_power' in watts), using the athlete's current thresholds.

    Args:
        oldest: Start date (YYYY-MM-DD).
        newest: End date (YYYY-MM-DD).
        athlete_id: Athlete ID (defaults to configured athlete).
        calendar_id: Optional calendar ID to filter by.
        category: Only these categories, e.g. ["WORKOUT"], ["RACE_A", "RACE_B"],
                  ["NOTE"]. Others: RACE_C, PLAN, HOLIDAY, SICK, INJURED, TARGET.
        resolve: Resolve workout targets to bpm / m/s (+min/km) / watts.
        fields: Field names to include per event, e.g. ["id", "name",
                "start_date_local", "category", "workout_doc"].
        limit: Max number of events to return.
    """
    params = {
        "oldest": oldest,
        "newest": newest,
        "calendar_id": calendar_id,
        "category": _csv(category),
        "resolve": True if resolve else None,
        "fields": _csv(fields),
        "limit": limit,
    }
    data = _get(f"/api/v1/athlete/{_aid(athlete_id)}/events", params=params)
    if resolve:
        _add_target_paces(data)
    return data


@mcp.tool(annotations=_READ_ONLY)
def get_event(event_id: str, athlete_id: str = ATHLETE_ID) -> Any:
    """Get a single calendar event by ID.

    Args:
        event_id: The event ID.
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    return _get(
        f"/api/v1/athlete/{_aid(athlete_id)}/events/{_path_id(event_id, 'event_id')}"
    )


@mcp.tool(annotations=_ADDITIVE_WRITE)
def create_event(
    event: dict,
    athlete_id: str = ATHLETE_ID,
    upsert_on_uid: bool = False,
) -> Any:
    """Create a new calendar event (planned workout, race, note, etc.).

    Required fields: category, start_date_local (YYYY-MM-DDTHH:MM:SS).
    Optional: name, description, type, indoor, workout_doc.

    Args:
        event: Dict with event fields.
        athlete_id: Athlete ID (defaults to configured athlete).
        upsert_on_uid: If True, update the event with matching uid instead of creating a new one.
    """
    with _client() as c:
        r = c.post(
            f"/api/v1/athlete/{_aid(athlete_id)}/events",
            json=event,
            params={"upsertOnUid": upsert_on_uid},
        )
        r.raise_for_status()
        return _json_or_status(r)


@mcp.tool(annotations=_IDEMPOTENT_WRITE)
def update_event(event_id: str, fields: dict, athlete_id: str = ATHLETE_ID) -> Any:
    """Update an existing calendar event.

    Args:
        event_id: The event ID.
        fields: Dict of fields to update.
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    return _put(
        f"/api/v1/athlete/{_aid(athlete_id)}/events/{_path_id(event_id, 'event_id')}",
        json=fields,
    )


@mcp.tool(annotations=_IDEMPOTENT_WRITE)
def delete_event(event_id: str, athlete_id: str = ATHLETE_ID) -> dict:
    """Delete a calendar event.

    Args:
        event_id: The event ID.
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    return _delete(
        f"/api/v1/athlete/{_aid(athlete_id)}/events/{_path_id(event_id, 'event_id')}"
    )


@mcp.tool(annotations=_IDEMPOTENT_WRITE)
def bulk_delete_events(
    events: list[dict],
    athlete_id: str = ATHLETE_ID,
) -> Any:
    """Delete multiple calendar events by id or external_id.

    Each item must have at least one of 'id' (int) or 'external_id' (str).
    If both are supplied, external_id takes precedence. Events that do not
    exist are silently ignored. Returns {"eventsDeleted": <count>}.

    Args:
        events: List of dicts, each with 'id' and/or 'external_id'.
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    return _put(f"/api/v1/athlete/{_aid(athlete_id)}/events/bulk-delete", json=events)


@mcp.tool(annotations=_ADDITIVE_WRITE)
def bulk_create_events(
    events: list[dict],
    athlete_id: str = ATHLETE_ID,
    upsert: bool = False,
    upsert_on_uid: bool = False,
    update_plan_applied: bool = False,
) -> Any:
    """Create multiple calendar events in a single request.

    Accepts the same fields as create_event for each item. Supports upsert
    modes to update existing events instead of creating duplicates.

    Args:
        events: List of event dicts. Required fields per event: category,
                start_date_local (YYYY-MM-DDTHH:MM:SS).
        athlete_id: Athlete ID (defaults to configured athlete).
        upsert: If True, update events with matching external_id (created by
                the same OAuth application) instead of creating new ones.
        upsert_on_uid: If True (and upsert=False), update events with matching
                uid instead of creating new ones. For TARGET category events,
                existing matching targets for the date and type are updated.
        update_plan_applied: If True, stamp all created/updated events with
                the current time as their plan_applied date.
    """
    params: dict = {
        "upsert": upsert,
        "upsertOnUid": upsert_on_uid,
        "updatePlanApplied": update_plan_applied,
    }
    with _client() as c:
        r = c.post(
            f"/api/v1/athlete/{_aid(athlete_id)}/events/bulk",
            json=events,
            params=params,
        )
        r.raise_for_status()
        return _json_or_status(r)


# ── Workouts ──────────────────────────────────────────────────────────────────


@mcp.tool(annotations=_READ_ONLY)
def list_workouts(athlete_id: str = ATHLETE_ID) -> Any:
    """List all saved workouts for an athlete.

    Args:
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    return _get(f"/api/v1/athlete/{_aid(athlete_id)}/workouts")


@mcp.tool(annotations=_READ_ONLY)
def get_workout(workout_id: str, athlete_id: str = ATHLETE_ID) -> Any:
    """Get a single saved workout by ID.

    Args:
        workout_id: The workout ID.
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    return _get(
        f"/api/v1/athlete/{_aid(athlete_id)}/workouts/{_path_id(workout_id, 'workout_id')}"
    )


@mcp.tool(annotations=_ADDITIVE_WRITE)
def create_workout(workout: dict, athlete_id: str = ATHLETE_ID) -> Any:
    """Create a new saved workout.

    Args:
        workout: Dict with workout fields (name, description, workout_doc, etc.).
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    return _post(f"/api/v1/athlete/{_aid(athlete_id)}/workouts", json=workout)


@mcp.tool(annotations=_IDEMPOTENT_WRITE)
def update_workout(workout_id: str, fields: dict, athlete_id: str = ATHLETE_ID) -> Any:
    """Update an existing saved workout.

    Args:
        workout_id: The workout ID.
        fields: Dict of fields to update.
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    return _put(
        f"/api/v1/athlete/{_aid(athlete_id)}/workouts/{_path_id(workout_id, 'workout_id')}",
        json=fields,
    )


@mcp.tool(annotations=_IDEMPOTENT_WRITE)
def delete_workout(workout_id: str, athlete_id: str = ATHLETE_ID) -> dict:
    """Delete a saved workout.

    Args:
        workout_id: The workout ID.
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    return _delete(
        f"/api/v1/athlete/{_aid(athlete_id)}/workouts/{_path_id(workout_id, 'workout_id')}"
    )


# ── Folders ───────────────────────────────────────────────────────────────────


@mcp.tool(annotations=_READ_ONLY)
def list_folders(athlete_id: str = ATHLETE_ID) -> Any:
    """List workout folders for an athlete.

    Args:
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    return _get(f"/api/v1/athlete/{_aid(athlete_id)}/folders")


@mcp.tool(annotations=_ADDITIVE_WRITE)
def create_folder(folder: dict, athlete_id: str = ATHLETE_ID) -> Any:
    """Create a new workout folder.

    Args:
        folder: Dict with folder fields (name, description).
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    return _post(f"/api/v1/athlete/{_aid(athlete_id)}/folders", json=folder)


@mcp.tool(annotations=_IDEMPOTENT_WRITE)
def update_folder(folder_id: str, fields: dict, athlete_id: str = ATHLETE_ID) -> Any:
    """Update a workout folder.

    Args:
        folder_id: The folder ID.
        fields: Dict of fields to update.
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    return _put(
        f"/api/v1/athlete/{_aid(athlete_id)}/folders/{_path_id(folder_id, 'folder_id')}",
        json=fields,
    )


@mcp.tool(annotations=_IDEMPOTENT_WRITE)
def delete_folder(folder_id: str, athlete_id: str = ATHLETE_ID) -> dict:
    """Delete a workout folder.

    Args:
        folder_id: The folder ID.
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    return _delete(
        f"/api/v1/athlete/{_aid(athlete_id)}/folders/{_path_id(folder_id, 'folder_id')}"
    )


# ── Athlete ───────────────────────────────────────────────────────────────────


@mcp.tool(annotations=_READ_ONLY)
def get_athlete_summary(
    start: str,
    end: str,
    athlete_id: str = ATHLETE_ID,
    tags: str | None = None,
) -> Any:
    """Get an athlete's summary/overview for a date range.

    Args:
        start: Start date (YYYY-MM-DD).
        end: End date (YYYY-MM-DD).
        athlete_id: Athlete ID (defaults to configured athlete).
        tags: Optional comma-separated tags to filter activities.
    """
    params: dict = {"start": start, "end": end}
    if tags:
        params["tags"] = tags
    return _get(f"/api/v1/athlete/{_aid(athlete_id)}/athlete-summary", params=params)


@mcp.tool(annotations=_READ_ONLY)
def get_athlete(athlete_id: str = ATHLETE_ID) -> Any:
    """Get athlete profile including FTP, eFTP, max HR, LTHR, and sport-specific thresholds.

    Args:
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    return _get(f"/api/v1/athlete/{_aid(athlete_id)}")


# ── Sport settings ────────────────────────────────────────────────────────────

_SPORT_SUMMARY_FIELDS = (
    "id",
    "types",
    "lthr",
    "max_hr",
    "hr_zones",
    "hr_zone_names",
    "hr_load_type",
    "threshold_pace",
    "pace_units",
    "pace_zones",
    "pace_zone_names",
    "gap_model",
    "use_gap_zone_times",
    "warmup_time",
    "cooldown_time",
    "best_effort_distances",
    "sft_type",
    "sft_duration",
    "sft_max_start_secs",
    "sft_threshold_pace",
    "sft_ftp",
    "sft_target_percent",
    "sft_tolerance_percent",
    "sft_max_cv_percent",
    "updated",
)
_SFT_FIELDS = (
    "sft_type",
    "sft_duration",
    "sft_max_start_secs",
    "sft_threshold_pace",
    "sft_ftp",
    "sft_target_percent",
    "sft_tolerance_percent",
    "sft_max_cv_percent",
)


# Distance-running pace units. threshold_pace is stored in m/s whatever the
# display unit, so min/km input/output is valid for both; swim/row units
# (SECS_100M, SECS_500M, ...) are not.
_RUN_PACE_UNITS = {"MINS_KM", "MINS_MILE"}


def _describe_sport_settings(s: dict) -> dict:
    """Add min/km views of threshold pace, SFT pace and the pace zone boundaries.

    Only for running-style pace units (MINS_KM / MINS_MILE); for others
    (e.g. swimming in secs/100m) a min/km view would be misleading.
    """
    if s.get("pace_units") not in _RUN_PACE_UNITS:
        return s
    tp = s.get("threshold_pace")
    s["threshold_pace_min_km"] = _mps_to_pace(tp)
    if s.get("sft_threshold_pace"):
        s["sft_threshold_pace_min_km"] = _mps_to_pace(s["sft_threshold_pace"])
    zones = s.get("pace_zones")
    if tp and isinstance(zones, list):
        # pace_zones are upper bounds as % of threshold speed; 999 = open-ended
        names = s.get("pace_zone_names") or []
        out, lower = [], None
        for i, pct in enumerate(zones):
            open_ended = not isinstance(pct, (int, float)) or pct >= 999
            upper = None if open_ended else tp * pct / 100
            out.append(
                {
                    "zone": f"Z{i + 1}",
                    "name": names[i] if i < len(names) else None,
                    "max_pct": None if open_ended else pct,
                    "slowest_min_km": _mps_to_pace(lower) if lower else None,
                    "fastest_min_km": _mps_to_pace(upper) if upper else None,
                }
            )
            lower = upper
        s["pace_zones_min_km"] = out
    return s


@mcp.tool(annotations=_READ_ONLY)
def get_sport_settings(
    sport: str = "Run", full: bool = False, athlete_id: str = ATHLETE_ID
) -> dict:
    """Get sport settings (thresholds and zones) for a sport, e.g. "Run".

    Returns LTHR, max HR, HR zones (upper bpm per zone), threshold_pace (m/s),
    pace zones (% of threshold speed) and the sft_* sub-max fatigue test
    settings. For running pace units (min/km or min/mile) it also adds
    threshold_pace_min_km and a pace_zones_min_km table; other sports (e.g.
    swimming in secs/100m) get no min/km views, so don't convert their m/s to
    min/km. full=True returns every field (display options, power settings,
    charts...).

    Args:
        sport: Activity type ("Run", "Ride", ...) or the settings ID.
        full: Return all fields instead of the coaching-relevant subset.
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    s = _get(_sport_settings_path(athlete_id, sport))
    if not full:
        s = {k: s.get(k) for k in _SPORT_SUMMARY_FIELDS}
    return _describe_sport_settings(s)


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) < 1e-6
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b, strict=False))
    return a == b


def _sport_settings_path(athlete_id: str, sport: str) -> str:
    """Build the sport-settings URL, accepting only an activity type or numeric ID."""
    if not re.fullmatch(r"[A-Za-z]+|\d+", sport):
        raise ValueError(
            f"sport must be an activity type like 'Run' or a numeric ID; got {sport!r}"
        )
    return f"/api/v1/athlete/{_aid(athlete_id)}/sport-settings/{sport}"


def _check_zones(name: str, zones: list | None) -> None:
    """Reject empty or non-increasing zone bounds before they reach the API."""
    if zones is None:
        return
    if not zones or any(not isinstance(z, (int, float)) for z in zones):
        raise ValueError(f"{name} must be a non-empty list of numbers")
    if any(b <= a for a, b in zip(zones, zones[1:], strict=False)):
        raise ValueError(
            f"{name} must be strictly increasing upper bounds; got {zones}"
        )
    if name == "pace_zones" and zones[-1] < 999:
        raise ValueError("pace_zones must end with 999 (open-ended top zone)")


def _pace_view(mps: Any) -> dict | None:
    if not isinstance(mps, (int, float)):
        return None
    return {"mps": round(mps, 7), "min_km": _mps_to_pace(mps)}


@mcp.tool(annotations=_IDEMPOTENT_WRITE)
def update_sport_settings(
    sport: str = "Run",
    threshold_pace: str | None = None,
    lthr: int | None = None,
    max_hr: int | None = None,
    hr_zones: list[int] | None = None,
    pace_zones: list[float] | None = None,
    sft_type: str | None = None,
    sft_duration: int | None = None,
    sft_max_start_secs: int | None = None,
    sft_threshold_pace: str | None = None,
    sft_ftp: int | None = None,
    sft_target_percent: int | None = None,
    sft_tolerance_percent: int | None = None,
    sft_max_cv_percent: int | None = None,
    recalc_hr_zones: bool = False,
    athlete_id: str = ATHLETE_ID,
) -> dict:
    """Update thresholds/zones for a sport, e.g. after a time trial.

    Only these fields can be changed: threshold_pace, lthr, max_hr, hr_zones,
    pace_zones and the sft_* test settings. The current settings are read
    first and only fields whose value actually changes are sent; if nothing
    changes, no write is made, unless recalc_hr_zones=True, in which case the
    given values are resent so the zones are recalculated (e.g. pass the
    current lthr with recalc_hr_zones=True). The response echoes before/after
    for every changed field (paces in both m/s and min/km).

    Input rules (checked before writing):
    - Paces are min/km ("4:55" or "4:55/km"), 2:00-15:00, converted to the m/s
      the API stores; only for sports whose pace units are min/km or min/mile.
    - hr_zones are the upper bpm of each zone (last = max HR); pace_zones are
      upper bounds as % of threshold speed (last = 999). Both must be strictly
      increasing and have the same number of zones as now (change the number
      of zones in the Intervals.icu app).
    - hr_zones and recalc_hr_zones=True can't be combined.
    - sport is an activity type such as "Run" or a numeric settings ID.
    - sft_type is PACE, POWER or NONE.

    Args:
        sport: Activity type ("Run") or the settings ID.
        threshold_pace: New threshold pace in min/km, e.g. "4:55" (must be 2:00-15:00).
        lthr: Lactate threshold heart rate (bpm).
        max_hr: Max heart rate (bpm).
        hr_zones: HR zone upper bounds in bpm, e.g. [144, 163, 172, 185, 192, 204].
        pace_zones: Pace zone upper bounds, % of threshold speed, e.g.
                    [69.9, 84.1, 92.0, 102.0, 112.0, 999.0].
        sft_type: Sub-max fatigue test type: PACE, POWER or NONE.
        sft_duration: Test duration in seconds.
        sft_max_start_secs: Test must start within this many seconds of the start.
        sft_threshold_pace: Pace the test target is based on, min/km.
        sft_ftp: FTP the test target is based on (POWER tests).
        sft_target_percent: Test target as % of sft threshold.
        sft_tolerance_percent: Allowed deviation from target, %.
        sft_max_cv_percent: Max coefficient of variation during the test, %.
        recalc_hr_zones: Let Intervals.icu recalculate HR zones from LTHR/max HR
                         (default False: zones stay as they are). Can't be
                         combined with hr_zones.
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    requested: dict[str, Any] = {
        # Paces stay as min/km strings until the sport's pace_units are checked.
        "threshold_pace": threshold_pace or None,
        "lthr": lthr,
        "max_hr": max_hr,
        "hr_zones": hr_zones,
        "pace_zones": pace_zones,
        "sft_type": sft_type.upper() if sft_type else None,
        "sft_duration": sft_duration,
        "sft_max_start_secs": sft_max_start_secs,
        "sft_threshold_pace": sft_threshold_pace or None,
        "sft_ftp": sft_ftp,
        "sft_target_percent": sft_target_percent,
        "sft_tolerance_percent": sft_tolerance_percent,
        "sft_max_cv_percent": sft_max_cv_percent,
    }
    requested = {k: v for k, v in requested.items() if v is not None}
    if not requested:
        raise ValueError("Nothing to update: pass at least one field")
    if requested.get("sft_type") not in (None, "PACE", "POWER", "NONE"):
        raise ValueError(f"sft_type must be PACE, POWER or NONE; got {sft_type!r}")
    if hr_zones is not None and recalc_hr_zones:
        raise ValueError(
            "Pass either hr_zones (set zones explicitly) or recalc_hr_zones=True "
            "(let Intervals.icu recalculate them), not both"
        )
    for name in ("hr_zones", "pace_zones"):
        _check_zones(name, requested.get(name))

    path = _sport_settings_path(athlete_id, sport)
    current = _get(path)
    for name in ("hr_zones", "pace_zones"):
        new, old = requested.get(name), current.get(name)
        if new is not None and isinstance(old, list) and old and len(new) != len(old):
            raise ValueError(
                f"{name} has {len(new)} zones but {sport} has {len(old)}; give one "
                "upper bound per existing zone. To change the number of zones, do it "
                "in the Intervals.icu app (sport settings), where zone names are set too."
            )
    pace_fields = {"threshold_pace", "sft_threshold_pace"}
    if pace_fields & requested.keys():
        if current.get("pace_units") not in _RUN_PACE_UNITS:
            raise ValueError(
                f"Pace input is min/km, but {sport} uses pace_units="
                f"{current.get('pace_units')}; set its paces in the Intervals.icu app."
            )
        for k in pace_fields & requested.keys():
            requested[k] = _pace_to_mps(requested[k])
    changes = {k: v for k, v in requested.items() if not _same(current.get(k), v)}
    if not changes and not recalc_hr_zones:
        return {
            "status": "unchanged",
            "message": "All requested values already match the current settings; nothing was written.",
            "current": {k: current.get(k) for k in requested},
        }

    # With recalc_hr_zones and no changed values, resend the (identical) requested
    # values so the write still happens and zones are recalculated.
    body = changes or requested
    updated = _put(path, json=body, params={"recalcHrZones": recalc_hr_zones})
    if "id" not in updated:
        # Empty PUT body (_put returned a status dict): read back the stored settings.
        updated = _get(path)
    report = {}
    for k in changes:
        before, after = current.get(k), updated.get(k)
        if k in pace_fields:
            before, after = _pace_view(before), _pace_view(after)
        report[k] = {"before": before, "after": after}
    if recalc_hr_zones:
        report["hr_zones (recalculated)"] = {
            "before": current.get("hr_zones"),
            "after": updated.get("hr_zones"),
        }
    result: dict[str, Any] = {
        "status": "updated",
        "recalc_hr_zones": recalc_hr_zones,
        "changes": report,
        "settings": _describe_sport_settings(
            {k: updated.get(k) for k in _SPORT_SUMMARY_FIELDS}
        ),
    }
    zones, mx = updated.get("hr_zones"), updated.get("max_hr")
    hr_touched = bool({"max_hr", "hr_zones"} & changes.keys()) or recalc_hr_zones
    if hr_touched and zones and isinstance(mx, int) and zones[-1] != mx:
        # Intervals.icu uses the last HR zone bound as max HR.
        result["warning"] = (
            f"max_hr is {mx} but the top HR zone ends at {zones[-1]}. Update hr_zones "
            "(last value = max HR) or call again with recalc_hr_zones=True."
        )
    return result


def main():
    mcp.run()


if __name__ == "__main__":
    main()
