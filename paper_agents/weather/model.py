"""Turn ensemble forecasts of the daily high into bracket probabilities."""
import math
import re
from datetime import date, datetime

from ..core.http import get_json, DataError

ENSEMBLE_URL = "https://ensemble-api.open-meteo.com/v1/ensemble"
DEFAULT_MODELS = "gfs025,ecmwf_ifs025"


def normal_cdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def fetch_member_highs(lat, lon, target_day, timezone, models=DEFAULT_MODELS, fetch=get_json):
    """Daily max temperature (F) from every ensemble member for target_day."""
    data = fetch(ENSEMBLE_URL, params={
        "latitude": lat, "longitude": lon, "daily": "temperature_2m_max",
        "models": models, "temperature_unit": "fahrenheit", "timezone": timezone, "forecast_days": 7,
    })
    daily = data.get("daily") or {}
    days = daily.get("time") or []
    if target_day not in days:
        raise DataError(f"{target_day} not in forecast days {days[:3]}...")
    i = days.index(target_day)
    values = []
    for key, series in daily.items():
        if key.startswith("temperature_2m_max") and isinstance(series, list):
            v = series[i]
            if v is not None:
                values.append(float(v))
    if len(values) < 10:
        raise DataError(f"only {len(values)} ensemble members for {target_day}")
    return values


def bracket_probability(member_highs, bracket, bias=0.0, spread=1.5):
    """P(bracket resolves Yes).

    Each member is treated as a normal around (member + bias) with sd `spread`, because raw
    ensembles are usually under-dispersed. Readings are whole degrees, so an integer reading k
    covers the interval [k - 0.5, k + 0.5)."""
    lo, hi = _bounds(bracket)
    total = 0.0
    for m in member_highs:
        mu = m + bias
        total += normal_cdf((hi - mu) / spread) - normal_cdf((lo - mu) / spread)
    return total / len(member_highs)


def _bounds(bracket):
    if bracket.strike_type == "between":
        return bracket.floor - 0.5, bracket.cap + 0.5
    if bracket.strike_type == "greater":
        return bracket.floor + 0.5, math.inf
    if bracket.strike_type == "less":
        return -math.inf, bracket.cap - 0.5
    raise ValueError(bracket.strike_type)


_MONTHS = {m: i for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], 1)}


def event_date(event_ticker):
    """KXHIGHNY-26NOV14 -> 2026-11-14."""
    m = re.search(r"-(\d{2})([A-Z]{3})(\d{2})$", event_ticker)
    if not m:
        raise ValueError(f"can't read a date from {event_ticker}")
    yy, mon, dd = m.groups()
    return date(2000 + int(yy), _MONTHS[mon], int(dd)).isoformat()
