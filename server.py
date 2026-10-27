"""Intervals.icu MCP server — wraps the Intervals.icu REST API."""

import os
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
        "Use 'i0' as athlete_id to reference the authenticated user."
    ),
)


def _client() -> httpx.Client:
    if not API_KEY:
        raise RuntimeError("INTERVALS_ICU_API_KEY is not set")
    return httpx.Client(
        base_url=BASE_URL,
        auth=("API_KEY", API_KEY),
        headers={"Accept": "application/json"},
        timeout=30,
    )


def _get(path: str, params: dict | None = None) -> Any:
    with _client() as c:
        r = c.get(path, params=params)
        r.raise_for_status()
        return r.json()


def _post(path: str, json: Any = None, data: Any = None, files: Any = None) -> Any:
    with _client() as c:
        r = c.post(path, json=json, data=data, files=files)
        r.raise_for_status()
        return r.json()


def _put(path: str, json: Any) -> Any:
    with _client() as c:
        r = c.put(path, json=json)
        r.raise_for_status()
        return r.json()


def _delete(path: str) -> dict:
    with _client() as c:
        r = c.delete(path)
        r.raise_for_status()
        return {"status": "deleted", "code": r.status_code}


# ── Activities ────────────────────────────────────────────────────────────────

@mcp.tool
def list_activities(
    oldest: str,
    newest: str | None = None,
    athlete_id: str = ATHLETE_ID,
) -> Any:
    """List activities for an athlete within a date range.

    Args:
        oldest: Start date (YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS).
        newest: End date (YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS). Optional.
        athlete_id: Athlete ID (defaults to configured athlete; use 'i0' for self).
    """
    params: dict = {"oldest": oldest}
    if newest:
        params["newest"] = newest
    return _get(f"/api/v1/athlete/{athlete_id}/activities", params=params)


@mcp.tool
def get_activity(activity_id: str, intervals: bool = False) -> Any:
    """Get a single activity by ID.

    Args:
        activity_id: The activity ID.
        intervals: If True, include interval/lap data.
    """
    return _get(f"/api/v1/activity/{activity_id}", params={"intervals": intervals})


@mcp.tool
def update_activity(activity_id: str, fields: dict) -> Any:
    """Update fields on an activity (e.g. name, description, icu_ftp).

    Args:
        activity_id: The activity ID.
        fields: Dict of fields to update, e.g. {"name": "Morning run", "icu_ftp": 250}.
    """
    return _put(f"/api/v1/activity/{activity_id}", json=fields)


# ── Wellness ──────────────────────────────────────────────────────────────────

@mcp.tool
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
    return _get(f"/api/v1/athlete/{athlete_id}/wellness", params=params)


@mcp.tool
def get_wellness(day: str, athlete_id: str = ATHLETE_ID) -> Any:
    """Get wellness data for a specific day.

    Args:
        day: Date in YYYY-MM-DD format.
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    return _get(f"/api/v1/athlete/{athlete_id}/wellness/{day}")


@mcp.tool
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
    return _put(f"/api/v1/athlete/{athlete_id}/wellness/{day}", json=fields)


# ── Events (Calendar) ─────────────────────────────────────────────────────────

@mcp.tool
def list_events(
    oldest: str,
    newest: str,
    athlete_id: str = ATHLETE_ID,
    calendar_id: str | None = None,
) -> Any:
    """List calendar events (planned workouts, races, notes) for a date range.

    Args:
        oldest: Start date (YYYY-MM-DD).
        newest: End date (YYYY-MM-DD).
        athlete_id: Athlete ID (defaults to configured athlete).
        calendar_id: Optional calendar ID to filter by.
    """
    params: dict = {"oldest": oldest, "newest": newest}
    if calendar_id:
        params["calendar_id"] = calendar_id
    return _get(f"/api/v1/athlete/{athlete_id}/events", params=params)


@mcp.tool
def get_event(event_id: str, athlete_id: str = ATHLETE_ID) -> Any:
    """Get a single calendar event by ID.

    Args:
        event_id: The event ID.
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    return _get(f"/api/v1/athlete/{athlete_id}/events/{event_id}")


@mcp.tool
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
            f"/api/v1/athlete/{athlete_id}/events",
            json=event,
            params={"upsertOnUid": upsert_on_uid},
        )
        r.raise_for_status()
        return r.json()


