"""Static HTML dashboard built from the local ledger. No server, no external requests.

python -m paper_agents dashboard   -> writes data/dashboard.html and opens it.
The page reloads itself every 5 minutes, so re-running the command (for example from cron
after each agent run) keeps an open tab current.
"""
import csv
import html
import json
import os
from collections import defaultdict
from datetime import datetime, timezone

from .runlog import load_runs
from .summary import calibration

AGENTS = [
    # key, label, schedule note, run command, color
    ("weather", "Weather", "Kalshi temperature brackets", "weather", "#2563eb"),
    ("btc", "BTC Swing", "Daily breakout, long or short", "btc", "#d97706"),
    ("release", "Data Release", "CPI, jobs, Fed brackets", "data-release", "#0d9488"),
    ("ratchet", "BTC ratchet test", "Screenshot exit rule, for comparison", "btc", "#7c3aed"),
]
STALE_HOURS = 26


def agent_of(t):
    if t.strategy.startswith("2. BTC swing ("):
        return "ratchet"
    if t.strategy.startswith("2. BTC swing"):
        return "btc"
    if t.notes.startswith("data release"):
        return "release"
    return "weather"


def _money(x, sign=True):
    s = f"${abs(x):,.2f}"
    if not sign:
        return s
    return ("+" if x > 0 else "-" if x < 0 else "") + s


def _cls(x):
    return "pos" if x > 0 else "neg" if x < 0 else ""


def _esc(x):
    return html.escape(str(x))


def _age_hours(iso):
    try:
        t = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return None
    return (datetime.now(timezone.utc) - t).total_seconds() / 3600


