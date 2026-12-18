"""Weather agent: paper bets on Kalshi daily high temperature brackets."""
import statistics
from datetime import date, datetime
from zoneinfo import ZoneInfo

from ..core.edge import has_edge, stake_contracts
from ..core.http import DataError
from ..core.kalshi import KalshiClient, taker_fee
from ..core.ledger import Trade
from ..core.risk import RiskBook, RiskLimits
from ..core.settle import settle_kalshi
from .calibrate import load_bias, record_forecast
from .model import bracket_probability, event_date, fetch_member_highs, market_median

STRATEGY = "7. Prediction markets (Jev)"
DEFAULT_CITIES = {
    # Coordinates are each market's settlement station. Confirm with
    # `python -m paper_agents check-cities`, which prints every series' rules.
    # nws_cli is the National Weather Service climate report code used for calibration.
    "NYC": {"series": "KXHIGHNY", "lat": 40.7789, "lon": -73.9692, "tz": "America/New_York", "nws_cli": "NYC"},
    "CHI": {"series": "KXHIGHCHI", "lat": 41.7861, "lon": -87.7522, "tz": "America/Chicago", "nws_cli": "MDW"},
    "MIA": {"series": "KXHIGHMIA", "lat": 25.7881, "lon": -80.3169, "tz": "America/New_York", "nws_cli": "MIA"},
    "AUS": {"series": "KXHIGHAUS", "lat": 30.1831, "lon": -97.6799, "tz": "America/Chicago", "nws_cli": "AUS"},
    "LAX": {"series": "KXHIGHLAX", "lat": 33.9382, "lon": -118.3866, "tz": "America/Los_Angeles", "nws_cli": "LAX"},
    "DEN": {"series": "KXHIGHDEN", "lat": 39.8466, "lon": -104.6562, "tz": "America/Denver", "nws_cli": "DEN"},
    "PHL": {"series": "KXHIGHPHIL", "lat": 39.8683, "lon": -75.2311, "tz": "America/New_York", "nws_cli": "PHL"},
}


def run(ledger, config, kalshi=None, member_fetch=fetch_member_highs, now=None,
        forecast_log="data/weather_forecasts.csv", bias_path="data/weather_bias.json"):
    kalshi = kalshi or KalshiClient()
    wc = config.get("weather", {})
    limits = RiskLimits(**config.get("weather_risk", {"max_stake": 20, "max_open_per_group": 60}))
    book = RiskBook(ledger, STRATEGY, limits)
    cities = wc.get("cities", DEFAULT_CITIES)
    min_ratio = wc.get("min_ratio", 2.0)
    min_points = wc.get("min_points", 0.10)
    spread = wc.get("spread_f", 1.5)
    cutoff_hour = wc.get("same_day_cutoff_hour", 11)
    # A model far above a liquid market price usually means the model is miscalibrated
    # (gridded forecasts often run cold or warm at a given station). Those cases are
    # recorded to the watch list instead of bet, until bias is calibrated.
    max_gap = wc.get("max_gap", 0.35)
    # If the model's middle temperature and the market's differ by more than this,
    # the whole event is watched instead of bet: one side is badly wrong, and until
    # calibration shows otherwise, the market gets the benefit of the doubt.
    max_median_gap = wc.get("max_median_gap_f", 2.5)
    # Contracts this cheap lose money on average on Kalshi (favorite-longshot bias),
    # and the fee rounding eats a large share of the stake.
    min_price = wc.get("min_price", 0.03)
    watch_path = wc.get("watch_path", "data/weather_watch.csv")
    # Until a city has enough settled days to measure its bias, only watch, never bet,
    # unless require_calibration is turned off in config.
    require_cal = wc.get("require_calibration", True)
    learned = load_bias(bias_path) if bias_path else {}
    report = {"settled": [], "opened": [], "skipped": [], "watch": [], "recorded": 0}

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
            if forecast_log and record_forecast(city, day, members, today, forecast_log):
                report["recorded"] += 1
            cal = learned.get(city)
            if require_cal and not cal:
                report["skipped"].append(f"{ev}: {city} not calibrated yet, forecast recorded only")
                continue
            bias = cal["bias"] if cal else c.get("bias", 0.0)
            city_spread = cal["spread"] if cal and cal.get("spread") else spread
            group = ev
            mkt_mid = market_median(evb)
            if mkt_mid is not None and max_median_gap is not None:
                model_mid = statistics.median(members) + bias
                if abs(model_mid - mkt_mid) > max_median_gap:
                    report["watch"].append((today, ev, f"{model_mid:.1f}F middle", f"{mkt_mid:.1f}F middle"))
                    report["skipped"].append(
                        f"{ev}: model middle {model_mid:.1f}F vs market {mkt_mid:.1f}F, too far apart, added to watch list")
                    continue
            for b in evb:
                p = bracket_probability(members, b, bias=bias, spread=city_spread)
                if any(t.market_ticker == b.ticker for t in ledger.open_trades(STRATEGY)):
                    continue
                if not has_edge(p, b.yes_ask, min_ratio=min_ratio, min_points=min_points, min_price=min_price):
                    continue
                if p - b.yes_ask > max_gap:
                    report["watch"].append((today, b.ticker, f"{p:.0%}", f"{b.yes_ask:.2f}"))
                    report["skipped"].append(f"{b.ticker}: model {p:.0%} vs ask {b.yes_ask:.2f} too far apart, added to watch list")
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
    if report["watch"] and watch_path:
        _append_watch(watch_path, report["watch"])
    return report


def _append_watch(path, rows):
    import csv
    import os
    new = not os.path.exists(path)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "a", newline="") as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(["date", "ticker", "model_prob", "ask"])
        w.writerows(rows)
