"""Daily summary across all agents: P&L, open exposure and calibration."""
from collections import defaultdict


def summarize(ledger):
    by = defaultdict(lambda: {"open": 0, "closed": 0, "wins": 0, "net": 0.0, "fees": 0.0, "open_cost": 0.0})
    for t in ledger.trades:
        s = by[t.strategy]
        if t.status == "open":
            s["open"] += 1
            s["open_cost"] += t.notional + t.entry_fee
        else:
            s["closed"] += 1
            s["wins"] += t.net_pnl() > 0
            s["net"] += t.net_pnl()
            s["fees"] += t.fees()
    return dict(by)


def calibration(ledger, bins=(0, 0.05, 0.1, 0.2, 0.35, 0.5, 1.0)):
    """For settled prediction bets: average model probability vs actual hit rate per bin."""
    rows = []
    bets = [t for t in ledger.trades if t.status == "closed" and t.model_prob is not None]
    for lo, hi in zip(bins[:-1], bins[1:]):
        inside = [t for t in bets if lo <= t.model_prob < hi]
        if inside:
            rows.append({"bin": f"{lo:.0%}-{hi:.0%}", "bets": len(inside),
                         "avg_model": sum(t.model_prob for t in inside) / len(inside),
                         "hit_rate": sum(t.exit_price == 1.0 for t in inside) / len(inside)})
    return rows
