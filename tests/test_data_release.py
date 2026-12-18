from datetime import datetime, timezone

from paper_agents.core.kalshi import parse_market
from paper_agents.core.ledger import Ledger
from paper_agents.data_release import agent
from paper_agents.data_release.model import bracket_probability


def b(lo, hi, kind="between", ask=None, t="T"):
    return parse_market({"ticker": t, "event_ticker": "KXCPI-27JAN", "strike_type": kind,
                         "floor_strike": lo, "cap_strike": hi, "yes_ask": ask})


def test_bracket_probs_sum():
    parts = [b(None, 0.0, "less"), b(0.0, 0.0), b(0.1, 0.1), b(0.2, 0.2), b(0.3, 0.3), b(0.3, None, "greater")]
    assert abs(sum(bracket_probability(x, 0.2, 0.1) for x in parts) - 1) < 1e-9


class FK:
    def __init__(self, br): self.br = br
    def markets(self, **kw): return self.br
    def market(self, t): return next(x for x in self.br if x.ticker == t)


CFG = {"data_release": {"releases": [{"name": "CPI", "event_ticker": "KXCPI-27JAN",
        "release_time": "2027-01-13T13:30:00+00:00", "forecast_mean": 0.3, "forecast_sd": 0.1}]}}


def test_window_and_entry(tmp_path):
    led = Ledger(str(tmp_path / "l.csv"))
    brs = [b(0.3, 0.3, ask=15, t="MID"), b(0.0, 0.0, ask=15, t="LOW")]
    early = agent.run(led, CFG, kalshi=FK(brs), now=datetime(2026, 12, 20, tzinfo=timezone.utc))
    assert early["opened"] == []
    rep = agent.run(led, CFG, kalshi=FK(brs), now=datetime(2027, 1, 9, tzinfo=timezone.utc))
    assert [t.market_ticker for t in rep["opened"]] == ["MID"]
