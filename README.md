# Garmin skill for Claude Code

A [Claude Code](https://claude.com/claude-code) skill that helps Claude answer questions about your own Garmin Connect data: activities, sleep, HRV, Body Battery, stress, resting heart rate, steps, weight, VO2 max and more.

It tells Claude which tool to use for which question, how to read the values (units, partial days, missing days) and how to present the answer.

## Requirements

The skill contains instructions only. It needs a local MCP server named `garmin`, built on Garmin's official Connect Personal API, with these tools:

`garmin_day`, `garmin_trends`, `garmin_activities`, `garmin_activity`, `garmin_fitness`, `garmin_other`

**That server is not included in this repository.** Without it, the skill has no data to work with.

The setup notes in the skill assume Windows, [uv](https://docs.astral.sh/uv/) and a server script `garmin_key.py` that stores the API key in Windows Credential Manager. Replace `<path-to-garmin-mcp>` in `garmin/SKILL.md` with your server's folder.

## Install

Copy the `garmin` folder into your Claude Code skills folder, so that the file ends up at `~/.claude/skills/garmin/SKILL.md`, then start a new session.

## Example questions

- How did I sleep last night?
- Analyse my last run.
- How many km did I run this year?
- Compare this month with last month.

## Disclaimer

Unofficial project, not affiliated with or endorsed by Garmin. The figures are a watch's estimates, not medical advice.
