# AGENTS.md

This file provides guidance to AI coding agents when working with code in this repository.

## Commands

```bash
uv sync                          # install/update dependencies
uv run python server.py          # run the MCP server
uv run fastmcp run server.py     # run via fastmcp CLI
uv run fastmcp dev server.py     # run with inspector UI
uv run fastmcp inspect server.py # list tools and schemas
```

## Architecture

Everything lives in `server.py`. It creates a single `FastMCP` instance (`mcp`) and registers all tools directly on it using `@mcp.tool`. There are no separate modules.

**Auth:** Basic auth with the literal username `API_KEY` and the actual key as the password. Loaded from `.env` via `python-dotenv`. The `_client()` helper constructs an `httpx.Client` per call.

**HTTP helpers:** `_get`, `_post`, `_put`, `_delete` wrap `httpx` and call `raise_for_status()` — errors propagate as exceptions directly to the MCP caller. `_get`/`_put` drop `None` and `""` params via `_clean()` (never send empty filters); `_put` tolerates empty response bodies. Array query params are comma-joined with `_csv()`.

**Default athlete:** `ATHLETE_ID` defaults to `i0` (the authenticated user). Every tool accepts an `athlete_id` override. All URLs build the ID through `_aid()`, which maps `i0` → `0`: the live API returns 403 for `i0` but accepts `0` or the real ID.

**Pace units:** the API stores running pace as speed in m/s (`threshold_pace`, `average_speed`, `gap`, streams `velocity_smooth`/`ga_velocity`). Tools add `*_min_km` strings alongside via `_mps_to_pace` / `_add_paces`; `_pace_to_mps` parses "4:55" input. `pace_zones` are % of threshold speed.

**Tools by resource:**

- Activities — `list_activities`, `get_activity`, `update_activity`
- Activity analysis — `get_activity_streams` (server-side downsampling), `get_interval_stats`, `find_best_efforts`, `get_activity_pace_curve`, `get_athlete_pace_curves` (CS model), `get_activity_pace_curves_range`, `search_intervals`, `get_sft_analysis`
- Wellness — `list_wellness`, `get_wellness`, `update_wellness`, `update_wellness_bulk`
- Events (calendar) — `list_events`, `get_event`, `create_event`, `update_event`, `delete_event`, `bulk_create_events`, `bulk_delete_events`
- Workouts — `list_workouts`, `get_workout`, `create_workout`, `update_workout`, `delete_workout`
- Folders — `list_folders`, `create_folder`, `update_folder`, `delete_folder`
- Athlete — `get_athlete_summary`, `get_athlete`
- Sport settings — `get_sport_settings`, `update_sport_settings` (allow-listed fields only; reads first and sends only changed values, except with `recalc_hr_zones=True`, where the given values are resent even if unchanged so the recalculation happens)

**API quirks found by testing (spec ≠ reality):**

- `i0` → 403; use `0`.
- Unknown stream types → 422 (`gap` is invalid; grade-adjusted speed is `ga_velocity`).
- `pace-curves` only returns the CS `paceModels` when `type` is set; `pmType` alone doesn't matter.
- `interval-search` with `type=PACE` or `AUTO` returns nothing for this account; omitted type behaves like `HR`.
- `GET /athlete/{id}/activities/{ids}` ignores `fields`, so `search_intervals` fetches `/activity/{id}/intervals` (which honours `fields`) per match instead.
- Wellness: sending `null` for a field means "unchanged"; a string field can be emptied with `""` but not reset to null.
- `sft-analysis` returns 200 `INSUFFICIENT_DATA` ("The activity has no test") rather than an error when no test is detected.
- `f1`/`f2`/`f3` on curve endpoints are marked required but are optional: every call works without them, so they are never sent.

## Environment variables

| Variable | Default | Description |
| --- | --- | --- |
| `INTERVALS_ICU_API_KEY` | — | API key from Intervals.icu Settings |
| `INTERVALS_ICU_ATHLETE_ID` | `i0` | Athlete ID; `i0` means the authenticated user |

Copy `.env.example` to `.env` to configure.

## API reference

The full Intervals.icu OpenAPI spec is available locally at `references/intervals-icu-openapi-spec.json`. Consult this file first before attempting to fetch API documentation from the web.

## Dependency policy

`[tool.uv] exclude-newer = "7 days"` — packages newer than 7 days are not used. When updating dependencies, be aware that very recently published packages will be excluded.

## Commit messages

Write commit messages as a single one-sentence summary of the change.