def _equity_svg(series, colors, width=760, height=220):
    """series: {agent: [(date, cumulative_net)]}. Simple multi-line chart with a zero line."""
    pts = [p for s in series.values() for p in s]
    if not pts:
        return '<p class="muted">The chart appears once trades start closing.</p>'
    dates = sorted({d for d, _ in pts})
    if len(dates) == 1:
        dates = dates * 2
    vals = [v for _, v in pts] + [0.0]
    lo, hi = min(vals), max(vals)
    if hi - lo < 1:
        hi, lo = hi + 0.5, lo - 0.5
    pad_l, pad_r, pad_t, pad_b = 64, 120, 12, 28
    w, h = width - pad_l - pad_r, height - pad_t - pad_b
    xi = {d: i for i, d in enumerate(dates)}
    x = lambda d: pad_l + (xi[d] / (len(dates) - 1)) * w
    y = lambda v: pad_t + (hi - v) / (hi - lo) * h
    out = [f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="Cumulative net P&L by agent">']
    for frac in (0, 0.5, 1):
        v = lo + (hi - lo) * frac
        out.append(f'<line x1="{pad_l}" x2="{pad_l + w}" y1="{y(v):.1f}" y2="{y(v):.1f}" class="grid"/>'
                   f'<text x="{pad_l - 8}" y="{y(v) + 4:.1f}" class="axis" text-anchor="end">{_money(v)}</text>')
    out.append(f'<line x1="{pad_l}" x2="{pad_l + w}" y1="{y(0):.1f}" y2="{y(0):.1f}" class="zero"/>')
    out.append(f'<text x="{pad_l}" y="{height - 6}" class="axis">{_esc(dates[0])}</text>'
               f'<text x="{pad_l + w}" y="{height - 6}" class="axis" text-anchor="end">{_esc(dates[-1])}</text>')
    for agent, s in series.items():
        if not s:
            continue
        c = colors[agent]
        path = " ".join(f"{'M' if i == 0 else 'L'}{x(d):.1f},{y(v):.1f}" for i, (d, v) in enumerate(s))
        d_last, v_last = s[-1]
        out.append(f'<path d="{path}" fill="none" stroke="{c}" stroke-width="2"/>'
                   f'<circle cx="{x(d_last):.1f}" cy="{y(v_last):.1f}" r="3" fill="{c}"/>'
                   f'<text x="{x(d_last) + 8:.1f}" y="{y(v_last) + 4:.1f}" class="label" fill="{c}">'
                   f'{_esc(dict((a[0], a[1]) for a in AGENTS)[agent])} {_money(v_last)}</text>')
    out.append("</svg>")
    return "".join(out)


def _table(headers, rows, empty):
    if not rows:
        return f'<p class="muted">{_esc(empty)}</p>'
    head = "".join(f"<th>{_esc(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def build_html(ledger, data_dir, config):
    capital = {"weather": config.get("weather_risk", {}).get("account_size", 1000),
               "btc": config.get("btc", {}).get("account_size", 1000),
               "release": config.get("data_release_risk", {}).get("account_size", 1000),
               "ratchet": config.get("btc", {}).get("account_size", 1000)}
    colors = {a[0]: a[4] for a in AGENTS}
    runs = load_runs(data_dir)
    stats = defaultdict(lambda: {"net": 0.0, "fees": 0.0, "closed": 0, "wins": 0, "open": 0, "open_cost": 0.0})
    curve = defaultdict(list)
    for t in sorted(ledger.closed_trades(), key=lambda t: t.exit_date):
        a = agent_of(t)
        s = stats[a]
        s["net"] += t.net_pnl()
        s["fees"] += t.fees()
        s["closed"] += 1
        s["wins"] += t.net_pnl() > 0
        if curve[a] and curve[a][-1][0] == t.exit_date:
            curve[a][-1] = (t.exit_date, s["net"])
        else:
            curve[a].append((t.exit_date, s["net"]))
    for t in ledger.open_trades():
        s = stats[agent_of(t)]
        s["open"] += 1
        s["open_cost"] += t.notional + t.entry_fee

    total_net = sum(s["net"] for k, s in stats.items() if k != "ratchet")
    total_open = sum(s["open_cost"] for k, s in stats.items() if k != "ratchet")
    total_fees = sum(s["fees"] for k, s in stats.items() if k != "ratchet")
    total_cap = sum(capital[k] for k in ("weather", "btc", "release"))
    problems = []

    cards = []
    for key, label, desc, cmd, color in AGENTS:
        s = stats[key]
        run = runs.get(cmd)
        if run is None:
            health, hcls = "Never run", "warn"
        else:
            age = _age_hours(run["time"])
            if not run.get("ok"):
                health, hcls = f"Error {age:.0f}h ago", "bad"
                problems.append(f"{label}: last run failed ({run.get('message', '')})")
            elif age is not None and age > STALE_HOURS:
                health, hcls = f"Last run {age:.0f}h ago", "warn"
                problems.append(f"{label}: no run in {age:.0f} hours")
            else:
                health, hcls = f"OK, {age:.0f}h ago" if age is not None else "OK", "ok"
        win = f"{s['wins'] / s['closed']:.0%}" if s["closed"] else "–"
        ret = s["net"] / capital[key] if capital[key] else 0
        cards.append(f'''<div class="card" style="border-top:4px solid {color}">
  <div class="card-head"><h3>{_esc(label)}</h3><span class="pill {hcls}">{_esc(health)}</span></div>
  <p class="muted small">{_esc(desc)}</p>
  <div class="big {_cls(s["net"])}">{_money(s["net"])}</div>
  <div class="muted small">{ret:+.1%} on {_money(capital[key], False)}</div>
  <dl><dt>Closed</dt><dd>{s["closed"]}</dd><dt>Win rate</dt><dd>{win}</dd>
  <dt>Open</dt><dd>{s["open"]} ({_money(s["open_cost"], False)})</dd><dt>Fees</dt><dd>{_money(s["fees"], False)}</dd></dl>
</div>''')

    # open positions
    btc_state = {}
    sp = os.path.join(data_dir, "btc_state.json")
    if os.path.exists(sp):
        with open(sp) as fh:
            btc_state = json.load(fh)
    stop_by_trade = {v.get("trade_id"): v.get("stop") for v in btc_state.values() if isinstance(v, dict)}
    label_of = {a[0]: a[1] for a in AGENTS}
    open_rows = []
    for t in sorted(ledger.open_trades(), key=lambda t: t.entry_date, reverse=True):
        a = agent_of(t)
        extra = ""
        if t.model_prob is not None:
            extra = f"model {t.model_prob:.0%} vs paid {t.entry_price:.2f}"
        elif t.trade_id in stop_by_trade and stop_by_trade[t.trade_id] is not None:
            extra = f"stop {stop_by_trade[t.trade_id]:,.0f}"
        open_rows.append([f'<span class="dot" style="background:{colors[a]}"></span>{_esc(label_of[a])}',
                          _esc(t.asset), _esc(t.side), (f"{t.entry_price:,.2f}" if t.entry_price >= 1 else f"{t.entry_price:.2f}"), f"{t.quantity:,.6g}",
                          _money(t.notional + t.entry_fee, False), _esc(extra), _esc(t.entry_date)])

    recent = []
    for t in sorted(ledger.closed_trades(), key=lambda t: t.exit_date, reverse=True)[:15]:
        a = agent_of(t)
        recent.append([f'<span class="dot" style="background:{colors[a]}"></span>{_esc(label_of[a])}',
                       _esc(t.asset), _esc(t.side), _esc(t.entry_date), _esc(t.exit_date),
                       f'<span class="{_cls(t.net_pnl())}">{_money(t.net_pnl())}</span>'])

    cal = [[_esc(r["bin"]), r["bets"], f'{r["avg_model"]:.1%}', f'{r["hit_rate"]:.1%}',
            "model too high" if r["hit_rate"] < r["avg_model"] - 0.1 else
            ("model too low" if r["hit_rate"] > r["avg_model"] + 0.1 else "close")] for r in calibration(ledger)]

    watch = []
    wp = config.get("weather", {}).get("watch_path", os.path.join(data_dir, "weather_watch.csv"))
    if os.path.exists(wp):
        with open(wp, newline="") as fh:
            rows = list(csv.DictReader(fh))
        for r in rows[-20:][::-1]:
            model, market = r.get("model_prob", ""), r.get("ask", "")
            try:  # older rows stored raw numbers
                model, market = f"{float(model):.0%}", f"{float(market):.2f}"
            except ValueError:
                pass
            watch.append([_esc(r["date"]), _esc(r["ticker"]), _esc(model), _esc(market)])

    citycal = []
    bp = os.path.join(data_dir, "weather_bias.json")
    fp = os.path.join(data_dir, "weather_forecasts.csv")
    recorded = {}
    if os.path.exists(fp):
        with open(fp, newline="") as fh:
            for r in csv.DictReader(fh):
                recorded[r["city"]] = recorded.get(r["city"], 0) + 1
    learned = {}
    if os.path.exists(bp):
        import json
        with open(bp) as fh:
            learned = {k: v for k, v in json.load(fh).items() if not k.startswith("_")}
    for city in sorted(set(recorded) | set(learned)):
        r = learned.get(city, {})
        ok = r.get("status") == "ok"
        citycal.append([_esc(city), str(recorded.get(city, 0)), str(r.get("days", 0)),
                        f'{r["bias"]:+.1f}°F' if ok else "",
                        "Betting" if ok else _esc(r.get("status", "Not calibrated yet"))])

    alert = ""
    if problems:
        alert = '<div class="alert"><strong>Needs attention</strong><ul>' + "".join(
            f"<li>{_esc(p)}</li>" for p in problems) + "</ul></div>"

    now = datetime.now().strftime("%a %b %-d, %-I:%M %p")
    return f'''<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="300"><title>Paper trading dashboard</title>
<style>
:root{{--bg:#f7f7f5;--card:#fff;--ink:#1c1c1c;--muted:#6b6b6b;--line:#e6e6e1;--pos:#15803d;--neg:#b91c1c}}
@media (prefers-color-scheme:dark){{:root{{--bg:#151515;--card:#1f1f1f;--ink:#ececec;--muted:#9a9a9a;--line:#333;--pos:#4ade80;--neg:#f87171}}}}
*{{box-sizing:border-box}}body{{margin:0;font:15px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;background:var(--bg);color:var(--ink)}}
main{{max-width:1100px;margin:0 auto;padding:28px 20px 60px}}h1{{font-size:22px;margin:0}}h2{{font-size:16px;margin:32px 0 10px}}h3{{font-size:15px;margin:0}}
.muted{{color:var(--muted)}}.small{{font-size:13px;margin:2px 0}}.pos{{color:var(--pos)}}.neg{{color:var(--neg)}}
.top{{display:flex;justify-content:space-between;align-items:baseline;flex-wrap:wrap;gap:8px}}
.kpis{{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin-top:18px}}
.kpi{{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px}}.kpi b{{display:block;font-size:24px;margin-top:2px}}
.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:12px}}
.card{{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px}}.card-head{{display:flex;justify-content:space-between;gap:8px;align-items:center}}
.big{{font-size:26px;font-weight:600;margin-top:8px}}dl{{display:grid;grid-template-columns:auto 1fr;gap:2px 12px;margin:12px 0 0;font-size:13px}}dt{{color:var(--muted)}}dd{{margin:0;text-align:right}}
.pill{{font-size:12px;padding:2px 8px;border-radius:99px;white-space:nowrap}}.ok{{background:#dcfce7;color:#166534}}.warn{{background:#fef3c7;color:#92400e}}.bad{{background:#fee2e2;color:#991b1b}}
.panel{{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px}}
svg{{width:100%;height:auto}}.grid{{stroke:var(--line)}}.zero{{stroke:var(--muted);stroke-dasharray:3 3}}.axis{{font-size:11px;fill:var(--muted)}}.label{{font-size:12px;font-weight:600}}
.scroll{{overflow-x:auto}}table{{width:100%;border-collapse:collapse;font-size:13px}}th{{text-align:left;color:var(--muted);font-weight:500;border-bottom:1px solid var(--line);padding:6px 8px}}td{{border-bottom:1px solid var(--line);padding:6px 8px;white-space:nowrap}}
.dot{{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:6px}}
.alert{{background:#fff7ed;border:1px solid #fdba74;color:#7c2d12;border-radius:10px;padding:10px 14px;margin-top:16px}}.alert ul{{margin:4px 0 0;padding-left:18px}}
.two{{display:grid;grid-template-columns:1fr 1fr;gap:12px}}@media (max-width:800px){{.two{{grid-template-columns:1fr}}}}
</style></head><body><main>
<div class="top"><h1>Paper trading dashboard</h1><span class="muted small">Updated {_esc(now)} · paper money only · refreshes every 5 min</span></div>
{alert}
<div class="kpis">
 <div class="kpi"><span class="muted small">Net P&amp;L, 3 agents</span><b class="{_cls(total_net)}">{_money(total_net)}</b></div>
 <div class="kpi"><span class="muted small">Return on {_money(total_cap, False)}</span><b class="{_cls(total_net)}">{(total_net / total_cap if total_cap else 0):+.2%}</b></div>
 <div class="kpi"><span class="muted small">Money in open bets</span><b>{_money(total_open, False)}</b></div>
 <div class="kpi"><span class="muted small">Fees paid</span><b>{_money(total_fees, False)}</b></div>
</div>
<h2>Agents</h2><div class="cards">{"".join(cards)}</div>
<h2>Cumulative net P&amp;L</h2><div class="panel">{_equity_svg({k: curve[k] for k in colors if curve[k]}, colors)}</div>
<h2>Open positions</h2><div class="panel">{_table(["Agent", "Asset / market", "Side", "Entry", "Qty", "Cost", "Edge or stop", "Opened"], open_rows, "No open positions.")}</div>
<div class="two">
 <div><h2>Calibration (prediction bets)</h2><div class="panel">{_table(["Model said", "Bets", "Avg model", "Actual hit rate", "Verdict"], cal, "Shows once bets settle. Aim for 50+ before judging.")}</div></div>
 <div><h2>Weather watch list</h2><div class="panel">{_table(["Date", "Market", "Model", "Market price"], watch, "Nothing flagged. Big model vs market gaps show up here.")}</div></div>
</div>
<h2>Weather calibration by city</h2><div class="panel">{_table(["City", "Forecasts saved", "Days checked", "Bias", "Status"], citycal, "Starts after the first weather run. A city bets once 7 days are checked.")}</div>
<h2>Recent closed trades</h2><div class="panel">{_table(["Agent", "Asset / market", "Side", "Opened", "Closed", "Net"], recent, "No closed trades yet.")}</div>
<p class="muted small" style="margin-top:24px">Built from data/ledger.csv. The BTC ratchet test is excluded from the totals; it runs only to compare exit rules.</p>
</main></body></html>'''


def write_dashboard(ledger, data_dir, config):
    path = os.path.join(data_dir, "dashboard.html")
    os.makedirs(data_dir, exist_ok=True)
    with open(path, "w") as fh:
        fh.write(build_html(ledger, data_dir, config))
    return path
