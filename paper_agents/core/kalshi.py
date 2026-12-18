"""Read-only Kalshi market data (public endpoints, no login) and fee math.

Field names follow Kalshi's v2 market objects. Kalshi has been adding *_dollars price
fields next to the older cent fields, so both are read.
"""
import math
from dataclasses import dataclass
from typing import Optional

from .http import get_json, DataError

BASE_URL = "https://api.elections.kalshi.com/trade-api/v2"
TAKER_FEE_COEF = 0.07  # fee = ceil_to_cent(0.07 * contracts * P * (1 - P)); makers pay 0 on most markets


def taker_fee(price, contracts, coef=TAKER_FEE_COEF):
    raw = coef * contracts * price * (1 - price)
    return math.ceil(round(raw * 100, 6)) / 100.0


def _price(market, cents_key, dollars_key):
    if market.get(dollars_key) not in (None, ""):
        return float(market[dollars_key])
    if market.get(cents_key) not in (None, ""):
        return float(market[cents_key]) / 100.0
    return None


@dataclass
class Bracket:
    ticker: str
    event_ticker: str
    title: str
    strike_type: str            # between | greater | less (others are skipped)
    floor: Optional[float]
    cap: Optional[float]
    yes_ask: Optional[float]    # dollars, 0..1
    yes_bid: Optional[float]
    status: str
    result: str                 # "yes", "no" or "" while open
    rules: str

    def contains(self, value):
        """Whether an integer reading resolves this bracket to Yes.
        Kalshi 'between' brackets are inclusive of both strikes; 'greater' is strictly above
        floor_strike and 'less' strictly below cap_strike. Always confirm against the rules text."""
        if self.strike_type == "between":
            return self.floor <= value <= self.cap
        if self.strike_type == "greater":
            return value > self.floor
        if self.strike_type == "less":
            return value < self.cap
        raise ValueError(f"unsupported strike_type {self.strike_type}")


def parse_market(m):
    return Bracket(
        ticker=m.get("ticker", ""),
        event_ticker=m.get("event_ticker", ""),
        title=m.get("yes_sub_title") or m.get("subtitle") or m.get("title", ""),
        strike_type=m.get("strike_type", ""),
        floor=m.get("floor_strike"),
        cap=m.get("cap_strike"),
        yes_ask=_price(m, "yes_ask", "yes_ask_dollars"),
        yes_bid=_price(m, "yes_bid", "yes_bid_dollars"),
        status=m.get("status", ""),
        result=(m.get("result") or "").lower(),
        rules=m.get("rules_primary", ""),
    )


class KalshiClient:
    def __init__(self, base_url=BASE_URL, fetch=get_json):
        self.base_url = base_url
        self.fetch = fetch

    def markets(self, series_ticker=None, event_ticker=None, status="open"):
        params = {"limit": 200}
        if series_ticker:
            params["series_ticker"] = series_ticker
        if event_ticker:
            params["event_ticker"] = event_ticker
        if status:
            params["status"] = status
        out, cursor = [], None
        for _ in range(20):
            if cursor:
                params["cursor"] = cursor
            data = self.fetch(f"{self.base_url}/markets", params=dict(params))
            out.extend(parse_market(m) for m in data.get("markets", []))
            cursor = data.get("cursor")
            if not cursor:
                break
        return out

    def market(self, ticker):
        data = self.fetch(f"{self.base_url}/markets/{ticker}")
        if "market" not in data:
            raise DataError(f"no market {ticker}")
        return parse_market(data["market"])
