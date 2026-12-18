"""BTC Swing agent: daily breakout with trend filter, long or short, paper only."""
import json
import os
from datetime import datetime, timezone

from ..core.http import get_json, DataError
from ..core.ledger import Trade
from .exits import POLICIES
from .signals import atr, entry_signal

STRATEGY = "2. BTC swing"
KLINES_URL = "https://api.binance.us/api/v3/klines"


def fetch_daily_candles(symbol="BTCUSDT", limit=200, fetch=get_json, now_ms=None):
    rows = fetch(KLINES_URL, params={"symbol": symbol, "interval": "1d", "limit": limit})
    now_ms = now_ms or int(datetime.now(timezone.utc).timestamp() * 1000)
    candles = []
    for r in rows:
        if int(r[6]) > now_ms:  # candle still open
            continue
        candles.append({"date": datetime.fromtimestamp(int(r[0]) / 1000, timezone.utc).date().isoformat(),
                        "open": float(r[1]), "high": float(r[2]), "low": float(r[3]), "close": float(r[4])})
    if len(candles) < 60:
        raise DataError(f"only {len(candles)} closed candles")
    return candles


def _load_state(path):
    if os.path.exists(path):
        with open(path) as fh:
            return json.load(fh)
    return {}


def _save_state(path, state):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w") as fh:
        json.dump(state, fh, indent=2)


def _trade_by_id(ledger, trade_id):
    for t in ledger.trades:
        if t.trade_id == trade_id:
            return t
    return None


def run(ledger, config, state_path, candles=None):
    bc = config.get("btc", {})
    account = bc.get("account_size", 1000.0)
    risk_pct = bc.get("risk_pct", 0.01)
    max_leverage = bc.get("max_leverage", 2.0)
    fee_long = bc.get("fee_rate_long", 0.00019 + 0.0005)    # Binance.US taker + slippage
    fee_short = bc.get("fee_rate_short", 0.0005 + 0.0005)   # US perp taker + slippage (estimate)
    short_funding_daily = bc.get("short_funding_daily", 0.0003)  # + = shorts receive
    variants = bc.get("variants", ["partial_trail", "ratchet"])

    candles = candles or fetch_daily_candles(bc.get("symbol", "BTCUSDT"))
    last = candles[-1]
    a = atr(candles)
    state = _load_state(state_path)
    report = {"date": last["date"], "close": last["close"], "atr": a, "actions": []}

    for name in variants:
        policy = POLICIES[name]
        strategy = STRATEGY if name == "partial_trail" else f"{STRATEGY} ({name} test)"
        s = state.get(name)
        if s and s.get("last_date") == last["date"]:
            continue  # already processed this candle
        if s and s.get("trade_id"):
            t = _trade_by_id(ledger, s["trade_id"])
            if t and t.side == "Short":
                t.funding_other += round(t.entry_price * t.quantity * short_funding_daily, 4)
            for kind, price in policy.update(s, last, a):
                if kind == "partial" and t and t.quantity > 0:
                    half = round(t.quantity / 2, 8)
                    part = ledger.add(Trade(strategy=t.strategy, asset=t.asset, side=t.side,
                                            entry_price=t.entry_price, quantity=half, entry_date=t.entry_date,
                                            fee_rate=t.fee_rate, notes=f"{t.notes}; half at 2R"))
                    part.close(price, exit_date=last["date"])
                    t.quantity = round(t.quantity - half, 8)
                    report["actions"].append(f"{name}: took half at {price:,.0f}")
                elif kind == "exit" and t:
                    t.close(price, exit_date=last["date"], note=f"stop {price:,.0f}")
                    report["actions"].append(f"{name}: exited at {price:,.0f}")
                    s = None
            if s:
                s["last_date"] = last["date"]
                state[name] = s
            else:
                state.pop(name, None)
            continue

        side = entry_signal(candles)
        if side is None or a is None:
            continue
        stop_dist = policy.initial_atr_mult * a
        qty = (account * risk_pct) / stop_dist
        max_notional = account * (1.0 if side == "Long" else max_leverage)
        qty = min(qty, max_notional / last["close"])
        qty = round(qty, 6)
        if qty <= 0:
            continue
        t = ledger.add(Trade(strategy=strategy, asset="BTC", side=side, entry_price=last["close"],
                             quantity=qty, entry_date=last["date"],
                             fee_rate=fee_long if side == "Long" else fee_short,
                             notes=f"{name}; {side} breakout; ATR {a:,.0f}"))
        sign = 1 if side == "Long" else -1
        state[name] = {"trade_id": t.trade_id, "side": side, "entry": last["close"], "risk": stop_dist,
                       "stop": last["close"] - sign * stop_dist, "peak": last["close"],
                       "half_taken": False, "last_date": last["date"]}
        report["actions"].append(f"{name}: opened {side} {qty} BTC at {last['close']:,.0f}")

    ledger.save()
    _save_state(state_path, state)
    return report
