from paper_agents.btc import agent
from paper_agents.btc.exits import PartialTrail, Ratchet
from paper_agents.btc.signals import atr, entry_signal
from paper_agents.core.ledger import Ledger


def candles_trend(n=80, start=100.0, step=1.0):
    out, p = [], start
    for i in range(n):
        o = p
        p = p + step
        out.append({"date": f"d{i:03d}", "open": o, "high": max(o, p) + 0.5, "low": min(o, p) - 0.5, "close": p})
    return out


def test_signals():
    up = candles_trend()
    assert entry_signal(up) == "Long"
    assert entry_signal(candles_trend(step=-1.0, start=300)) == "Short"
    assert atr(up) > 0


def test_partial_trail_takes_half_then_trails():
    s = {"side": "Long", "entry": 100, "risk": 4, "stop": 96, "peak": 100, "half_taken": False}
    acts = PartialTrail().update(s, {"open": 101, "high": 109, "low": 100, "close": 108}, 2)
    assert acts == [("partial", 108)] and s["stop"] == 102
    acts = PartialTrail().update(s, {"open": 103, "high": 104, "low": 99, "close": 100}, 2)
    assert acts == [("exit", 102)]


def test_ratchet_locks_profit():
    s = {"side": "Long", "entry": 100, "risk": 6, "stop": 94, "peak": 100, "half_taken": False}
    Ratchet().update(s, {"open": 100, "high": 106, "low": 100, "close": 106}, 2)
    assert s["stop"] >= 103.9  # 65% of a 6% gain locked


def test_agent_full_cycle(tmp_path):
    led = Ledger(str(tmp_path / "l.csv"))
    state = str(tmp_path / "s.json")
    cs = candles_trend()
    rep = agent.run(led, {}, state, candles=cs)
    assert len(led.open_trades()) == 2  # default variant and ratchet test
    # price collapses: both should exit
    crash = cs + [{"date": "x1", "open": 150, "high": 150, "low": 120, "close": 121}]
    agent.run(led, {}, state, candles=crash)
    assert led.open_trades() == []
    assert all(t.exit_price is not None for t in led.trades)
