from paper_agents.core.edge import has_edge, stake_contracts
from paper_agents.core.kalshi import parse_market, taker_fee
from paper_agents.core.ledger import Ledger, Trade
from paper_agents.core.risk import RiskBook, RiskLimits


def test_taker_fee_matches_kalshi_formula():
    assert taker_fee(0.50, 100) == 1.75
    assert taker_fee(0.03, 10) == 0.03  # 0.07*10*0.03*0.97 = 0.0204 -> rounds up to 3 cents


def test_parse_market_reads_cents_and_dollars():
    m = parse_market({"ticker": "A", "strike_type": "between", "floor_strike": 50, "cap_strike": 51,
                      "yes_ask": 4, "yes_bid": 2})
    assert m.yes_ask == 0.04 and m.contains(50) and m.contains(51) and not m.contains(52)
    m2 = parse_market({"ticker": "B", "strike_type": "greater", "floor_strike": 60, "yes_ask_dollars": "0.1200"})
    assert m2.yes_ask == 0.12 and m2.contains(61) and not m2.contains(60)


def test_edge_rule():
    assert has_edge(0.06, 0.03)
    assert not has_edge(0.05, 0.03)
    assert has_edge(0.45, 0.30)          # 15 points above
    assert not has_edge(0.90, 0.80)      # too expensive to be asymmetric


def test_stake_includes_fee():
    n = stake_contracts(20, 0.04, taker_fee)
    assert n * 0.04 + taker_fee(0.04, n) <= 20 and n > 400


def test_ledger_roundtrip_and_pnl(tmp_path):
    path = tmp_path / "ledger.csv"
    led = Ledger(str(path))
    t = led.add(Trade(strategy="S", asset="BTC", side="Short", entry_price=100, quantity=2, fee_rate=0.001))
    t.close(90, exit_date="2026-12-20")
    led.save()
    again = Ledger(str(path))
    t2 = again.trades[0]
    assert t2.gross_pnl() == 20
    assert abs(t2.fees() - 0.38) < 1e-9
    assert again.export_log_rows()[0]["net_pnl"] == round(20 - 0.38, 4)


def test_risk_caps(tmp_path):
    led = Ledger(str(tmp_path / "l.csv"))
    limits = RiskLimits(account_size=1000, max_stake=20, max_open_pct=0.15, max_open_per_group=60)
    book = RiskBook(led, "S", limits)
    assert book.allowed_cost("g") == 20
    led.add(Trade(strategy="S", asset="x", side="Long", entry_price=0.5, quantity=100, group="g"))
    assert book.allowed_cost("g") == 10
    lost = led.add(Trade(strategy="S", asset="y", side="Long", entry_price=0.5, quantity=60, group="h"))
    lost.close(0.0, exit_date="2026-12-18")
    assert book.allowed_cost("z", today="2026-12-18") == 0  # daily loss stop hit
