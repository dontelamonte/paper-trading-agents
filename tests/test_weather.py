from datetime import datetime
from zoneinfo import ZoneInfo

from paper_agents.core.kalshi import parse_market
from paper_agents.core.ledger import Ledger
from paper_agents.weather import agent
from paper_agents.weather.model import bracket_probability, event_date


def br(lo, hi, kind="between", ask=None, ticker="T", result=""):
    return parse_market({"ticker": ticker, "event_ticker": "KXHIGHNY-26DEC20", "strike_type": kind,
                         "floor_strike": lo, "cap_strike": hi, "yes_ask": ask, "result": result,
                         "yes_sub_title": f"{lo}-{hi}"})


def test_event_date():
    assert event_date("KXHIGHNY-26NOV14") == "2026-11-14"


def test_probabilities_sum_to_one():
    members = [40 + (i % 7) for i in range(50)]
    parts = [br(None, 38, "less")] + [br(k, k + 1) for k in range(38, 50, 2)] + [br(49, None, "greater")]
    total = sum(bracket_probability(members, b) for b in parts)
    assert abs(total - 1) < 1e-6


NYC_ONLY = {"NYC": {"series": "KXHIGHNY", "lat": 0, "lon": 0, "tz": "America/New_York"}}
NOCAL = {"weather": {"require_calibration": False, "cities": NYC_ONLY}}
NOFILES = {"forecast_log": None, "bias_path": None}


class FakeKalshi:
    def __init__(self, brackets):
        self.brackets = brackets

    def markets(self, **kw):
        return self.brackets

    def market(self, ticker):
        return next(b for b in self.brackets if b.ticker == ticker)


def test_agent_buys_underpriced_bracket_and_respects_cap(tmp_path):
    members = [50.0 + i % 10 for i in range(40)]  # spread 50-59F
    brackets = [br(54, 55, ask=8, ticker="HOT"), br(40, 41, ask=3, ticker="COLD")]
    led = Ledger(str(tmp_path / "l.csv"))
    now = datetime(2026, 12, 19, 9, tzinfo=ZoneInfo("America/New_York"))
    rep = agent.run(led, NOCAL, kalshi=FakeKalshi(brackets), member_fetch=lambda *a: members, now=now, **NOFILES)
    assert [t.market_ticker for t in rep["opened"]] == ["HOT"]
    t = rep["opened"][0]
    assert t.notional + t.entry_fee <= 20
    # second run does not double up
    rep2 = agent.run(led, NOCAL, kalshi=FakeKalshi(brackets), member_fetch=lambda *a: members, now=now, **NOFILES)
    assert rep2["opened"] == []


def test_agent_settles(tmp_path):
    members = [50.0 + i % 10 for i in range(40)]
    led = Ledger(str(tmp_path / "l.csv"))
    now = datetime(2026, 12, 19, 9, tzinfo=ZoneInfo("America/New_York"))
    agent.run(led, NOCAL, kalshi=FakeKalshi([br(54, 55, ask=8, ticker="HOT")]), member_fetch=lambda *a: members, now=now, **NOFILES)
    settled = FakeKalshi([br(54, 55, ask=8, ticker="HOT", result="yes")])
    rep = agent.run(led, NOCAL, kalshi=settled, member_fetch=lambda *a: members, now=now, **NOFILES)
    assert rep["settled"][0].exit_price == 1.0 and rep["settled"][0].net_pnl() > 0


def test_huge_gap_goes_to_watch_list(tmp_path):
    members = [38.0] * 40
    led = Ledger(str(tmp_path / "l.csv"))
    now = datetime(2026, 12, 18, 9, tzinfo=ZoneInfo("America/New_York"))
    cfg = {"weather": {"watch_path": str(tmp_path / "w.csv"), "require_calibration": False,
                       "cities": {"NYC": {"series": "KXHIGHNY", "lat": 0, "lon": 0, "tz": "America/New_York"}}}}
    rep = agent.run(led, cfg, kalshi=FakeKalshi([br(None, 40, "less", ask=5, ticker="T40")]),
                    member_fetch=lambda *a: members, now=now)
    assert rep["opened"] == [] and rep["watch"][0][1] == "T40"
    assert (tmp_path / "w.csv").exists()


# ---------- calibration ----------

from paper_agents.weather import calibrate as cal

CLI_FINAL = """
CLIMATE REPORT
NATIONAL WEATHER SERVICE NEW YORK, NY
...THE CENTRAL PARK NY CLIMATE SUMMARY FOR DECEMBER 19 2026...

WEATHER ITEM   OBSERVED TIME   RECORD YEAR NORMAL DEPARTURE LAST
                VALUE   (LST)  VALUE       VALUE  FROM      YEAR
...................................................................
TEMPERATURE (F)
 YESTERDAY
  MAXIMUM         42   1:52 PM  65    1971  41      1       38
  MINIMUM         31   6:40 AM   8    1919  30      1       29
"""

CLI_PRELIM = CLI_FINAL.replace("YESTERDAY", "TODAY")


def test_parse_cli_final_and_prelim():
    assert cal.parse_cli(CLI_FINAL) == ("2026-12-19", 42.0)
    assert cal.parse_cli(CLI_PRELIM) is None


def test_fetch_observed_uses_newest_final():
    older = CLI_FINAL.replace("MAXIMUM         42", "MAXIMUM         40")
    pages = {"list": {"@graph": [{"id": "a"}, {"id": "b"}, {"id": "c"}]},
             "a": {"productText": CLI_PRELIM}, "b": {"productText": CLI_FINAL}, "c": {"productText": older}}

    def fetch(url, params=None):
        return pages["list"] if url.endswith("/NYC") else pages[url.rsplit("/", 1)[1]]
    assert cal.fetch_observed("NYC", fetch=fetch) == {"2026-12-19": 42.0}


