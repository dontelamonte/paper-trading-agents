"""Settle open prediction market paper bets from Kalshi results."""
from datetime import date

from .http import DataError


def settle_kalshi(ledger, strategy, client, today=None):
    settled = []
    for t in ledger.open_trades(strategy):
        try:
            m = client.market(t.market_ticker)
        except DataError:
            continue
        if m.result in ("yes", "no"):
            won = (m.result == "yes") == (t.side == "Long")
            t.close(1.0 if won else 0.0, exit_date=today or date.today().isoformat(),
                    note=f"settled {m.result}")
            settled.append(t)
    return settled
