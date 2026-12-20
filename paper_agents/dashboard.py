"""Static HTML dashboard built from the local ledger. No server, no external requests.

python -m paper_agents dashboard   -> writes data/dashboard.html and opens it.
The page reloads itself every 5 minutes, so re-running the command (for example from cron
after each agent run) keeps an open tab current.

Look: single hue teal glass UI, see docs/design/glass-ui.md. Gains and losses are told
apart by brightness, arrows and signs, never by hue alone.
"""
import csv
import html
import json
import math
import os
from collections import defaultdict
from datetime import datetime, timezone

from .runlog import load_runs
from .summary import calibration

AGENTS = [
    # key, label, description, run command, series color
    ("weather", "Weather", "Kalshi temperature brackets", "weather", "#b9fbef"),
    ("btc", "BTC Swing", "Daily breakout, long or short", "btc", "#5fe8d6"),
    ("release", "Data Release", "CPI, jobs, Fed brackets", "data-release", "#34cfc0"),
    ("ratchet", "BTC ratchet test", "Exit rule comparison", "btc", "#86f3e2"),
]
DASHED = {"ratchet"}  # comparison only, drawn dashed
CORE = ("weather", "btc", "release")
STALE_HOURS = 26
EXPOSURE_CAP = 0.15  # max open, as a share of the account (see README risk caps)
CITY_DAYS = 7  # days of checks before a city starts betting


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
    return "gain" if x > 0 else "loss" if x < 0 else ""


def _arrow(x):
    if x > 0:
        return '<span class="arrow" aria-hidden="true">▲</span>'
    if x < 0:
        return '<span class="arrow" aria-hidden="true">▼</span>'
    return ""


def _signed(x):
    """Money with arrow and tone class, for gains and losses."""
    return f'<span class="{_cls(x)}">{_arrow(x)}{_money(x)}</span>'


def _esc(x):
    return html.escape(str(x))


def _day(iso):
    """2026-12-19 -> Dec 19. Leaves anything else as is."""
    try:
        return datetime.strptime(str(iso), "%Y-%m-%d").strftime("%b %-d")
    except ValueError:
        return str(iso)


def _age_hours(iso):
    try:
        t = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return None
    return (datetime.now(timezone.utc) - t).total_seconds() / 3600


GLOW_DEF = ('<defs><filter id="glow" x="-10%" y="-20%" width="120%" height="140%"><feGaussianBlur stdDeviation="2.5" '
            'result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter></defs>')


