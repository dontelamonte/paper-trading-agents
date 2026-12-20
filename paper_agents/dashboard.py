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
    ticks = _ticks(lo, hi)
    lo, hi = min(lo, ticks[0]), max(hi, ticks[-1])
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
    for v in _ticks(lo, hi):
        out.append(f'<line x1="{pad_l}" x2="{pad_l + w}" y1="{y(v):.1f}" y2="{y(v):.1f}" class="vgrid"/>')
        out.append(f'<text x="{pad_l - 10}" y="{y(v) + 4:.1f}" class="axis" text-anchor="end">{_money_round(v)}</text>')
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
        out.append(f'<path d="{path}" class="line" stroke="{c}"{style}/>')
        for d, v in s:
            out.append(f'<circle cx="{x(d):.1f}" cy="{y(v):.1f}" r="2.5" fill="{c}"/>')
        d_last, v_last = s[-1]
        out.append(f'<circle cx="{x(d_last):.1f}" cy="{y(v_last):.1f}" r="3.5" fill="{c}"/>')
        ends.append([y(v_last) + 4, pad_l + w, agent, v_last])
    ends.sort()
    for i in range(1, len(ends)):  # keep end labels from overlapping
        ends[i][0] = max(ends[i][0], ends[i - 1][0] + 15)
    for ly, lx, agent, v in ends:
        out.append(f'<text x="{lx + 9:.1f}" y="{ly:.1f}" class="label" fill="{colors[agent]}">'
                   f'{_esc(labels[agent])} {_money(v)}</text>')
    out.append("</svg>")
    return "".join(out)


def _ticks(lo, hi, target=4):
    """Round axis values (steps of 1, 2 or 5 times a power of ten) that cover lo..hi."""
    span = hi - lo
    raw = span / target
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    start = math.floor(lo / step) * step
    out, v = [], start
    while v <= hi + step * 0.999:
        out.append(round(v, 6))
        v += step
    return out


