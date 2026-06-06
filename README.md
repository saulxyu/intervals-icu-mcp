# Intervals.icu MCP

An MCP server that wraps the [Intervals.icu](https://intervals.icu) training platform API, exposing athlete data (activities, wellness, calendar events, workouts) as tools for AI assistants.

## Setup

1. Copy `.env.example` to `.env` and fill in your credentials:
   ```
   INTERVALS_ICU_API_KEY=your_api_key_here
   INTERVALS_ICU_ATHLETE_ID=i0
   ```
   Your API key is found in Intervals.icu under **Settings → API Key**.

2. Install dependencies:
   ```bash
   uv sync
   ```

## Running

```bash
uv run python server.py
```

Or via the FastMCP CLI:
```bash
uv run fastmcp run server.py
```

## Claude Desktop

Add to `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS):

```json
{
  "mcpServers": {
    "intervals-icu": {
      "command": "uv",
      "args": ["run", "--project", "/absolute/path/to/intervals-icu-mcp", "intervals-icu-mcp"],
      "env": {
        "INTERVALS_ICU_API_KEY": "your-api-key-here",
        "INTERVALS_ICU_ATHLETE_ID": "i0"
      }
    }
  }
}
```

## Available Tools

| Tool | Description |
|---|---|
| `list_activities` | List activities for a date range |
| `get_activity` | Get a single activity (optionally with interval data) |
| `update_activity` | Update activity fields (name, FTP, etc.) |
| `list_wellness` | Get daily wellness records for a date range |
| `get_wellness` | Get wellness data for a specific day |
| `update_wellness` | Create or update wellness data for a day |
| `list_events` | List calendar events for a date range |
| `get_event` | Get a single calendar event |
| `create_event` | Create a planned workout, race, or note |
| `update_event` | Update a calendar event |
| `delete_event` | Delete a calendar event |
| `list_workouts` | List saved workouts |
| `get_workout` | Get a single saved workout |
| `create_workout` | Create a saved workout |
| `update_workout` | Update a saved workout |
| `delete_workout` | Delete a saved workout |
| `list_folders` | List workout folders |
| `create_folder` | Create a workout folder |
| `update_folder` | Update a workout folder |
| `delete_folder` | Delete a workout folder |
| `get_athlete_summary` | Get athlete overview for a date range |
| `list_calendars` | List all calendars |

## Authentication

Uses HTTP Basic Auth with `API_KEY` as the username and your key as the password — the format Intervals.icu requires for API access. Use `i0` as the athlete ID to always reference the authenticated user.
