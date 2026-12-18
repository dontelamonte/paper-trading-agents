"""Bracket probabilities for scheduled data releases (CPI, payrolls, Fed decisions).

The forecast (for example the Cleveland Fed inflation nowcast for CPI) gives a central
estimate. Historical forecast misses give the spread. Outcomes are treated as normal around
the forecast, rounded to the reporting precision (0.1 for CPI % change)."""
import math

from ..weather.model import normal_cdf


def bracket_probability(bracket, mean, sd, step=0.1):
    half = step / 2
    if bracket.strike_type == "between":
        lo, hi = bracket.floor - half, bracket.cap + half
    elif bracket.strike_type == "greater":
        lo, hi = bracket.floor + half, math.inf
    elif bracket.strike_type == "less":
        lo, hi = -math.inf, bracket.cap - half
    else:
        raise ValueError(bracket.strike_type)
    cdf = lambda x: 1.0 if x == math.inf else (0.0 if x == -math.inf else normal_cdf((x - mean) / sd))
    return cdf(hi) - cdf(lo)
