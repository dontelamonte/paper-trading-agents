"""Indicators on daily candles. Candles are dicts with open, high, low, close."""


def sma(values, n):
    if len(values) < n:
        return None
    return sum(values[-n:]) / n


def atr(candles, n=14):
    """Wilder's average true range over the last n candles."""
    if len(candles) < n + 1:
        return None
    trs = []
    for prev, cur in zip(candles[:-1], candles[1:]):
        trs.append(max(cur["high"] - cur["low"], abs(cur["high"] - prev["close"]), abs(cur["low"] - prev["close"])))
    value = sum(trs[:n]) / n
    for tr in trs[n:]:
        value = (value * (n - 1) + tr) / n
    return value


def entry_signal(candles, ma_len=50, breakout_len=20):
    """'Long', 'Short' or None, judged on the last closed candle."""
    if len(candles) < max(ma_len, breakout_len + 1):
        return None
    closes = [c["close"] for c in candles]
    last = candles[-1]
    ma = sma(closes, ma_len)
    prior = candles[-(breakout_len + 1):-1]
    hi = max(c["high"] for c in prior)
    lo = min(c["low"] for c in prior)
    if last["close"] > ma and last["close"] > hi:
        return "Long"
    if last["close"] < ma and last["close"] < lo:
        return "Short"
    return None
