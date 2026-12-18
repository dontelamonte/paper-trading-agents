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


class FakeKalshi:
    def __init__(self, brackets):
        self.brackets = brackets

    def markets(self, **kw):
        return self.brackets

    def market(self, ticker):
        return next(b for b in self.brackets if b.ticker == ticker)


def test_agent_buys_underpriced_bracket_and_respects_cap(tmp_path):
    members = [50.0 + i % 10 for i in range(40)]  # spread 50-59F
    brackets = [br(54, 55, ask=10, ticker="HOT"), br(40, 41, ask=3, ticker="COLD")]
    led = Ledger(str(tmp_path / "l.csv"))
    now = datetime(2026, 12, 19, 9, tzinfo=ZoneInfo("America/New_York"))
    rep = agent.run(led, {}, kalshi=FakeKalshi(brackets), member_fetch=lambda *a: members, now=now)
    assert [t.market_ticker for t in rep["opened"]] == ["HOT"]
    t = rep["opened"][0]
    assert t.notional + t.entry_fee <= 20
    # second run does not double up
    rep2 = agent.run(led, {}, kalshi=FakeKalshi(brackets), member_fetch=lambda *a: members, now=now)
    assert rep2["opened"] == []


def test_agent_settles(tmp_path):
    members = [50.0 + i % 10 for i in range(40)]
    led = Ledger(str(tmp_path / "l.csv"))
    now = datetime(2026, 12, 19, 9, tzinfo=ZoneInfo("America/New_York"))
    agent.run(led, {}, kalshi=FakeKalshi([br(54, 55, ask=10, ticker="HOT")]), member_fetch=lambda *a: members, now=now)
    settled = FakeKalshi([br(54, 55, ask=10, ticker="HOT", result="yes")])
    rep = agent.run(led, {}, kalshi=settled, member_fetch=lambda *a: members, now=now)
    assert rep["settled"][0].exit_price == 1.0 and rep["settled"][0].net_pnl() > 0


def test_huge_gap_goes_to_watch_list(tmp_path):
    members = [38.0] * 40
    led = Ledger(str(tmp_path / "l.csv"))
    now = datetime(2026, 12, 18, 9, tzinfo=ZoneInfo("America/New_York"))
    cfg = {"weather": {"watch_path": str(tmp_path / "w.csv"),
                       "cities": {"NYC": {"series": "KXHIGHNY", "lat": 0, "lon": 0, "tz": "America/New_York"}}}}
    rep = agent.run(led, cfg, kalshi=FakeKalshi([br(None, 40, "less", ask=5, ticker="T40")]),
                    member_fetch=lambda *a: members, now=now)
    assert rep["opened"] == [] and rep["watch"][0][1] == "T40"
    assert (tmp_path / "w.csv").exists()
