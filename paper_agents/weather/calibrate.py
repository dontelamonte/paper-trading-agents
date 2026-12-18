"""Learn each city's forecast bias from what actually happened.

Kalshi settles weather markets on the National Weather Service daily climate report (CLI)
for one station. Gridded forecast models often run a few degrees warm or cold at that
exact spot, so before trusting the model we compare:

  forecast: the ensemble median the agent recorded the day before (data/weather_forecasts.csv)
  observed: the station's official high from the NWS CLI report

bias = average(observed - forecast). The agent adds it to every ensemble member.
spread = how far off the corrected forecast usually is, so probabilities get wider when
the model is less reliable at that station.
"""
import csv
import json
import os
import re
import statistics
from datetime import date, datetime

from ..core.http import DataError, get_json

NWS_PRODUCTS = "https://api.weather.gov/products/types/CLI/locations/{loc}"
NWS_PRODUCT = "https://api.weather.gov/products/{pid}"
FORECAST_LOG = "data/weather_forecasts.csv"
BIAS_FILE = "data/weather_bias.json"
MIN_DAYS = 7          # below this, bias is too noisy to use
MAX_ABS_BIAS = 6.0    # larger than this means something is broken, not biased
MIN_SPREAD = 1.5

_MONTHS = ["JANUARY", "FEBRUARY", "MARCH", "APRIL", "MAY", "JUNE", "JULY", "AUGUST",
           "SEPTEMBER", "OCTOBER", "NOVEMBER", "DECEMBER"]


# ---------- recording forecasts (called by the agent on every run) ----------

def record_forecast(city, day, members, made_on, path=FORECAST_LOG):
    """Keep the first forecast made the day before `day` (the one bets are based on)."""
    if made_on >= day:
        return False
    existing = load_forecasts(path)
    if (city, day) in existing:
        return False
    new = not os.path.exists(path)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "a", newline="") as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(["city", "day", "made_on", "median", "members"])
        w.writerow([city, day, made_on, round(statistics.median(members), 2), len(members)])
    return True


def load_forecasts(path=FORECAST_LOG):
    out = {}
    if not os.path.exists(path):
        return out
    with open(path, newline="") as fh:
        for row in csv.DictReader(fh):
            out[(row["city"], row["day"])] = float(row["median"])
    return out


# ---------- observed highs from the NWS climate report ----------

def parse_cli(text):
    """Return (iso_date, max_temp_f) for a final CLI report, or None.

    Final reports (issued the next morning) list the day's numbers under YESTERDAY.
    Afternoon reports say TODAY and are preliminary, so they are ignored."""
    m = re.search(r"CLIMATE SUMMARY FOR\s+([A-Z]+)\s+(\d{1,2})\s+(\d{4})", text)
    if not m or m.group(1) not in _MONTHS:
        return None
    day = date(int(m.group(3)), _MONTHS.index(m.group(1)) + 1, int(m.group(2))).isoformat()
    t = re.search(r"TEMPERATURE \(F\)\s*\n\s*(YESTERDAY|TODAY)\s*\n\s*MAXIMUM\s+(-?\d+)", text)
    if not t or t.group(1) != "YESTERDAY":
        return None
    return day, float(t.group(2))


def fetch_observed(loc, limit=30, fetch=get_json):
    """{iso_date: official high} from the latest CLI reports for an NWS location code."""
    listing = fetch(NWS_PRODUCTS.format(loc=loc))
    items = (listing.get("@graph") or [])[:limit]
    if not items:
        raise DataError(f"no CLI reports for {loc}")
    observed = {}
    for item in items:
        pid = item.get("id")
        if not pid:
            continue
        product = fetch(NWS_PRODUCT.format(pid=pid))
        parsed = parse_cli(product.get("productText") or "")
        if parsed and parsed[0] not in observed:  # listing is newest first
            observed[parsed[0]] = parsed[1]
    return observed


# ---------- bias ----------

def compute_bias(forecasts, observed, city):
    errors = [observed[d] - f for (c, d), f in forecasts.items() if c == city and d in observed]
    if len(errors) < MIN_DAYS:
        return {"days": len(errors), "bias": 0.0, "spread": None, "status": f"need {MIN_DAYS} days"}
    bias = statistics.mean(errors)
    if abs(bias) > MAX_ABS_BIAS:
        return {"days": len(errors), "bias": 0.0, "spread": None,
                "status": f"bias {bias:+.1f}F looks broken, check the station coordinates"}
    resid = [e - bias for e in errors]
    spread = max(MIN_SPREAD, statistics.pstdev(resid))
    return {"days": len(errors), "bias": round(bias, 2), "spread": round(spread, 2), "status": "ok"}


def calibrate(cities, fetch=get_json, forecast_path=FORECAST_LOG, bias_path=BIAS_FILE):
    forecasts = load_forecasts(forecast_path)
    results = {}
    for city, c in cities.items():
        loc = c.get("nws_cli")
        if not loc:
            results[city] = {"days": 0, "bias": 0.0, "spread": None, "status": "no nws_cli code in config"}
            continue
        try:
            observed = fetch_observed(loc, fetch=fetch)
        except DataError as exc:
            results[city] = {"days": 0, "bias": 0.0, "spread": None, "status": f"NWS error: {exc}"}
            continue
        results[city] = compute_bias(forecasts, observed, city)
    results["_updated"] = datetime.now().isoformat(timespec="minutes")
    os.makedirs(os.path.dirname(bias_path) or ".", exist_ok=True)
    with open(bias_path, "w") as fh:
        json.dump(results, fh, indent=2)
    return results


def load_bias(path=BIAS_FILE):
    if not os.path.exists(path):
        return {}
    with open(path) as fh:
        data = json.load(fh)
    return {k: v for k, v in data.items() if not k.startswith("_") and v.get("status") == "ok"}