def _equity_svg(series, colors, labels, width=760, height=260):
    """series: {agent: [(date, cumulative_net)]}. Multi-line chart with a dashed zero line."""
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
    pad_l, pad_r, pad_t, pad_b = 64, 160, 14, 28
    w, h = width - pad_l - pad_r, height - pad_t - pad_b
    xi = {d: i for i, d in enumerate(dates)}
    x = lambda d: pad_l + (xi[d] / (len(dates) - 1)) * w
    y = lambda v: pad_t + (hi - v) / (hi - lo) * h
    out = [f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="Cumulative net P&amp;L by agent">']
    step = max(1, (len(dates) - 1) // 6)
    for i in range(0, len(dates), step):
        gx = pad_l + i / (len(dates) - 1) * w
        out.append(f'<line x1="{gx:.1f}" x2="{gx:.1f}" y1="{pad_t}" y2="{pad_t + h}" class="vgrid"/>')
    for frac in (0, 0.5, 1):
        v = lo + (hi - lo) * frac
        out.append(f'<text x="{pad_l - 10}" y="{y(v) + 4:.1f}" class="axis" text-anchor="end">{_money(v)}</text>')
    out.append(f'<line x1="{pad_l}" x2="{pad_l + w}" y1="{y(0):.1f}" y2="{y(0):.1f}" class="zero"/>')
    out.append(f'<text x="{pad_l}" y="{height - 6}" class="axis">{_esc(_day(dates[0]))}</text>'
               f'<text x="{pad_l + w}" y="{height - 6}" class="axis" text-anchor="end">{_esc(_day(dates[-1]))}</text>')
    ends = []
    for agent, s in series.items():
        if not s:
            continue
        c = colors[agent]
        path = " ".join(f"{'M' if i == 0 else 'L'}{x(d):.1f},{y(v):.1f}" for i, (d, v) in enumerate(s))
        style = ' stroke-dasharray="5 5"' if agent in DASHED else ""
        glow = ' filter="url(#glow)"' if agent == "btc" else ""
        out.append(f'<path d="{path}" class="line" stroke="{c}"{style}{glow}/>')
        for d, v in s:
            out.append(f'<circle cx="{x(d):.1f}" cy="{y(v):.1f}" r="2.5" fill="{c}"/>')
        d_last, v_last = s[-1]
        out.append(f'<circle cx="{x(d_last):.1f}" cy="{y(v_last):.1f}" r="3.5" fill="{c}"/>')
        ends.append([y(v_last) + 4, x(d_last), agent, v_last])
    ends.sort()
    for i in range(1, len(ends)):  # keep end labels from overlapping
        ends[i][0] = max(ends[i][0], ends[i - 1][0] + 15)
    for ly, lx, agent, v in ends:
        out.append(f'<text x="{lx + 9:.1f}" y="{ly:.1f}" class="label" fill="{colors[agent]}">'
                   f'{_esc(labels[agent])} {_money(v)}</text>')
    out.append(GLOW_DEF + "</svg>")
    return "".join(out)


def _spark_svg(values, color, width=240, height=42, dashed=False, glow=False):
    """Tiny line chart of a cumulative series; starts at zero."""
    vals = [0.0] + list(values)
    if len(vals) < 2:
        return ""
    lo, hi = min(vals), max(vals)
    if hi - lo < 1e-9:
        hi, lo = hi + 0.5, lo - 0.5
    pad = 4
    x = lambda i: pad + i / (len(vals) - 1) * (width - 2 * pad)
    y = lambda v: pad + (hi - v) / (hi - lo) * (height - 2 * pad)
    path = " ".join(f"{'M' if i == 0 else 'L'}{x(i):.1f},{y(v):.1f}" for i, v in enumerate(vals))
    style = ' stroke-dasharray="5 5"' if dashed else ""
    gl = ' filter="url(#glow)"' if glow else ""
    dot = f'<circle cx="{x(len(vals) - 1):.1f}" cy="{y(vals[-1]):.1f}" r="3" fill="{color}"/>' if glow else ""
    return (f'<svg viewBox="0 0 {width} {height}" aria-hidden="true" preserveAspectRatio="none">'
            f'<path d="{path}" class="line" stroke="{color}"{style}{gl} vector-effect="non-scaling-stroke"/>{dot}'
            f'{GLOW_DEF if glow else ""}</svg>')


def _ring_svg(hit, model):
    c1, c2 = 2 * math.pi * 52, 2 * math.pi * 42
    return (f'<svg viewBox="0 0 120 120" aria-hidden="true">'
            f'<circle cx="60" cy="60" r="52" class="track" stroke-width="6"/>'
            f'<circle cx="60" cy="60" r="52" fill="none" stroke="var(--accent)" stroke-width="6" stroke-linecap="round" '
            f'stroke-dasharray="{c1 * hit:.1f} {c1:.1f}" style="filter:drop-shadow(0 0 4px rgba(95,232,214,.6))"/>'
            f'<circle cx="60" cy="60" r="42" class="track" stroke-width="3"/>'
            f'<circle cx="60" cy="60" r="42" fill="none" stroke="var(--model)" stroke-width="3" stroke-linecap="round" '
            f'stroke-dasharray="{c2 * model:.1f} {c2:.1f}"/></svg>')


def _table(headers, rows, empty, right=()):
    if not rows:
        return f'<p class="muted">{_esc(empty)}</p>'
    cls = lambda i: ' class="r"' if i in right else ""
    head = "".join(f"<th{cls(i)}>{_esc(h)}</th>" for i, h in enumerate(headers))
    body = "".join("<tr>" + "".join(f"<td{cls(i)}>{c}</td>" for i, c in enumerate(r)) + "</tr>" for r in rows)
    return f'<div class="scroll"><table class="filterable"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def _tile(title, body, span, note=""):
    small = f"<small>{_esc(note)}</small>" if note else ""
    return f'<article class="tile c{span}"><h2>{title}{small}</h2>{body}</article>'


CSS = """
:root{--bg-top:#cdeee9;--bg-bottom:#8fcfc7;--blob-1:#5fd6c8;--blob-2:#2f8f86;--blob-3:#b8f3ea;
--shell-from:rgba(46,128,121,.34);--shell-to:rgba(20,74,70,.46);--glass:rgba(255,255,255,.05);--glass-strong:rgba(255,255,255,.1);
--glass-sunken:rgba(6,40,38,.22);--stroke:rgba(210,255,248,.22);--stroke-strong:rgba(210,255,248,.38);
--ink:#effffc;--ink-2:rgba(239,255,252,.78);--ink-3:rgba(239,255,252,.6);
--accent:#5fe8d6;--teal-400:#34cfc0;--glow:0 0 12px rgba(95,232,214,.55);--gain:#86f3e2;--loss:#a9c6c2;--model:rgba(185,251,239,.45);--ring:#d9fff8;
--r-shell:22px;--r-tile:14px;--gap:14px;--pad:18px;
--font:"Inter","SF Pro Display",-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
*{box-sizing:border-box}html{min-height:100%;background:#2f6f69 var(--sky) center/cover fixed no-repeat}
body{margin:0;font:400 14px/1.45 var(--font);color:var(--ink);text-shadow:0 1px 2px rgba(6,40,38,.35);
font-variant-numeric:tabular-nums;padding:36px 20px 56px;overflow-x:hidden}
.blobs{position:fixed;inset:0;pointer-events:none;z-index:0}.blobs i{position:absolute;border-radius:50%;filter:blur(70px);opacity:.75}
.blobs i:nth-child(1){width:520px;height:420px;left:8%;top:12%;background:var(--blob-1)}
.blobs i:nth-child(2){width:600px;height:520px;right:4%;top:40%;background:var(--blob-2)}
.blobs i:nth-child(3){width:380px;height:320px;left:40%;top:-6%;background:var(--blob-3)}
.shell{position:relative;z-index:1;max-width:1240px;margin:0 auto;padding:22px 24px 24px;border-radius:var(--r-shell);
background:linear-gradient(160deg,var(--shell-from),var(--shell-to));backdrop-filter:blur(14px) saturate(130%);-webkit-backdrop-filter:blur(14px) saturate(130%);
border:1px solid var(--stroke);border-top-color:var(--stroke-strong);box-shadow:0 30px 60px -20px rgba(8,52,49,.55),0 8px 20px rgba(8,52,49,.18);overflow:hidden}
.shell::after{content:"";position:absolute;inset:0;pointer-events:none;border-radius:inherit;
background:linear-gradient(115deg,rgba(255,255,255,0) 52%,rgba(255,255,255,.09) 52.2%,rgba(255,255,255,.02) 78%)}
.top{display:flex;align-items:center;gap:16px;padding-bottom:16px;margin-bottom:18px;border-bottom:1px solid var(--stroke)}
h1{margin:0;font-size:19px;font-weight:500;white-space:nowrap}
.search{flex:1;max-width:340px;margin:0 auto;display:flex;align-items:center;gap:10px;height:32px;padding:0 12px;border-radius:999px;background:var(--glass-sunken);border:1px solid var(--stroke)}
.search input{all:unset;flex:1;font-size:13px;color:var(--ink)}.search input::placeholder{color:var(--ink-3)}
.live{width:8px;height:8px;border-radius:50%;background:var(--accent);box-shadow:var(--glow)}
.badge{font-size:11px;text-transform:uppercase;letter-spacing:.06em;padding:3px 10px;border-radius:999px;border:1px solid var(--stroke-strong);color:var(--ink-2);white-space:nowrap}
.meta{font-size:11px;color:var(--ink-3);white-space:nowrap}
.iconbtn{all:unset;cursor:pointer;width:32px;height:32px;display:grid;place-items:center;border-radius:10px;color:var(--ink-2)}
.iconbtn:hover,.iconbtn:focus-visible{background:var(--glass-strong);color:var(--ink)}
.iconbtn svg{width:18px;height:18px;fill:none;stroke:currentColor;stroke-width:1.5;stroke-linecap:round;stroke-linejoin:round}
.grid{display:grid;grid-template-columns:repeat(12,minmax(0,1fr));gap:var(--gap)}
.c3{grid-column:span 3}.c4{grid-column:span 4}.c6{grid-column:span 6}.c8{grid-column:span 8}.c12{grid-column:span 12}
@media (max-width:980px){.c3{grid-column:span 6}.c4,.c6,.c8{grid-column:span 12}}
@media (max-width:620px){.c3{grid-column:span 12}.top{flex-wrap:wrap}.search{order:5;max-width:none;flex-basis:100%}.hero{grid-template-columns:1fr!important}}
.tile{position:relative;padding:var(--pad);border-radius:var(--r-tile);background:var(--glass);border:1px solid var(--stroke);
backdrop-filter:blur(18px);-webkit-backdrop-filter:blur(18px);transition:background .15s ease;min-width:0}
.tile:hover{background:var(--glass-strong)}
.tile h2{margin:0 0 12px;font-size:12px;font-weight:500;text-transform:uppercase;letter-spacing:.06em;color:var(--ink-2);display:flex;justify-content:space-between;align-items:center;gap:8px}
.tile h2 small{font-size:11px;text-transform:none;letter-spacing:0;color:var(--ink-3);font-weight:400}
.muted{color:var(--ink-3);margin:0}.cap{font-size:11px;color:var(--ink-3)}.label{font-size:12px;color:var(--ink-2);margin-bottom:2px}
.num{font-weight:300;line-height:1.05;letter-spacing:-.01em}.hero-num{font-size:44px}.big{font-size:28px}
.gain{color:var(--gain)}.loss{color:var(--loss)}.arrow{font-size:.55em;vertical-align:.35em;margin-right:4px}
.alert{display:flex;gap:12px;align-items:flex-start;padding:10px 14px;margin-bottom:var(--gap);border-radius:var(--r-tile);border:1px dashed var(--stroke-strong);background:var(--glass-sunken);font-size:13px}
.alert b{font-weight:500}.alert ul{margin:2px 0 0;padding-left:18px}.alert .dot{margin-top:4px}
.hero{display:grid;grid-template-columns:1.3fr 1fr;gap:20px;align-items:end}
.sub{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin-top:20px}.sub .num{font-size:22px}
.bar{height:4px;border-radius:4px;background:var(--glass-sunken);overflow:hidden;margin:10px 0 6px}
.bar i{display:block;height:100%;border-radius:inherit;background:linear-gradient(90deg,var(--teal-400),var(--accent));box-shadow:var(--glow)}
.spark-hero svg{width:100%;height:110px;display:block}
.health{list-style:none;margin:0;padding:0;display:grid;gap:10px}
.health li{display:grid;grid-template-columns:14px 1fr auto;gap:10px;align-items:center;font-size:13px}
.dot{width:10px;height:10px;border-radius:50%;display:inline-block;flex:none}
.dot.ok{background:var(--accent);box-shadow:var(--glow)}.dot.warn{border:1.5px solid var(--ring)}
.dot.bad{border:1.5px solid var(--ring);background:repeating-linear-gradient(45deg,var(--ring) 0 1.5px,transparent 1.5px 3.5px)}
.state{font-size:11px;color:var(--ink-3);white-space:nowrap}
.agent .row{display:flex;justify-content:space-between;align-items:center;gap:8px}.agent .name{font-size:15px;font-weight:500}
.agent .desc{margin:2px 0 12px}.agent.test{border-style:dashed}
.agent dl{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:6px;margin:14px 0 0}
.agent dt{font-size:11px;color:var(--ink-3)}.agent dd{margin:0;font-size:15px;font-weight:300}
.agent .spark{height:42px;margin-top:10px}.agent .spark svg{width:100%;height:42px;display:block}
svg text{font-family:var(--font)}.axis{font-size:11px;fill:var(--ink-3)}.label{font-size:12px;font-weight:500}
.chart svg{width:100%;height:auto;display:block}.line{fill:none;stroke-width:1.75;stroke-linejoin:round;stroke-linecap:round}
.vgrid{stroke:rgba(210,255,248,.08)}.zero{stroke:rgba(239,255,252,.35);stroke-dasharray:3 4}.track{fill:none;stroke:var(--glass-sunken)}
.calib{display:grid;grid-template-columns:120px 1fr;gap:16px;align-items:center}
.ring{position:relative;width:120px;height:120px}.ring svg{width:100%;height:100%;transform:rotate(-90deg)}
.ring .center{position:absolute;inset:0;display:grid;place-content:center;text-align:center}.ring .center .num{font-size:26px}
.bins{display:grid;gap:9px}.bin{display:grid;grid-template-columns:62px 1fr 54px;gap:8px;align-items:center;font-size:11px;color:var(--ink-2)}
.bin .n{text-align:right;white-space:nowrap}.pair{display:grid;gap:3px}.pair i{display:block;height:3px;border-radius:3px;max-width:100%}
.pair .m{background:var(--model)}.pair .a{background:var(--accent);box-shadow:var(--glow)}
.legend{display:flex;gap:14px;margin-top:12px;font-size:11px;color:var(--ink-3)}.legend i{display:inline-block;width:14px;height:3px;border-radius:3px;margin-right:6px;vertical-align:middle}
.scroll{overflow-x:auto}table{width:100%;border-collapse:collapse;font-size:13px}
th{text-align:left;font-size:11px;font-weight:500;text-transform:uppercase;letter-spacing:.06em;color:var(--ink-3);padding:0 8px 8px;white-space:nowrap}
td{padding:8px 8px;border-top:1px solid var(--stroke);white-space:nowrap}tbody tr:hover td{background:var(--glass-sunken)}
.r{text-align:right}.sw{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:8px;vertical-align:1px}
.steps{display:inline-flex;gap:5px;vertical-align:middle}.steps i{width:9px;height:9px;border-radius:50%;border:1px solid var(--stroke-strong)}
.steps i.on{background:var(--accent);border-color:var(--accent);box-shadow:0 0 6px rgba(95,232,214,.5)}
.cities{display:grid;gap:11px}.city{display:grid;grid-template-columns:42px auto 1fr;gap:12px;align-items:center;font-size:13px}.city .state{text-align:right}
.foot{margin-top:18px;font-size:11px;color:var(--ink-3)}
@media (prefers-reduced-motion:reduce){.tile{transition:none}}
"""

SCRIPT = """
document.getElementById('q').addEventListener('input', function (e) {
  var q = e.target.value.trim().toLowerCase();
  document.querySelectorAll('table.filterable tbody tr').forEach(function (tr) {
    tr.style.display = !q || tr.textContent.toLowerCase().indexOf(q) >= 0 ? '' : 'none';
  });
});
"""


def build_html(ledger, data_dir, config):
    capital = {"weather": config.get("weather_risk", {}).get("account_size", 1000),
               "btc": config.get("btc", {}).get("account_size", 1000),
               "release": config.get("data_release_risk", {}).get("account_size", 1000),
               "ratchet": config.get("btc", {}).get("account_size", 1000)}
    colors = {a[0]: a[4] for a in AGENTS}
    label_of = {a[0]: a[1] for a in AGENTS}
    runs = load_runs(data_dir)
    stats = defaultdict(lambda: {"net": 0.0, "fees": 0.0, "closed": 0, "wins": 0, "open": 0, "open_cost": 0.0})
    curve = defaultdict(list)
    total_by_day = {}
    running_total = 0.0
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
        if a in CORE:
            running_total += t.net_pnl()
            total_by_day[t.exit_date] = running_total
    for t in ledger.open_trades():
        s = stats[agent_of(t)]
        s["open"] += 1
        s["open_cost"] += t.notional + t.entry_fee

    total_net = sum(stats[k]["net"] for k in CORE)
    total_open = sum(stats[k]["open_cost"] for k in CORE)
    total_fees = sum(stats[k]["fees"] for k in CORE)
    total_closed = sum(stats[k]["closed"] for k in CORE)
    total_wins = sum(stats[k]["wins"] for k in CORE)
    total_cap = sum(capital[k] for k in CORE)
    exposure_cap = total_cap * EXPOSURE_CAP
    problems = []

    # health per agent
    health = {}
    for key, label, desc, cmd, color in AGENTS:
        run = runs.get(cmd)
        if run is None:
            health[key] = ("Never run", "warn")
            continue
        age = _age_hours(run["time"])
        if not run.get("ok"):
            health[key] = (f"Error · {age:.0f}h ago", "bad")
            if key != "ratchet":
                problems.append(f"{label}: last run failed ({run.get('message', '')})")
        elif age is not None and age > STALE_HOURS:
            health[key] = (f"Stale · {age:.0f}h ago", "warn")
            if key != "ratchet":
                problems.append(f"{label}: no run in {age:.0f} hours")
        else:
            health[key] = (f"OK · {age:.0f}h ago" if age is not None else "OK", "ok")
    dot = lambda cls: f'<span class="dot {cls}" aria-hidden="true"></span>'
    health_rows = "".join(f'<li>{dot(health[k][1])}<span>{_esc(lbl)}</span><span class="state">{_esc(health[k][0])}</span></li>'
                          for k, lbl, *_ in AGENTS)

    # hero
    use = total_open / exposure_cap if exposure_cap else 0
    win_all = f"{total_wins / total_closed:.0%} win rate" if total_closed else "no closed trades yet"
    hero = f'''<div class="hero"><div>
  <div class="num hero-num {_cls(total_net)}">{_arrow(total_net)}{_money(total_net)}</div>
  <div class="cap">{(total_net / total_cap if total_cap else 0):+.2%} on {_money(total_cap, False)} paper capital</div>
  <div class="sub">
   <div><div class="label">Open exposure</div><div class="num">{_money(total_open, False)}</div>
    <div class="bar" role="meter" aria-label="Open exposure vs {EXPOSURE_CAP:.0%} cap" aria-valuemin="0" aria-valuemax="100" aria-valuenow="{use * 100:.0f}"><i style="width:{min(100, use * 100):.1f}%"></i></div>
    <div class="cap">{use:.0%} of the {_money(exposure_cap, False)} cap</div></div>
   <div><div class="label">Fees paid</div><div class="num">{_money(total_fees, False)}</div><div class="cap">Kalshi taker + spot</div></div>
   <div><div class="label">Closed trades</div><div class="num">{total_closed}</div><div class="cap">{win_all}</div></div>
  </div></div>
  <div class="spark-hero">{_spark_svg(list(total_by_day.values()), "var(--accent)", 360, 120, glow=True)}</div></div>'''

    # agent tiles
    cards = []
    for key, label, desc, cmd, color in AGENTS:
        s = stats[key]
        win = f"{s['wins'] / s['closed']:.0%}" if s["closed"] else "–"
        ret = s["net"] / capital[key] if capital[key] else 0
        htext, hcls = health[key]
        spark = _spark_svg([v for _, v in curve[key]], color, dashed=key in DASHED)
        cards.append(f'''<article class="tile c3 agent{" test" if key in DASHED else ""}">
  <div class="row"><span class="name">{_esc(label)}</span><span class="state">{dot(hcls)} {_esc(htext.split(" · ")[0])}</span></div>
  <div class="cap desc">{_esc(desc)}</div>
  <div class="num big {_cls(s["net"])}">{_arrow(s["net"])}{_money(s["net"])}</div>
  <div class="cap">{ret:+.1%} on {_money(capital[key], False)}</div>
  <div class="spark">{spark}</div>
  <dl><div><dt>Closed</dt><dd>{s["closed"]}</dd></div><div><dt>Win rate</dt><dd>{win}</dd></div>
  <div><dt>Open</dt><dd>{s["open"]}</dd></div><div><dt>Fees</dt><dd>{_money(s["fees"], False)}</dd></div></dl>
</article>''')

    # open positions
    btc_state = {}
    sp = os.path.join(data_dir, "btc_state.json")
    if os.path.exists(sp):
        with open(sp) as fh:
            btc_state = json.load(fh)
    stop_by_trade = {v.get("trade_id"): v.get("stop") for v in btc_state.values() if isinstance(v, dict)}
    swatch = lambda a: f'<span class="sw" style="background:{colors[a]}"></span>{_esc(label_of[a])}'
    open_rows = []
    for t in sorted(ledger.open_trades(), key=lambda t: t.entry_date, reverse=True):
        a = agent_of(t)
        extra = ""
        if t.model_prob is not None:
            extra = f"model {t.model_prob:.0%} vs {t.entry_price:.2f}"
        elif t.trade_id in stop_by_trade and stop_by_trade[t.trade_id] is not None:
            extra = f"stop {stop_by_trade[t.trade_id]:,.0f}"
        open_rows.append([swatch(a), _esc(t.asset), _esc(t.side),
                          (f"{t.entry_price:,.2f}" if t.entry_price >= 1 else f"{t.entry_price:.2f}"), f"{t.quantity:,.6g}",
                          _money(t.notional + t.entry_fee, False), _esc(extra), _esc(_day(t.entry_date))])

    recent = []
    for t in sorted(ledger.closed_trades(), key=lambda t: t.exit_date, reverse=True)[:15]:
        a = agent_of(t)
        recent.append([swatch(a), _esc(t.asset), _esc(_day(t.entry_date)), _esc(_day(t.exit_date)), _signed(t.net_pnl())])

    # calibration
    cal = calibration(ledger)
    if cal:
        bets = sum(r["bets"] for r in cal)
        avg_model = sum(r["bets"] * r["avg_model"] for r in cal) / bets
        hit = sum(r["bets"] * r["hit_rate"] for r in cal) / bets
        top = max(0.1, max(max(r["avg_model"], r["hit_rate"]) for r in cal))
        bins = "".join(
            f'<div class="bin" title="Model {r["avg_model"]:.1%}, actual {r["hit_rate"]:.1%}: '
            f'{"model too high" if r["hit_rate"] < r["avg_model"] - 0.1 else "model too low" if r["hit_rate"] > r["avg_model"] + 0.1 else "close"}">'
            f'<span>{_esc(r["bin"])}</span><span class="pair"><i class="m" style="width:{r["avg_model"] / top * 100:.0f}%"></i>'
            f'<i class="a" style="width:{r["hit_rate"] / top * 100:.0f}%"></i></span><span class="n">{r["bets"]} bets</span></div>'
            for r in cal)
        verdict = ("model too high" if hit < avg_model - 0.1 else "model too low" if hit > avg_model + 0.1 else "close so far")
        cal_body = f'''<div class="calib"><div class="ring" role="img" aria-label="Actual hit rate {hit:.0%} vs average model {avg_model:.0%} over {bets} bets">
  {_ring_svg(hit, avg_model)}<div class="center"><div class="num">{hit:.0%}</div><div class="cap">hit vs {avg_model:.0%}</div></div></div>
  <div class="bins">{bins}<div class="cap">{bets} settled, {verdict}. Judge after 50+.</div></div></div>
  <div class="legend"><span><i style="background:var(--model)"></i>Model said</span><span><i style="background:var(--accent)"></i>Actual hit rate</span></div>'''
    else:
        cal_body = '<p class="muted">Shows once bets settle. Aim for 50+ before judging.</p>'

    # weather watch list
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
            watch.append([_esc(_day(r["date"])), _esc(r["ticker"]), _esc(model), _esc(market)])

    # weather calibration by city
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
        with open(bp) as fh:
            learned = {k: v for k, v in json.load(fh).items() if not k.startswith("_")}
    for city in sorted(set(recorded) | set(learned)):
        r = learned.get(city, {})
        ok = r.get("status") == "ok"
        days = int(r.get("days", 0) or 0)
        steps = "".join(f'<i class="{"on" if i < days else ""}"></i>' for i in range(CITY_DAYS))
        state = f'Betting · {r["bias"]:+.1f}°F' if ok else r.get("status", "Not calibrated yet")
        citycal.append(f'<div class="city" title="{recorded.get(city, 0)} forecasts saved"><span>{_esc(city)}</span>'
                       f'<span class="steps" role="img" aria-label="{days} of {CITY_DAYS} days checked">{steps}</span>'
                       f'<span class="state">{_esc(state)}</span></div>')

    alert = ""
    if problems:
        alert = ('<div class="alert" role="status"><span class="dot warn" aria-hidden="true"></span><div><b>Needs attention</b><ul>'
                 + "".join(f"<li>{_esc(p)}</li>" for p in problems) + "</ul></div></div>")

    now = datetime.now().strftime("%a %b %-d, %-I:%M %p")
    equity = _equity_svg({k: curve[k] for k in colors if curve[k]}, colors, label_of)
    tiles = "".join([
        _tile("Net P&amp;L, 3 agents", hero, 8),
        _tile("Agent health", f'<ul class="health">{health_rows}</ul>', 4, f"stale after {STALE_HOURS}h"),
        "".join(cards),
        f'<article class="tile c8 chart"><h2>Cumulative net P&amp;L<small>by agent, daily close</small></h2>{equity}</article>',
        _tile("Calibration", cal_body, 4, "prediction bets"),
        _tile("Open positions", _table(["Agent", "Asset / market", "Side", "Entry", "Qty", "Cost", "Edge or stop", "Opened"],
                                       open_rows, "No open positions.", right=(3, 4, 5)), 8, f"{len(open_rows)} open"),
        _tile("Weather cities", f'<div class="cities">{"".join(citycal)}</div>' if citycal else
              '<p class="muted">Starts after the first weather run. A city bets once 7 days are checked.</p>',
              4, f"bets after {CITY_DAYS} checked days"),
        _tile("Weather watch list", _table(["Date", "Market", "Model", "Market price"], watch,
                                           "Nothing flagged. Big model vs market gaps show up here.", right=(2, 3)),
              6, "model vs market gaps"),
        _tile("Recent closed trades", _table(["Agent", "Asset / market", "Opened", "Closed", "Net"], recent,
                                             "No closed trades yet.", right=(4,)), 6),
    ])
    return f'''<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="300"><title>Paper trading dashboard</title>
<style>:root{{--sky:url("{_sky_url()}")}}{CSS}</style></head><body>
<main class="shell">
<header class="top"><h1>Paper trading dashboard</h1>
 <label class="search"><span class="live" aria-hidden="true"></span><input id="q" type="search" placeholder="Filter tables by market, agent or date" aria-label="Filter tables"></label>
 <span class="badge">Paper only</span><span class="meta">Updated {_esc(now)} · refreshes every 5 min</span>
 <button class="iconbtn" onclick="location.reload()" title="Reload" aria-label="Reload"><svg viewBox="0 0 24 24"><path d="M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7"/></svg></button>
</header>
{alert}
<section class="grid">{tiles}</section>
<p class="foot">Built from data/ledger.csv. The BTC ratchet test is excluded from the totals; it runs only to compare exit rules.</p>
</main><script>{SCRIPT}</script></body></html>'''


def _sky_url():
    """Background image, embedded so the page works when opened straight from disk."""
    import base64
    path = os.path.join(os.path.dirname(__file__), "assets", "sky.jpg")
    if not os.path.exists(path):
        return ""
    with open(path, "rb") as fh:
        return "data:image/jpeg;base64," + base64.b64encode(fh.read()).decode()


def write_dashboard(ledger, data_dir, config):
    path = os.path.join(data_dir, "dashboard.html")
    os.makedirs(data_dir, exist_ok=True)
    with open(path, "w") as fh:
        fh.write(build_html(ledger, data_dir, config))
    return path
