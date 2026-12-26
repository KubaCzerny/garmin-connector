# Garmin connector for Claude Code

A [Claude Code](https://claude.com/claude-code) skill and a local MCP server that let Claude answer questions about your own Garmin Connect data: activities, sleep, HRV, Body Battery, stress, resting heart rate, steps, weight, VO2 max and more.

| Folder | What it is |
|---|---|
| `garmin/` | The skill: which tool to use for which question, how to read the values and how to present the answer |
| `garmin-mcp/` | The MCP server: read-only access to your data through Garmin's official Connect Personal API |

## Requirements

- Windows (the API key is stored in Windows Credential Manager; other systems are untested)
- [uv](https://docs.astral.sh/uv/) and Python 3.13
- A Garmin Connect Personal API key, created at https://connect.garmin.com/app/settings/personalApiToken

## Install

Run these in PowerShell:

```powershell
git clone https://github.com/KubaCzerny/garmin-connector.git
cd garmin-connector\garmin-mcp
uv sync --no-dev
uv run --no-dev garmin_key.py
claude mcp add --scope user garmin "$PWD\.venv\Scripts\python.exe" "$PWD\garmin_mcp.py"
New-Item -ItemType Directory -Force "$HOME\.claude\skills" | Out-Null
Copy-Item -Recurse ..\garmin "$HOME\.claude\skills\"
```

`garmin_key.py` asks for your API key, checks it with Garmin and stores it. Never paste the key into a chat.

In the copied `SKILL.md`, replace `<path-to-garmin-mcp>` with the full path of your `garmin-mcp` folder. Then start a new Claude Code session.

## Example questions

- How did I sleep last night?
- Analyse my last run.
- How many km did I run this year?
- Compare this month with last month.

## Privacy

The API key stays in Windows Credential Manager, and access tokens are kept in memory only. The server talks only to Garmin, but the data Claude requests becomes part of your Claude conversation.

## Tests

In the `garmin-mcp` folder:

```powershell
uv run pytest
```

The tests use made-up data and need no API key.

## License

[MIT](LICENSE)

## Disclaimer

Unofficial project, not affiliated with or endorsed by Garmin. The figures are a watch's estimates, not medical advice.
