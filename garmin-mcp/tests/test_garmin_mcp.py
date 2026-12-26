import asyncio
import json
import sys
from pathlib import Path

import pytest
from garmin_personal_api import GarminPersonalApiClient, HttpError
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.server.mcpserver.exceptions import ToolError

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
import garmin_key  # noqa: E402
import garmin_mcp as g  # noqa: E402


def http(status):
    return HttpError(status_code=status, method="GET", url="https://x", response_text="")


class FakeClient:
    """Answers like the real client, and fails on methods the real one lacks."""

    def __init__(self, **answers):
        self.answers = answers

    def __getattr__(self, name):
        assert hasattr(GarminPersonalApiClient, name), name

        def call(*args, **kwargs):
            answer = self.answers.get(name)
            if isinstance(answer, Exception):
                raise answer
            return answer(*args, **kwargs) if callable(answer) else answer
        return call


@pytest.fixture
def use(monkeypatch):
    def install(**answers):
        monkeypatch.setattr(g, "session", lambda stale=None: FakeClient(**answers))
    return install


def test_every_metric_and_dataset_calls_a_real_method(use):
    use()
    assert set(g.TRENDS) == set(g.Metric.__args__)
    assert set(g.OTHER) == set(g.Dataset.__args__)
    out = json.loads(g.garmin_trends(list(g.TRENDS), "2026-12-01", "2026-12-02"))
    assert "errors" not in out and out["steps"] == "no data recorded"
    for name in g.OTHER:
        assert "errors" not in json.loads(g.garmin_other(name, "2026-12-01"))
    g.garmin_fitness(), g.garmin_day(), g.garmin_activity(1)


def test_one_failing_metric_does_not_hide_the_rest(use):
    use(get_daily_summaries={"data": [{"calendarDate": "2026-12-01", "movement": {"steps": {"value": 4200}}}]},
        get_daily_hrv=http(500), get_daily_sleep=http(404))
    out = json.loads(g.garmin_day("2026-12-01"))
    assert out["summary"]["steps"]["value"] == 4200
    assert "500" in out["errors"]["hrv"]
    assert out["sleep"] == "no data recorded"


def test_rate_limit_stops_everything(use):
    use(get_daily_summaries=http(429))
    with pytest.raises(ToolError, match="rate-limiting"):
        g.garmin_day("2026-12-01")


@pytest.fixture
def fresh(monkeypatch):
    monkeypatch.setattr(g, "_client", None)
    monkeypatch.setattr(g, "_renew_at", 0.0)
    monkeypatch.setattr(g, "stored_key", lambda: "key")


def test_token_is_reused_then_renewed_once_when_rejected(fresh, monkeypatch):
    tokens = []
    monkeypatch.setattr(g, "exchange", lambda key: tokens.append(key) or f"t{len(tokens)}")
    monkeypatch.setattr(g, "GarminPersonalApiClient", lambda t: FakeClient(
        get_daily_sleep=http(401) if t == "t1" else {"ok": t}, get_heart_rate_zones=[1]))
    g.fetch("get_heart_rate_zones"), g.fetch("get_heart_rate_zones")
    assert len(tokens) == 1
    assert g.fetch("get_daily_sleep", "2026-12-01") == {"ok": "t2"}


def test_rejected_key_gives_setup_help(fresh, monkeypatch):
    def refuse(key):
        raise http(401)
    monkeypatch.setattr(g, "exchange", refuse)
    with pytest.raises(ToolError, match="garmin_key.py"):
        g.garmin_day()


def test_errors_never_contain_the_key(monkeypatch):
    class Refused:
        ok, status_code, text = False, 401, "bad key SECRET"
    monkeypatch.setattr(garmin_key.requests, "post", lambda *a, **k: Refused())
    with pytest.raises(HttpError) as e:
        garmin_key.exchange("SECRET")
    assert "SECRET" not in str(e.value)


def test_activities_are_paged_and_totalled(use):
    rows = [{"activityId": i, "distance": 1000.0, "duration": 360.0,
             "activityType": {"typeKey": "running"}} for i in range(250)]
    use(search_activities=lambda start, limit, **_: rows[start:start + limit])
    out = json.loads(g.garmin_activities("2026-01-01"))
    assert out["totals"] == {"running": {"count": 250, "km": 250.0, "hours": 25.0}}


def test_long_ranges_are_split_without_gaps_or_overlap(monkeypatch):
    asked = []
    monkeypatch.setattr(g, "fetch", lambda m, a, b: asked.append((a, b)))
    g.in_chunks("x", "2026-11-01", "2026-12-20", 31)
    assert asked == [("2026-11-01", "2026-12-01"), ("2026-12-02", "2026-12-20")]


def test_weights_are_kilograms(use):
    use(get_weight_measurements={"dailyWeightSummaries": [
        {"summaryDate": "2026-12-20", "latestWeight": {"weight": 80000.0}}]})
    assert g.weights("2026-12-20", "2026-12-20") == [
        {"date": "2026-12-20", "weightKg": 80.0, "muscleKg": None}]


def test_long_output_is_cut_and_says_so():
    text = g.render({"series": [[i, i] for i in range(50_000)]})
    assert len(text) <= g.MAX_CHARS and "of 50000 items" in text


def test_bad_dates():
    for args in (("last week",), ("2026-12-05", "2026-12-01")):
        with pytest.raises(ToolError):
            g.garmin_activities(*args)


def test_server_over_stdio():
    async def run():
        params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "garmin_mcp.py")])
        async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
            await s.initialize()
            tools = {t.name for t in (await s.list_tools()).tools}
            return tools, await s.call_tool("garmin_activities", {"start": "nonsense"})

    tools, bad = asyncio.run(run())
    assert tools == {"garmin_day", "garmin_trends", "garmin_activities", "garmin_activity",
                     "garmin_fitness", "garmin_other"}
    assert bad.is_error and "Not a date" in bad.content[0].text
