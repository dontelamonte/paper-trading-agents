"""Weather agent: paper bets on Kalshi daily high temperature brackets."""
from datetime import date, datetime
from zoneinfo import ZoneInfo

from ..core.edge import has_edge, stake_contracts
from ..core.http import DataError
from ..core.kalshi import KalshiClient, taker_fee
from ..core.ledger import Trade
from ..core.risk import RiskBook, RiskLimits
from ..core.settle import settle_kalshi
from .model import bracket_probability, event_date, fetch_member_highs

STRATEGY = "7. Prediction markets (Jev)"
DEFAULT_CITIES = {
    # Coordinates are the resolving station; confirm the station in each market's rules.
    "NYC": {"series": "KXHIGHNY", "lat": 40.7789, "lon": -73.9692, "tz": "America/New_York", "bias": 0.0},
}


def run(ledger, config, kalshi=None, member_fetch=fetch_member_highs, now=None):
    kalshi = kalshi or KalshiClient()
    wc = config.get("weather", {})
    limits = RiskLimits(**config.get("weather_risk", {"max_stake": 20, "max_open_per_group": 60}))
    book = RiskBook(ledger, STRATEGY, limits)
    cities = wc.get("cities", DEFAULT_CITIES)
    min_ratio = wc.get("min_ratio", 2.0)
    min_points = wc.get("min_points", 0.10)
    spread = wc.get("spread_f", 1.5)
    cutoff_hour = wc.get("same_day_cutoff_hour", 11)
    report = {"settled": [], "opened": [], "skipped": []}

    report["settled"] = settle_kalshi(ledger, STRATEGY, kalshi)

    for city, c in cities.items():
        local_now = (now or datetime.now(ZoneInfo(c["tz"]))).astimezone(ZoneInfo(c["tz"]))
        today = local_now.date().isoformat()
        try:
            brackets = kalshi.markets(series_ticker=c["series"], status="open")
        except DataError as exc:
            report["skipped"].append(f"{city}: Kalshi data error ({exc})")
            continue
        events = {}
        for b in brackets:
            if b.strike_type in ("between", "greater", "less"):
                events.setdefault(b.event_ticker, []).append(b)
        for ev, evb in events.items():
            day = event_date(ev)
            if day < today:
                continue
            if day == today and local_now.hour >= cutoff_hour:
                report["skipped"].append(f"{ev}: past same-day cutoff")
                continue
            try:
                members = member_fetch(c["lat"], c["lon"], day, c["tz"])
            except DataError as exc:
                report["skipped"].append(f"{ev}: forecast error ({exc})")
                continue
            group = ev
            for b in evb:
                p = bracket_probability(members, b, bias=c.get("bias", 0.0), spread=spread)
                if any(t.market_ticker == b.ticker for t in ledger.open_trades(STRATEGY)):
                    continue
                if not has_edge(p, b.yes_ask, min_ratio=min_ratio, min_points=min_points):
                    continue
                allowed = book.allowed_cost(group, today)
                n = stake_contracts(allowed, b.yes_ask, taker_fee)
                if n <= 0:
                    report["skipped"].append(f"{b.ticker}: risk cap reached")
                    continue
                t = ledger.add(Trade(
                    strategy=STRATEGY, asset=f"{city} high {b.title}", side="Long",
                    entry_price=b.yes_ask, quantity=n, entry_date=today,
                    entry_fee=taker_fee(b.yes_ask, n), model_prob=round(p, 4),
                    market_ticker=b.ticker, group=group,
                    notes=f"weather; model {p:.1%} vs ask {b.yes_ask:.2f}; {len(members)} members",
                ))
                report["opened"].append(t)
    ledger.save()
    return report
