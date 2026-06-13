# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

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

**HTTP helpers:** `_get`, `_post`, `_put`, `_delete` wrap `httpx` and call `raise_for_status()` — errors propagate as exceptions directly to the MCP caller.

**Default athlete:** `ATHLETE_ID` defaults to `i0` (the authenticated user). Every tool accepts an `athlete_id` override. The Intervals.icu API also accepts `0` as a self-reference.

**Tools by resource:**
- Activities — `list_activities`, `get_activity`, `update_activity`
- Wellness — `list_wellness`, `get_wellness`, `update_wellness`
- Events (calendar) — `list_events`, `get_event`, `create_event`, `update_event`, `delete_event`, `bulk_create_events`, `bulk_delete_events`
- Workouts — `list_workouts`, `get_workout`, `create_workout`, `update_workout`, `delete_workout`
- Folders — `list_folders`, `create_folder`, `update_folder`, `delete_folder`
- Athlete — `get_athlete_summary`, `list_calendars`

## Environment variables

| Variable | Default | Description |
|---|---|---|
| `INTERVALS_ICU_API_KEY` | — | API key from Intervals.icu Settings |
| `INTERVALS_ICU_ATHLETE_ID` | `i0` | Athlete ID; `i0` means the authenticated user |

Copy `.env.example` to `.env` to configure.

## API reference

The full Intervals.icu OpenAPI spec is available locally at `references/intervals-icu-openapi-spec.json`. Consult this file first before attempting to fetch API documentation from the web.

## Dependency policy

`[tool.uv] exclude-newer = "7 days"` — packages newer than 7 days are not used. When updating dependencies, be aware that very recently published packages will be excluded.
