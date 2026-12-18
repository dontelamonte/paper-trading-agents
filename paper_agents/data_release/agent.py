"""Data Release agent: paper bets on Kalshi brackets for scheduled economic releases.

Forecast inputs live in the config file (see config.example.json) and are updated by hand
or by a small script before each run, for example from the Cleveland Fed inflation nowcast.
"""
from datetime import datetime, timezone

from ..core.edge import has_edge, stake_contracts
from ..core.http import DataError
from ..core.kalshi import KalshiClient, taker_fee
from ..core.ledger import Trade
from ..core.risk import RiskBook, RiskLimits
from ..core.settle import settle_kalshi
from .model import bracket_probability

STRATEGY = "7. Prediction markets (Jev)"


def run(ledger, config, kalshi=None, now=None):
    kalshi = kalshi or KalshiClient()
    dc = config.get("data_release", {})
    limits = RiskLimits(**config.get("data_release_risk", {"max_stake": 25, "max_open_per_group": 100}))
    book = RiskBook(ledger, STRATEGY, limits)
    now = now or datetime.now(timezone.utc)
    report = {"settled": settle_kalshi(ledger, STRATEGY, kalshi), "opened": [], "skipped": []}

    for rel in dc.get("releases", []):
        release_at = datetime.fromisoformat(rel["release_time"])
        if release_at.tzinfo is None:
            release_at = release_at.replace(tzinfo=timezone.utc)
        days_left = (release_at - now).total_seconds() / 86400
        if days_left > rel.get("max_days_before", 7) or days_left < rel.get("min_days_before", 1):
            report["skipped"].append(f"{rel['name']}: outside entry window ({days_left:.1f} days left)")
            continue
        try:
            brackets = kalshi.markets(event_ticker=rel["event_ticker"], status="open")
        except DataError as exc:
            report["skipped"].append(f"{rel['name']}: Kalshi data error ({exc})")
            continue
        group = rel["event_ticker"]
        for b in brackets:
            if b.strike_type not in ("between", "greater", "less"):
                continue
            if any(t.market_ticker == b.ticker for t in ledger.open_trades(STRATEGY)):
                continue
            p = bracket_probability(b, rel["forecast_mean"], rel["forecast_sd"], rel.get("step", 0.1))
            if not has_edge(p, b.yes_ask, min_ratio=dc.get("min_ratio", 2.0), min_points=dc.get("min_points", 0.10)):
                continue
            n = stake_contracts(book.allowed_cost(group, now.date().isoformat()), b.yes_ask, taker_fee)
            if n <= 0:
                report["skipped"].append(f"{b.ticker}: risk cap reached")
                continue
            report["opened"].append(ledger.add(Trade(
                strategy=STRATEGY, asset=f"{rel['name']} {b.title}", side="Long", entry_price=b.yes_ask,
                quantity=n, entry_date=now.date().isoformat(), entry_fee=taker_fee(b.yes_ask, n),
                model_prob=round(p, 4), market_ticker=b.ticker, group=group,
                notes=f"data release; model {p:.1%} vs ask {b.yes_ask:.2f}; source {rel.get('source', '')}",
            )))
    ledger.save()
    return report
