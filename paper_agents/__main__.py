"""Command line: python -m paper_agents {weather|btc|data-release|summary|export|inspect|dashboard} [--config config.json]"""
import argparse
import csv
import json
import os
import sys

from .core.http import DataError
from .core.ledger import LOG_COLUMNS, Ledger
from .runlog import record_run
from .summary import calibration, summarize


AGENT_COMMANDS = ("weather", "btc", "data-release")


def load_config(path):
    if path and os.path.exists(path):
        with open(path) as fh:
            return json.load(fh)
    return {}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="paper_agents")
    ap.add_argument("command", choices=["weather", "btc", "data-release", "summary", "export", "inspect", "dashboard",
                                        "calibrate", "check-cities"])
    ap.add_argument("--no-open", action="store_true", help="dashboard: write the file without opening a browser")
    ap.add_argument("--publish", action="store_true", help="dashboard: also upload it to Vercel")
    ap.add_argument("ticker", nargs="?", help="market ticker for inspect")
    ap.add_argument("--config", default="config.json")
    ap.add_argument("--data-dir", default="data")
    args = ap.parse_args(argv)
    config = load_config(args.config)
    ledger = Ledger(os.path.join(args.data_dir, "ledger.csv"))

    try:
        if args.command == "weather":
            from .weather.agent import run
            rep = run(ledger, config, forecast_log=os.path.join(args.data_dir, "weather_forecasts.csv"),
                      bias_path=os.path.join(args.data_dir, "weather_bias.json"))
            _print_pm(rep)
            if rep.get("recorded"):
                print(f"recorded {rep['recorded']} forecasts for calibration")
        elif args.command == "calibrate":
            from .weather.agent import DEFAULT_CITIES
            from .weather.calibrate import calibrate
            res = calibrate(config.get("weather", {}).get("cities", DEFAULT_CITIES),
                            forecast_path=os.path.join(args.data_dir, "weather_forecasts.csv"),
                            bias_path=os.path.join(args.data_dir, "weather_bias.json"))
            for city, r in res.items():
                if city.startswith("_"):
                    continue
                extra = f"bias {r['bias']:+.1f}F, spread {r['spread']:.1f}F" if r["status"] == "ok" else r["status"]
                print(f"{city}: {r['days']} days compared, {extra}")
        elif args.command == "check-cities":
            _check_cities(config)
        elif args.command == "data-release":
            from .data_release.agent import run
            rep = run(ledger, config)
            _print_pm(rep)
        elif args.command == "btc":
            from .btc.agent import run
            rep = run(ledger, config, os.path.join(args.data_dir, "btc_state.json"))
            print(f"BTC {rep['date']} close {rep['close']:,.0f} ATR {rep['atr']:,.0f}")
            for a in rep["actions"] or ["no action"]:
                print("  " + a)
        elif args.command == "summary":
            for strat, s in summarize(ledger).items():
                win = f"{s['wins'] / s['closed']:.0%}" if s["closed"] else "n/a"
                print(f"{strat}: {s['closed']} closed, win {win}, net ${s['net']:.2f}, fees ${s['fees']:.2f}, "
                      f"{s['open']} open (${s['open_cost']:.2f})")
            for row in calibration(ledger):
                print(f"  model {row['bin']}: {row['bets']} bets, avg model {row['avg_model']:.1%}, hit {row['hit_rate']:.1%}")
        elif args.command == "dashboard":
            from .dashboard import write_dashboard
            path = write_dashboard(ledger, args.data_dir, config)
            print(f"dashboard written to {path}")
            if args.publish:
                from .publish import publish
                print(f"published to {publish(path, config)}")
            if not args.no_open:
                import webbrowser
                webbrowser.open("file://" + os.path.abspath(path))
        elif args.command == "inspect":
            _inspect(args.ticker, config)
        elif args.command == "export":
            w = csv.DictWriter(sys.stdout, fieldnames=LOG_COLUMNS)
            w.writeheader()
            w.writerows(ledger.export_log_rows())
    except DataError as exc:
        print(f"KILL SWITCH: data problem, no trades made. {exc}", file=sys.stderr)
        if args.command in AGENT_COMMANDS:
            record_run(args.data_dir, args.command, False, str(exc))
        return 2
    if args.command in AGENT_COMMANDS:
        record_run(args.data_dir, args.command, True)
    return 0


def _inspect(ticker, config):
    """Print a Kalshi market's raw strike fields and the forecast behind the model probability."""
    from .core.http import get_json
    from .core.kalshi import BASE_URL, parse_market
    from .weather.agent import DEFAULT_CITIES
    from .weather.model import bracket_probability, event_date, fetch_member_highs
    raw = get_json(f"{BASE_URL}/markets/{ticker}")["market"]
    for k in ("ticker", "event_ticker", "title", "subtitle", "yes_sub_title", "no_sub_title", "strike_type",
              "floor_strike", "cap_strike", "yes_bid", "yes_ask", "yes_bid_dollars", "yes_ask_dollars",
              "status", "result", "rules_primary"):
        print(f"{k}: {raw.get(k)}")
    b = parse_market(raw)
    city = next((c for c in config.get("weather", {}).get("cities", DEFAULT_CITIES).values()
                 if b.event_ticker.startswith(c["series"])), None)
    if city:
        day = event_date(b.event_ticker)
        m = sorted(fetch_member_highs(city["lat"], city["lon"], day, city["tz"]))
        print(f"forecast {day}: {len(m)} members, min {m[0]:.1f}F, median {m[len(m)//2]:.1f}F, max {m[-1]:.1f}F")
        from .weather.calibrate import load_bias
        name = next(k for k, v in config.get("weather", {}).get("cities", DEFAULT_CITIES).items() if v is city)
        cal = load_bias().get(name)
        bias = cal["bias"] if cal else city.get("bias", 0.0)
        spread = cal["spread"] if cal else 1.5
        print(f"model probability: {bracket_probability(m, b, bias=bias, spread=spread):.1%} "
              f"(bias {bias:+.1f}F, {'calibrated' if cal else 'not calibrated yet'})")


def _check_cities(config):
    """Print each configured series' settlement rule so the station can be confirmed."""
    from .core.http import get_json
    from .core.kalshi import BASE_URL
    from .weather.agent import DEFAULT_CITIES
    for city, c in config.get("weather", {}).get("cities", DEFAULT_CITIES).items():
        try:
            data = get_json(f"{BASE_URL}/markets", params={"series_ticker": c["series"], "status": "open", "limit": 1})
        except DataError as exc:
            print(f"{city} ({c['series']}): error {exc}")
            continue
        mk = (data.get("markets") or [None])[0]
        if not mk:
            print(f"{city} ({c['series']}): NO OPEN MARKETS, check the series ticker")
            continue
        print(f"{city} ({c['series']}, NWS {c.get('nws_cli')}): {mk.get('rules_primary')}")


def _print_pm(rep):
    for t in rep["settled"]:
        print(f"settled {t.market_ticker}: net ${t.net_pnl():.2f}")
    for t in rep["opened"]:
        print(f"opened {t.market_ticker}: {int(t.quantity)} @ {t.entry_price:.2f} (model {t.model_prob:.1%})")
    for s in rep["skipped"]:
        print(f"skipped {s}")
    if not (rep["settled"] or rep["opened"] or rep["skipped"]):
        print("no action")


if __name__ == "__main__":
    sys.exit(main())