def test_record_forecast_keeps_first_day_ahead(tmp_path):
    p = str(tmp_path / "f.csv")
    assert not cal.record_forecast("NYC", "2026-12-19", [38, 39, 40], "2026-12-19", p)  # same day
    assert cal.record_forecast("NYC", "2026-12-19", [38, 39, 40], "2026-12-18", p)
    assert not cal.record_forecast("NYC", "2026-12-19", [50, 51, 52], "2026-12-18", p)  # duplicate
    assert cal.load_forecasts(p) == {("NYC", "2026-12-19"): 39.0}


def test_compute_bias():
    days = [f"2026-12-{d:02d}" for d in range(1, 11)]
    forecasts = {("NYC", d): 40.0 for d in days}
    observed = {d: 42.0 + (1 if i % 2 else -1) for i, d in enumerate(days)}
    r = cal.compute_bias(forecasts, observed, "NYC")
    assert r["status"] == "ok" and r["bias"] == 2.0 and r["spread"] == 1.5
    few = cal.compute_bias({k: v for k, v in list(forecasts.items())[:3]}, observed, "NYC")
    assert few["status"].startswith("need")
    broken = cal.compute_bias(forecasts, {d: 60.0 for d in days}, "NYC")
    assert "broken" in broken["status"]


def test_uncalibrated_city_only_records(tmp_path):
    members = [50.0 + i % 10 for i in range(40)]
    brackets = [br(54, 55, ask=8, ticker="HOT")]
    led = Ledger(str(tmp_path / "l.csv"))
    cfg = {"weather": {"cities": {"NYC": {"series": "KXHIGHNY", "lat": 0, "lon": 0, "tz": "America/New_York"}}}}
    now = datetime(2026, 12, 19, 9, tzinfo=ZoneInfo("America/New_York"))
    rep = agent.run(led, cfg, kalshi=FakeKalshi(brackets), member_fetch=lambda *a: members, now=now,
                    forecast_log=str(tmp_path / "f.csv"), bias_path=str(tmp_path / "b.json"))
    assert rep["opened"] == [] and rep["recorded"] == 1
    assert any("not calibrated" in s for s in rep["skipped"])


def test_calibrated_city_applies_bias(tmp_path):
    import json
    members = [40.0] * 40
    bias_path = tmp_path / "b.json"
    bias_path.write_text(json.dumps({"NYC": {"days": 10, "bias": 3.0, "spread": 1.5, "status": "ok"}}))
    led = Ledger(str(tmp_path / "l.csv"))
    cfg = {"weather": {"cities": NYC_ONLY, "max_median_gap_f": None}}
    now = datetime(2026, 12, 19, 9, tzinfo=ZoneInfo("America/New_York"))
    # With +3F bias the model centers on 43F, so the 42-43 bracket at 20c has an edge.
    rep = agent.run(led, cfg, kalshi=FakeKalshi([br(42, 43, ask=20, ticker="B43"), br(38, 39, ask=20, ticker="B39")]),
                    member_fetch=lambda *a: members, now=now, forecast_log=None, bias_path=str(bias_path))
    assert [t.market_ticker for t in rep["opened"]] == ["B43"]


def _priced(lo, hi, kind, bid, ask, ticker):
    b = br(lo, hi, kind, ask=ask, ticker=ticker)
    b.yes_bid = bid / 100
    return b


def test_market_median():
    from paper_agents.weather.model import market_median
    evb = [_priced(None, 40, "less", 5, 6, "L"), _priced(40, 41, "between", 20, 22, "A"),
           _priced(42, 43, "between", 50, 52, "B"), _priced(44, 45, "between", 20, 22, "C"),
           _priced(45, None, "greater", 3, 4, "G")]
    assert 42.0 < market_median(evb) < 43.5


def test_event_skipped_when_model_and_market_disagree(tmp_path):
    members = [38.0 + (i % 3) for i in range(40)]  # model middle ~39F
    evb = [_priced(None, 40, "less", 1, 2, "L"), _priced(40, 41, "between", 4, 5, "A"),
           _priced(42, 43, "between", 50, 52, "B"), _priced(44, 45, "between", 30, 32, "C"),
           _priced(45, None, "greater", 8, 9, "G")]  # market middle ~43F
    led = Ledger(str(tmp_path / "l.csv"))
    now = datetime(2026, 12, 19, 9, tzinfo=ZoneInfo("America/New_York"))
    cfg = {"weather": {"require_calibration": False, "cities": NYC_ONLY, "watch_path": str(tmp_path / "w.csv")}}
    rep = agent.run(led, cfg, kalshi=FakeKalshi(evb), member_fetch=lambda *a: members, now=now, **NOFILES)
    assert rep["opened"] == []
    assert any("too far apart" in s and "middle" in s for s in rep["skipped"])


def test_min_price_skips_penny_contracts(tmp_path):
    members = [50.0 + i % 10 for i in range(40)]
    led = Ledger(str(tmp_path / "l.csv"))
    now = datetime(2026, 12, 19, 9, tzinfo=ZoneInfo("America/New_York"))
    rep = agent.run(led, NOCAL, kalshi=FakeKalshi([br(54, 55, ask=2, ticker="PENNY")]),
                    member_fetch=lambda *a: members, now=now, **NOFILES)
    assert rep["opened"] == []
