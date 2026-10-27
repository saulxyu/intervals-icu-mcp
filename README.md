# Intervals.icu MCP

An MCP server that wraps the [Intervals.icu](https://intervals.icu) training platform API, exposing athlete data (activities, wellness, calendar events, workouts) as tools for AI assistants.

## Claude Desktop

Add to `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS):

```json
{
  "mcpServers": {
    "intervals-icu": {
      "command": "uv",
      "args": ["run", "--project", "{{absolute path to intervals-icu-mcp folder}}", "intervals-icu-mcp"],
      "env": {
        "INTERVALS_ICU_API_KEY": "{{your API key}}",
        "INTERVALS_ICU_ATHLETE_ID": "{{your athlete ID}}"
      }
    }
  }
}
```

## Remote (Prefect Horizon / FastMCP Cloud)

1. Sign in at [horizon.prefect.io](https://horizon.prefect.io) with GitHub and select this repo.
2. Set the entrypoint to `server.py:mcp`.
3. Turn **Authentication on**. The server holds your API key and can delete data, so never deploy it without auth.
4. Add the environment variable `INTERVALS_ICU_API_KEY` (and optionally `INTERVALS_ICU_ATHLETE_ID`) in the server's settings.
5. Deploy. The server is served at `https://<server-name>.fastmcp.app/mcp`, and pushes to `main` redeploy it.

Connect from claude.ai via **Settings → Connectors → Add custom connector** with that URL, or from Claude Code:

```bash
claude mcp add --transport http intervals-icu https://<server-name>.fastmcp.app/mcp
```

## Available Tools

| Tool | Description |
| --- | --- |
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

## Local Dev Setup

1. Copy `.env.example` to `.env` and fill in your credentials:

   ```code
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
