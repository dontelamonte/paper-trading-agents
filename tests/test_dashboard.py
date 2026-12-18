from paper_agents.core.ledger import Ledger, Trade
from paper_agents.dashboard import write_dashboard
from paper_agents.runlog import record_run


def test_dashboard_renders(tmp_path):
    led = Ledger(str(tmp_path / "ledger.csv"))
    w = led.add(Trade(strategy="7. Prediction markets (Jev)", asset="NYC high 39 or below", side="Long",
                      entry_price=0.05, quantity=100, model_prob=0.2, notes="weather; x", entry_date="2026-12-18"))
    w.close(1.0, exit_date="2026-12-19")
    led.add(Trade(strategy="2. BTC swing", asset="BTC", side="Long", entry_price=90000, quantity=0.01,
                  fee_rate=0.0007, entry_date="2026-12-18"))
    r = led.add(Trade(strategy="2. BTC swing (ratchet test)", asset="BTC", side="Short", entry_price=90000,
                      quantity=0.01, entry_date="2026-12-10"))
    r.close(91000, exit_date="2026-12-12")
    record_run(str(tmp_path), "weather", True)
    record_run(str(tmp_path), "btc", False, "binance down")
    html = open(write_dashboard(led, str(tmp_path), {})).read()
    assert "Paper trading dashboard" in html and "+$95.00" in html
    assert "Needs attention" in html and "binance down" in html
    assert "<svg" in html
