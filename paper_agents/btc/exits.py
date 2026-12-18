"""Exit policies. Each update() sees one new closed daily candle and returns actions.

State dict keys: side, entry, stop, risk (initial stop distance), peak, half_taken.
Actions: ("partial", price) closes half; ("exit", price) closes the rest.
"""


def _hit_stop(state, candle):
    if state["side"] == "Long" and candle["low"] <= state["stop"]:
        return min(candle["open"], state["stop"])  # gap below the stop fills at the open
    if state["side"] == "Short" and candle["high"] >= state["stop"]:
        return max(candle["open"], state["stop"])
    return None


def _favorable(state, price):
    return price - state["entry"] if state["side"] == "Long" else state["entry"] - price


def _move_stop(state, new_stop):
    if state["side"] == "Long":
        state["stop"] = max(state["stop"], new_stop)
    else:
        state["stop"] = min(state["stop"], new_stop)


class PartialTrail:
    """Default: 2x ATR initial stop, sell half at 2R, trail the rest at 3x ATR from the best close."""
    name = "partial_trail"
    initial_atr_mult = 2.0

    def update(self, state, candle, atr_value):
        actions = []
        fill = _hit_stop(state, candle)
        if fill is not None:
            return [("exit", fill)]
        sign = 1 if state["side"] == "Long" else -1
        target = state["entry"] + sign * 2 * state["risk"]
        reached = candle["high"] >= target if sign > 0 else candle["low"] <= target
        if not state["half_taken"] and reached:
            actions.append(("partial", target))
            state["half_taken"] = True
        best = max(state["peak"], candle["close"]) if sign > 0 else min(state["peak"], candle["close"])
        state["peak"] = best
        if state["half_taken"]:
            _move_stop(state, best - sign * 3 * atr_value)
        return actions


class Ratchet:
    """The screenshot's profit-locking ratchet: 3x ATR trail, lock 50% of profit at +2.5%,
    65% at +5%, trail tightens to 0.8x then 0.6x ATR."""
    name = "ratchet"
    initial_atr_mult = 3.0

    def update(self, state, candle, atr_value):
        fill = _hit_stop(state, candle)
        if fill is not None:
            return [("exit", fill)]
        sign = 1 if state["side"] == "Long" else -1
        best = max(state["peak"], candle["close"]) if sign > 0 else min(state["peak"], candle["close"])
        state["peak"] = best
        gain = _favorable(state, best)
        gain_pct = gain / state["entry"]
        mult = 3.0 if gain_pct < 0.025 else (0.8 if gain_pct < 0.05 else 0.6)
        _move_stop(state, best - sign * mult * atr_value)
        if gain_pct >= 0.05:
            _move_stop(state, state["entry"] + sign * 0.65 * gain)
        elif gain_pct >= 0.025:
            _move_stop(state, state["entry"] + sign * 0.50 * gain)
        return []


POLICIES = {p.name: p for p in (PartialTrail(), Ratchet())}