@mcp.tool
def update_event(event_id: str, fields: dict, athlete_id: str = ATHLETE_ID) -> Any:
    """Update an existing calendar event.

    Args:
        event_id: The event ID.
        fields: Dict of fields to update.
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    return _put(f"/api/v1/athlete/{athlete_id}/events/{event_id}", json=fields)


@mcp.tool
def delete_event(event_id: str, athlete_id: str = ATHLETE_ID) -> dict:
    """Delete a calendar event.

    Args:
        event_id: The event ID.
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    return _delete(f"/api/v1/athlete/{athlete_id}/events/{event_id}")


@mcp.tool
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
    return _put(f"/api/v1/athlete/{athlete_id}/events/bulk-delete", json=events)


@mcp.tool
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
            f"/api/v1/athlete/{athlete_id}/events/bulk",
            json=events,
            params=params,
        )
        r.raise_for_status()
        return r.json()


# ── Workouts ──────────────────────────────────────────────────────────────────

@mcp.tool
def list_workouts(athlete_id: str = ATHLETE_ID) -> Any:
    """List all saved workouts for an athlete.

    Args:
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    return _get(f"/api/v1/athlete/{athlete_id}/workouts")


@mcp.tool
def get_workout(workout_id: str, athlete_id: str = ATHLETE_ID) -> Any:
    """Get a single saved workout by ID.

    Args:
        workout_id: The workout ID.
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    return _get(f"/api/v1/athlete/{athlete_id}/workouts/{workout_id}")


@mcp.tool
def create_workout(workout: dict, athlete_id: str = ATHLETE_ID) -> Any:
    """Create a new saved workout.

    Args:
        workout: Dict with workout fields (name, description, workout_doc, etc.).
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    return _post(f"/api/v1/athlete/{athlete_id}/workouts", json=workout)


@mcp.tool
def update_workout(
    workout_id: str, fields: dict, athlete_id: str = ATHLETE_ID
) -> Any:
    """Update an existing saved workout.

    Args:
        workout_id: The workout ID.
        fields: Dict of fields to update.
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    return _put(f"/api/v1/athlete/{athlete_id}/workouts/{workout_id}", json=fields)


@mcp.tool
def delete_workout(workout_id: str, athlete_id: str = ATHLETE_ID) -> dict:
    """Delete a saved workout.

    Args:
        workout_id: The workout ID.
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    return _delete(f"/api/v1/athlete/{athlete_id}/workouts/{workout_id}")


# ── Folders ───────────────────────────────────────────────────────────────────

@mcp.tool
def list_folders(athlete_id: str = ATHLETE_ID) -> Any:
    """List workout folders for an athlete.

    Args:
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    return _get(f"/api/v1/athlete/{athlete_id}/folders")


@mcp.tool
def create_folder(folder: dict, athlete_id: str = ATHLETE_ID) -> Any:
    """Create a new workout folder.

    Args:
        folder: Dict with folder fields (name, description).
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    return _post(f"/api/v1/athlete/{athlete_id}/folders", json=folder)


@mcp.tool
def update_folder(folder_id: str, fields: dict, athlete_id: str = ATHLETE_ID) -> Any:
    """Update a workout folder.

    Args:
        folder_id: The folder ID.
        fields: Dict of fields to update.
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    return _put(f"/api/v1/athlete/{athlete_id}/folders/{folder_id}", json=fields)


@mcp.tool
def delete_folder(folder_id: str, athlete_id: str = ATHLETE_ID) -> dict:
    """Delete a workout folder.

    Args:
        folder_id: The folder ID.
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    return _delete(f"/api/v1/athlete/{athlete_id}/folders/{folder_id}")


# ── Athlete ───────────────────────────────────────────────────────────────────

@mcp.tool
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
    return _get(f"/api/v1/athlete/{athlete_id}/athlete-summary", params=params)


@mcp.tool
def get_athlete(athlete_id: str = ATHLETE_ID) -> Any:
    """Get athlete profile including FTP, eFTP, max HR, LTHR, and sport-specific thresholds.

    Args:
        athlete_id: Athlete ID (defaults to configured athlete).
    """
    return _get(f"/api/v1/athlete/{athlete_id}")



def main():
    mcp.run()


if __name__ == "__main__":
    main()