def _money_round(x):
    s = f"${abs(x):,.0f}"
    return ("+" if x > 0 else "-" if x < 0 else "") + s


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
            f'stroke-dasharray="{c1 * hit:.1f} {c1:.1f}"/>'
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
--shell-from:rgba(46,128,121,.14);--shell-to:rgba(20,74,70,.22);--glass:rgba(255,255,255,.03);--glass-strong:rgba(255,255,255,.08);
--glass-sunken:rgba(6,40,38,.18);--stroke:rgba(210,255,248,.22);--stroke-strong:rgba(210,255,248,.38);
--ink:#effffc;--ink-2:rgba(239,255,252,.78);--ink-3:rgba(239,255,252,.72);
--accent:#5fe8d6;--teal-400:#34cfc0;--glow:none;--gain:#86f3e2;--loss:#ffb4a2;--model:rgba(239,255,252,.38);--ring:#d9fff8;
--r-shell:22px;--r-tile:14px;--gap:14px;--pad:18px;
--font:"Spartan","Futura","Century Gothic",-apple-system,BlinkMacSystemFont,sans-serif;--serif:"Tinos","Times New Roman",Times,serif}
*{box-sizing:border-box}html{min-height:100%;background:#2f6f69 var(--sky) center/cover fixed no-repeat}
body{margin:0;font:400 14px/1.45 var(--font);letter-spacing:-.01em;color:var(--ink);text-shadow:0 1px 3px rgba(6,40,38,.6);
font-variant-numeric:tabular-nums;padding:36px 20px 56px;overflow-x:hidden}
.shell{position:relative;z-index:1;max-width:1240px;margin:0 auto;padding:22px 24px 24px;border-radius:var(--r-shell);
background:linear-gradient(160deg,var(--shell-from),var(--shell-to));backdrop-filter:blur(6px) saturate(120%);-webkit-backdrop-filter:blur(6px) saturate(120%);
border:1px solid var(--stroke);border-top-color:var(--stroke-strong);box-shadow:0 30px 60px -20px rgba(8,52,49,.55),0 8px 20px rgba(8,52,49,.18);overflow:hidden}
.top{display:flex;flex-wrap:wrap;align-items:center;gap:14px 16px;padding-bottom:16px;margin-bottom:18px;border-bottom:1px solid var(--stroke)}
h1{margin:0;flex-basis:100%;font:400 24px/1.1 var(--font);text-transform:uppercase;letter-spacing:.16em}
.search{flex:1;max-width:340px;margin:0 auto 0 0;display:flex;align-items:center;gap:10px;height:32px;padding:0 12px;border-radius:999px;background:var(--glass-sunken);border:1px solid var(--stroke)}
.search input{all:unset;flex:1;font-size:13px;color:var(--ink)}.search input::placeholder{color:var(--ink-3)}
.live{width:8px;height:8px;border-radius:50%;background:var(--accent);box-shadow:var(--glow)}
.badge{font:400 10.5px/1 var(--font);text-transform:uppercase;letter-spacing:.18em;padding:5px 10px;border-radius:999px;border:1px solid var(--stroke-strong);color:var(--ink-2);white-space:nowrap}
.meta{font-size:11px;color:var(--ink-3);white-space:nowrap}
.iconbtn{all:unset;cursor:pointer;width:32px;height:32px;display:grid;place-items:center;border-radius:10px;color:var(--ink-2)}
.iconbtn:hover,.iconbtn:focus-visible{background:var(--glass-strong);color:var(--ink)}
.iconbtn svg{width:18px;height:18px;fill:none;stroke:currentColor;stroke-width:1.5;stroke-linecap:round;stroke-linejoin:round}
.grid{display:grid;grid-template-columns:repeat(12,minmax(0,1fr));gap:var(--gap);align-items:start}
.c3{grid-column:span 3}.c4{grid-column:span 4}.c6{grid-column:span 6}.c8{grid-column:span 8}.c12{grid-column:span 12}
@media (max-width:980px){.c3{grid-column:span 6}.c4,.c6,.c8{grid-column:span 12}}
@media (max-width:620px){.c3{grid-column:span 12}.top{flex-wrap:wrap}.search{order:5;max-width:none;flex-basis:100%}.hero{grid-template-columns:1fr!important}}
.tile{position:relative;padding:var(--pad);border-radius:var(--r-tile);background:var(--glass);border:1px solid var(--stroke);
backdrop-filter:blur(4px);-webkit-backdrop-filter:blur(4px);transition:background .15s ease;min-width:0}
.tile:hover{background:var(--glass-strong)}
.tile h2{margin:0 0 12px;font:400 15px/1.2 var(--font);letter-spacing:0;color:var(--ink-2);display:flex;justify-content:space-between;align-items:center;gap:8px}
.tile h2 small{font:italic 400 13px/1.2 var(--serif);letter-spacing:.01em;color:var(--ink-3)}
.muted{color:var(--ink-3);margin:0}.cap{font-size:11px;color:var(--ink-3)}.label{font-size:12px;color:var(--ink-2);margin-bottom:2px}
.num{font-weight:400;line-height:1.1}.hero-num{font-size:44px;color:var(--accent)}.hero-num.gain{color:var(--accent)}.hero-num.loss{color:var(--loss)}.big{font-size:28px}
.gain{color:var(--gain)}.loss{color:var(--loss)}.arrow{font-size:.55em;vertical-align:.35em;margin-right:4px}
.alert{display:flex;gap:12px;align-items:flex-start;padding:10px 14px;margin-bottom:var(--gap);border-radius:var(--r-tile);border:1px dashed var(--stroke-strong);background:var(--glass-sunken);font-size:13px}
.alert b{font-weight:500}.alert ul{margin:2px 0 0;padding-left:18px}.alert .dot{margin-top:4px}
.hero{display:grid;grid-template-columns:1.3fr repeat(3,minmax(0,.8fr)) 1.5fr;gap:24px;align-items:start}
@media (max-width:980px){.hero{grid-template-columns:repeat(2,minmax(0,1fr))}}
.hero .num:not(.hero-num){font-size:24px}
.bar{height:4px;border-radius:4px;background:var(--glass-sunken);overflow:hidden;margin:10px 0 6px}
.bar i{display:block;height:100%;border-radius:inherit;background:var(--accent)}
.spark-hero svg{width:100%;height:96px;display:block}
.health{list-style:none;margin:0;padding:0;display:grid;gap:10px}
.health li{display:grid;grid-template-columns:14px 1fr auto;gap:10px;align-items:center;font-size:13px}
.dot{width:10px;height:10px;border-radius:50%;display:inline-block;flex:none}
.dot.ok{background:var(--accent);box-shadow:var(--glow)}.dot.warn{border:1.5px solid var(--ring)}
.dot.bad{border:1.5px solid var(--ring);background:repeating-linear-gradient(45deg,var(--ring) 0 1.5px,transparent 1.5px 3.5px)}
.state{font-size:11px;color:var(--ink-3);white-space:nowrap}
.agent .row{display:flex;justify-content:space-between;align-items:center;gap:8px}.agent .name{font:400 17px/1.2 var(--font);letter-spacing:0}
.agent{align-self:stretch}.agent .desc{margin:2px 0 12px;font:italic 400 13.5px/1.3 var(--serif);letter-spacing:.01em}.agent.test{border-style:dashed}
.agent dl{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:6px;margin:14px 0 0}
.agent dt{font-size:12px;color:var(--ink-3)}.agent dd{margin:0;font-size:15px}
.agent .spark{height:42px;margin-top:10px}.agent .spark svg{width:100%;height:42px;display:block}
.agent .aside{margin-top:14px;padding-top:10px;border-top:1px solid var(--stroke);display:flex;justify-content:space-between;font-size:12px;color:var(--ink-3)}
svg text{font-family:var(--font)}.axis{font-size:11px;fill:var(--ink-3)}.label{font-size:12px;font-weight:500}
.chart svg{width:100%;height:auto;display:block}.line{fill:none;stroke-width:1.75;stroke-linejoin:round;stroke-linecap:round}
.vgrid{stroke:rgba(210,255,248,.08)}.zero{stroke:rgba(239,255,252,.35);stroke-dasharray:3 4}.track{fill:none;stroke:var(--glass-sunken)}
.calib{display:grid;grid-template-columns:120px 1fr;gap:16px;align-items:center}
.ring{position:relative;width:120px;height:120px}.ring svg{width:100%;height:100%;transform:rotate(-90deg)}
.ring .center{position:absolute;inset:0;display:grid;place-content:center;text-align:center}.ring .center .num{font-size:26px}
.bins{display:grid;gap:9px}.bin{display:grid;grid-template-columns:62px 1fr 54px;gap:8px;align-items:center;font-size:11px;color:var(--ink-2)}
.bin .n{text-align:right;white-space:nowrap}.pair{display:grid;gap:3px}.pair i{display:block;height:3px;border-radius:3px;max-width:100%}
.pair .m{background:var(--model)}.pair .a{background:var(--accent)}
.legend{display:flex;gap:16px;margin-top:12px;font-size:12px;color:var(--ink-3)}.legend i{display:inline-block;width:14px;height:3px;border-radius:3px;margin-right:6px;vertical-align:middle}
.scroll{overflow-x:auto}table{width:100%;border-collapse:collapse;font-size:13px}
th{text-align:left;font-size:12px;font-weight:500;color:var(--ink-3);padding:0 8px 8px;white-space:nowrap}
td{padding:8px 8px;border-top:1px solid var(--stroke);white-space:nowrap}tbody tr:hover td{background:var(--glass-sunken)}
.r{text-align:right}.sw{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:8px;vertical-align:1px}
.steps{display:inline-flex;gap:5px;vertical-align:middle}.steps i{width:9px;height:9px;border-radius:50%;border:1px solid var(--stroke-strong)}
.steps i.on{background:var(--accent);border-color:var(--accent)}
.cities{display:grid;gap:11px}.city{display:grid;grid-template-columns:42px auto 1fr;gap:12px;align-items:center;font-size:13px}.city .state{text-align:right}
.foot{margin-top:18px;font-size:11px;color:var(--ink-3)}
.ripple{position:fixed;inset:0;width:100vw;height:100vh;z-index:0;pointer-events:none;display:block}
@media (prefers-reduced-motion:reduce){.tile{transition:none}}
"""

SCRIPT = r"""
document.getElementById('q').addEventListener('input', function (e) {
  var q = e.target.value.trim().toLowerCase();
  document.querySelectorAll('table.filterable tbody tr').forEach(function (tr) {
    tr.style.display = !q || tr.textContent.toLowerCase().indexOf(q) >= 0 ? '' : 'none';
  });
});

// Water ripple on the sky background. A small height field is simulated on the CPU
// and a WebGL shader uses it to bend the sky image, so the page text never moves.
// Falls back to the plain CSS background when WebGL or motion is unavailable.
(function () {
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  var m = getComputedStyle(document.documentElement).getPropertyValue('--sky').match(/url\(["']?(.*?)["']?\)\s*$/);
  if (!m || !m[1]) return;
  var canvas = document.createElement('canvas');
  canvas.className = 'ripple';
  canvas.setAttribute('aria-hidden', 'true');
  var gl = canvas.getContext('webgl', { alpha: false, antialias: false });
  if (!gl) return;
  var CELL = 6, DAMP = 0.975, W = 0, H = 0, a, b, tex, field;
  var vs = 'attribute vec2 p;varying vec2 v;void main(){v=p*.5+.5;gl_Position=vec4(p,0.,1.);}';
  var fs = 'precision mediump float;varying vec2 v;uniform sampler2D sky,hf;uniform vec2 px,scale,off;' +
    'float h(vec2 q){return texture2D(hf,q).r*2.-1.;}' +
    'void main(){vec2 q=vec2(v.x,1.-v.y);' +
    'float dx=h(q+vec2(px.x,0.))-h(q-vec2(px.x,0.));float dy=h(q+vec2(0.,px.y))-h(q-vec2(0.,px.y));' +
    'vec2 uv=(q+vec2(dx,dy)*.06)*scale+off;vec3 c=texture2D(sky,uv).rgb;' +
    'c+=vec3(.75,1.,.95)*clamp(-dx-dy,0.,1.)*.35;gl_FragColor=vec4(c,1.);}';
  function sh(type, src) { var o = gl.createShader(type); gl.shaderSource(o, src); gl.compileShader(o); return o; }
  var prog = gl.createProgram();
  gl.attachShader(prog, sh(gl.VERTEX_SHADER, vs)); gl.attachShader(prog, sh(gl.FRAGMENT_SHADER, fs));
  gl.linkProgram(prog);
  if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) return;
  gl.useProgram(prog);
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
  var loc = gl.getAttribLocation(prog, 'p'); gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
  function mk(unit) {
    var t = gl.createTexture(); gl.activeTexture(gl.TEXTURE0 + unit); gl.bindTexture(gl.TEXTURE_2D, t);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    return t;
  }
  var img = new Image(), imgW = 1, imgH = 1;
  img.onload = function () {
    imgW = img.width; imgH = img.height;
    mk(0); gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGB, gl.RGB, gl.UNSIGNED_BYTE, img);
    tex = mk(1);
    gl.uniform1i(gl.getUniformLocation(prog, 'sky'), 0); gl.uniform1i(gl.getUniformLocation(prog, 'hf'), 1);
    document.body.insertBefore(canvas, document.body.firstChild);
    resize(); draw();
  };
  img.src = m[1];
  function resize() {
    var dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = innerWidth * dpr; canvas.height = innerHeight * dpr;
    gl.viewport(0, 0, canvas.width, canvas.height);
    W = Math.ceil(innerWidth / CELL) + 2; H = Math.ceil(innerHeight / CELL) + 2;
    a = new Float32Array(W * H); b = new Float32Array(W * H); field = new Uint8Array(W * H);
    var ca = innerWidth / innerHeight, ia = imgW / imgH, sx = 1, sy = 1;
    if (ca > ia) sy = ia / ca; else sx = ca / ia;  // cover, like background-size:cover
    gl.uniform2f(gl.getUniformLocation(prog, 'scale'), sx, sy);
    gl.uniform2f(gl.getUniformLocation(prog, 'off'), (1 - sx) / 2, (1 - sy) / 2);
    gl.uniform2f(gl.getUniformLocation(prog, 'px'), 1 / W, 1 / H);
    upload();
  }
  function upload() {
    for (var i = 0; i < a.length; i++) field[i] = Math.max(0, Math.min(255, 128 + a[i] * 127));
    gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.LUMINANCE, W, H, 0, gl.LUMINANCE, gl.UNSIGNED_BYTE, field);
  }
  function draw() { gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4); }
  var running = false, last = null;
  function poke(x, y, strength) {
    var cx = Math.round(x / CELL) + 1, cy = Math.round(y / CELL) + 1;
    for (var j = -2; j <= 2; j++) for (var i = -2; i <= 2; i++) {
      var xx = cx + i, yy = cy + j, d = i * i + j * j;
      if (xx > 0 && yy > 0 && xx < W - 1 && yy < H - 1 && d <= 4) a[yy * W + xx] += strength * (1 - d / 5);
    }
    if (!running) { running = true; requestAnimationFrame(step); }
  }
  function step() {
    var energy = 0;
    for (var y = 1; y < H - 1; y++) for (var x = 1; x < W - 1; x++) {
      var k = y * W + x;
      var n = (a[k - 1] + a[k + 1] + a[k - W] + a[k + W]) / 2 - b[k];
      n *= DAMP; b[k] = n; energy += n < 0 ? -n : n;
    }
    var t = a; a = b; b = t;
    upload(); draw();
    if (energy > 0.5) requestAnimationFrame(step); else running = false;
  }
  addEventListener('pointermove', function (e) {
    var x = e.clientX, y = e.clientY;
    if (last) {  // fill in fast moves so the wake is continuous
      var dx = x - last[0], dy = y - last[1], steps = Math.min(8, Math.ceil(Math.hypot(dx, dy) / (CELL * 2)));
      for (var s = 1; s <= steps; s++) poke(last[0] + dx * s / steps, last[1] + dy * s / steps, 0.35);
    } else poke(x, y, 0.35);
    last = [x, y];
  }, { passive: true });
  addEventListener('pointerleave', function () { last = null; });
  addEventListener('pointerdown', function (e) { poke(e.clientX, e.clientY, 1.2); }, { passive: true });
  addEventListener('resize', function () { resize(); draw(); });
})();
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
  <div class="cap">{(total_net / total_cap if total_cap else 0):+.2%} on {_money(total_cap, False)} paper capital</div></div>
   <div><div class="label">Open exposure</div><div class="num">{_money(total_open, False)}</div>
    <div class="bar" role="meter" aria-label="Open exposure vs {EXPOSURE_CAP:.0%} cap" aria-valuemin="0" aria-valuemax="100" aria-valuenow="{use * 100:.0f}"><i style="width:{min(100, use * 100):.1f}%"></i></div>
    <div class="cap">{use:.0%} of the {_money(exposure_cap, False)} cap</div></div>
   <div><div class="label">Fees paid</div><div class="num">{_money(total_fees, False)}</div><div class="cap">Kalshi taker + spot</div></div>
   <div><div class="label">Closed trades</div><div class="num">{total_closed}</div><div class="cap">{win_all}</div></div>
   <div class="spark-hero">{_spark_svg(list(total_by_day.values()), "var(--accent)", 360, 96)}</div>
  </div>'''

    # agent tiles
    cards = []
    for key, label, desc, cmd, color in AGENTS:
        if key == "ratchet":
            continue
        s = stats[key]
        win = f"{s['wins'] / s['closed']:.0%}" if s["closed"] else "–"
        ret = s["net"] / capital[key] if capital[key] else 0
        htext, hcls = health[key]
        aside = ""
        if key == "btc":
            r = stats["ratchet"]
            aside = (f'<div class="aside"><span>Ratchet exit test, not in totals</span>'
                     f'<span>{_money(r["net"])} · {r["closed"]} closed</span></div>')
        spark = _spark_svg([v for _, v in curve[key]], color)
        cards.append(f'''<article class="tile c4 agent">
  <div class="row"><span class="name">{_esc(label)}</span><span class="state">{dot(hcls)} {_esc(htext)}</span></div>
  <div class="cap desc">{_esc(desc)}</div>
  <div class="num big {_cls(s["net"])}">{_arrow(s["net"])}{_money(s["net"])}</div>
  <div class="cap">{ret:+.1%} on {_money(capital[key], False)}</div>
  <div class="spark">{spark}</div>
  <dl><div><dt>Closed</dt><dd>{s["closed"]}</dd></div><div><dt>Win rate</dt><dd>{win}</dd></div>
  <div><dt>Open</dt><dd>{s["open"]}</dd></div><div><dt>Fees</dt><dd>{_money(s["fees"], False)}</dd></div></dl>{aside}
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
            extra = f"model {t.model_prob:.0%} vs {t.entry_price * 100:.0f}¢"
        elif t.trade_id in stop_by_trade and stop_by_trade[t.trade_id] is not None:
            extra = f"stop {stop_by_trade[t.trade_id]:,.0f}"
        open_rows.append([swatch(a), _esc(t.asset), _esc(t.side),
                          (f"${t.entry_price:,.0f}" if t.entry_price >= 1 else f"{t.entry_price * 100:.0f}¢"), f"{t.quantity:,.6g}",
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
        _tile("Net P&amp;L, 3 agents", hero, 12),
        "".join(cards),
        f'<article class="tile c8 chart"><h2>Cumulative net P&amp;L<small>by agent, daily close</small></h2>{equity}</article>',
        _tile("Calibration", cal_body, 4, "prediction bets"),
        _tile("Open positions", _table(["Agent", "Asset / market", "Side", "Entry", "Qty", "Cost", "Edge or stop", "Opened"],
                                       open_rows, "No open positions.", right=(3, 4, 5)), 8, f"{len(open_rows)} open"),
        _tile("Weather cities", f'<div class="cities">{"".join(citycal)}</div>' if citycal else
              '<p class="muted">Starts after the first weather run. A city bets once 7 days are checked.</p>',
              4, f"bets after {CITY_DAYS} checked days"),
        _tile("Recent closed trades", _table(["Agent", "Asset / market", "Opened", "Closed", "Net"], recent,
                                             "No closed trades yet.", right=(4,)), 8),
        _tile("Weather watch list", _table(["Date", "Market", "Model", "Market price"], watch,
                                           "Nothing flagged. Big model vs market gaps show up here.", right=(2, 3)),
              4, "model vs market gaps"),
    ])
    return f'''<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="300"><title>Paper trading dashboard</title>
<style>{_font_faces()}:root{{--sky:url("{_sky_url()}")}}{CSS}</style></head><body>
<main class="shell">
<header class="top"><h1>Paper trading dashboard</h1>
 <label class="search"><input id="q" type="search" placeholder="Filter" aria-label="Filter tables by market, agent or date"></label>
 <span class="badge">Paper only</span><span class="meta">Updated {_esc(now)} · refreshes every 5 min</span>
 <button class="iconbtn" onclick="location.reload()" title="Reload" aria-label="Reload"><svg viewBox="0 0 24 24"><path d="M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7"/></svg></button>
</header>
{alert}
<section class="grid">{tiles}</section>
<p class="foot">Built from data/ledger.csv</p>
</main><script>{SCRIPT}</script></body></html>'''


def _font_faces():
    """Spartan (closest open match to Utari: same geometric single-story a, hooked t and stem weight) and Tinos (Times style serif), embedded so the
    page needs no font downloads. Both are open licensed (OFL and Apache 2.0)."""
    import base64
    out = []
    for family, fname, weight, style in (("Spartan", "spartan.woff2", "100 900", "normal"),
                                         ("Tinos", "tinos-400.woff2", "400", "normal"),
                                         ("Tinos", "tinos-400i.woff2", "400", "italic")):
        path = os.path.join(os.path.dirname(__file__), "assets", fname)
        if os.path.exists(path):
            with open(path, "rb") as fh:
                data = base64.b64encode(fh.read()).decode()
            out.append(f"@font-face{{font-family:'{family}';font-weight:{weight};font-style:{style};font-display:swap;"
                       f"src:url(data:font/woff2;base64,{data}) format('woff2')}}")
    return "".join(out)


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
