"""Command line: python -m paper_agents {weather|btc|data-release|summary|export} [--config config.json]"""
import argparse
import csv
import json
import os
import sys

from .core.http import DataError
from .core.ledger import LOG_COLUMNS, Ledger
from .summary import calibration, summarize


def load_config(path):
    if path and os.path.exists(path):
        with open(path) as fh:
            return json.load(fh)
    return {}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="paper_agents")
    ap.add_argument("command", choices=["weather", "btc", "data-release", "summary", "export"])
    ap.add_argument("--config", default="config.json")
    ap.add_argument("--data-dir", default="data")
    args = ap.parse_args(argv)
    config = load_config(args.config)
    ledger = Ledger(os.path.join(args.data_dir, "ledger.csv"))

    try:
        if args.command == "weather":
            from .weather.agent import run
            rep = run(ledger, config)
            _print_pm(rep)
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
        elif args.command == "export":
            w = csv.DictWriter(sys.stdout, fieldnames=LOG_COLUMNS)
            w.writeheader()
            w.writerows(ledger.export_log_rows())
    except DataError as exc:
        print(f"KILL SWITCH: data problem, no trades made. {exc}", file=sys.stderr)
        return 2
    return 0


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
