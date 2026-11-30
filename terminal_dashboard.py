"""
terminal_dashboard.py – Bloomberg-stílusú portfólió-terminál (egyetlen, önálló HTML)
==================================================================================

Ugyanazt az elemzést használja, mint a portfolio_dashboard.py (kockázat, stressz, Monte Carlo),
de terminál-kinézetű oldalt készít: hírfolyam, earnings-naptár, mozgó árfolyamsáv, időtáv-választós
chartok, riasztások, "mi lenne, ha" panel. Az oldalt egy jelszóval TITKOSÍTJA, így nyugodtan
kiteheted a GitHub Pages-re: aki nem tudja a jelszót, csak egy zárolt képernyőt lát.

Helyi használat:   python3 terminal_dashboard.py --demo
                   python3 terminal_dashboard.py --base HUF            (portfolio.csv kell hozzá)
Automatikus (GitHub Actions): lásd README.md.

Nem pénzügyi tanács. Az adatok a Yahoo Finance-ről jönnek (késleltetettek lehetnek).
"""
import argparse
import base64
import html
import json
import logging
import os
import re
import sys
import time
import webbrowser
from datetime import datetime, timezone

import numpy as np
import pandas as pd

import portfolio_dashboard as pdash

POS = {"beat", "beats", "surge", "surges", "soar", "soars", "jump", "jumps", "rally", "record", "upgrade", "upgraded",
       "raises", "raised", "strong", "growth", "bullish", "outperform", "boost", "wins", "partnership", "expands",
       "profit", "tops", "gains", "rises", "approval", "breakthrough", "demand", "unveils", "launches"}
NEG = {"miss", "misses", "plunge", "plunges", "falls", "drops", "downgrade", "downgraded", "cuts", "cut", "lawsuit",
       "probe", "investigation", "ban", "restrictions", "tariff", "tariffs", "concern", "concerns", "bubble", "slump",
       "weak", "delay", "delays", "recall", "fine", "fined", "antitrust", "selloff", "slides", "slips", "tumbles",
       "warns", "warning", "risk", "risks", "loses", "layoffs", "shortage", "crash", "fears", "decline", "declines"}


def sentiment(text):
    w = re.findall(r"[a-z']+", text.lower())
    p, n = sum(x in POS for x in w), sum(x in NEG for x in w)
    return (p - n) / (p + n) if p + n else 0.0


# =============================================================================
# ADATOK: hírek, earnings
# =============================================================================
def fetch_news(tickers, n=6):
    import yfinance as yf

    out, seen = [], set()
    for t in tickers:
        try:
            items = yf.Ticker(t).news or []
        except Exception:
            items = []
        for it in items[:n]:
            c = it.get("content", it)
            title = c.get("title") or it.get("title")
            if not title or title in seen:
                continue
            seen.add(title)
            pub = c.get("pubDate") or it.get("providerPublishTime")
            try:
                ts = float(pub) if isinstance(pub, (int, float)) else pd.Timestamp(pub).timestamp()
            except Exception:
                ts = 0.0
            prov = (c.get("provider") or {}).get("displayName") or it.get("publisher") or ""
            url = (c.get("canonicalUrl") or {}).get("url") or it.get("link") or ""
            out.append({"t": t, "title": title, "src": prov, "url": url, "ts": ts,
                        "s": sentiment(title + " " + (c.get("summary") or ""))})
        time.sleep(0.2)
    return sorted(out, key=lambda x: -x["ts"])[:60]


def fetch_earnings(tickers):
    import yfinance as yf

    res = {}
    for t in tickers:
        try:
            cal = yf.Ticker(t).calendar
            ed = cal.get("Earnings Date") if isinstance(cal, dict) else (
                cal.loc["Earnings Date"].tolist() if "Earnings Date" in cal.index else None)
            if ed:
                ed = [pd.Timestamp(x) for x in (ed if isinstance(ed, (list, tuple)) else [ed])]
                fut = [x for x in ed if x >= pd.Timestamp.today().normalize()]
                if fut:
                    res[t] = min(fut).strftime("%Y-%m-%d")
        except Exception:
            pass
        time.sleep(0.2)
    return res


def demo_news(tickers):
    heads = ["{t} beats estimates, raises guidance on strong demand", "{t} shares slide on valuation concerns",
             "Analysts debate {t} outlook as market volatility rises", "{t} unveils new product roadmap",
             "Regulators open probe into {t} business practices"]
    now = time.time()
    rng = np.random.default_rng(1)
    out = []
    for t in tickers:
        for k in rng.choice(len(heads), 3, replace=False):
            h = heads[k].format(t=t)
            out.append({"t": t, "title": h, "src": "DEMO", "url": "", "ts": now - float(rng.integers(600, 200000)), "s": sentiment(h)})
    return sorted(out, key=lambda x: -x["ts"])


# =============================================================================
# ADAT-ÖSSZEÁLLÍTÁS
# =============================================================================
def cls(v):
    return "up" if v > 0 else "dn" if v < 0 else ""


def pc(v, d=1, sign=True):
    return "–" if v is None or (isinstance(v, float) and np.isnan(v)) else (f"{v * 100:+.{d}f}%" if sign else f"{v * 100:.{d}f}%")


def cp(v, d=1):
    return f"<span class='{cls(v)}'>{pc(v, d)}</span>" if v == v else "–"


def spark(s, w=84, h=22):
    y = np.asarray(s, dtype=float)
    y = y[~np.isnan(y)]
    if len(y) < 3:
        return ""
    lo, hi = y.min(), y.max()
    pts = " ".join(f"{i * w / (len(y) - 1):.1f},{h - 2 - (v - lo) / ((hi - lo) or 1) * (h - 4):.1f}" for i, v in enumerate(y))
    col = "#18d66b" if y[-1] >= y[0] else "#ff4d4d"
    return f"<svg width='{w}' height='{h}'><polyline points='{pts}' fill='none' stroke='{col}' stroke-width='1.3'/></svg>"


def build(c, news, earn, a):
    pos, A, base, total = c["pos"].sort_values("value", ascending=False), c["A"], c["base"], c["total"]
    last, prev = A.iloc[-1], A.iloc[-2]
    ch = lambda n: A.iloc[-1] / A.iloc[-1 - n] - 1
    d1, d5, d21, d63 = ch(1), ch(5), ch(21), ch(63)
    day_pnl = float((pos["shares"] * (last - prev)[pos.index]).sum())
    day_pct = day_pnl / (total - day_pnl)
    pnl_ok = pos["pnl"].notna().all()
    cost = float((pos["value"] - pos["pnl"]).sum()) if pnl_ok else np.nan
    tp = float(pos["pnl"].sum()) if pnl_ok else np.nan
    esc = html.escape

    # --- árfolyamsáv
    items = "".join(f"<span class='ti'><b>{esc(t)}</b> {last[t]:,.2f} <span class='{cls(d1[t])}'>{pc(d1[t], 2)}</span></span>" for t in pos.index)
    tape = f"<div class='in'>{items}{items}</div>"

    # --- KPI sáv
    kp = [("PORTFÓLIÓ ÉRTÉK", f"{total:,.0f} {base}", ""), ("NAPI P&L", f"<span class='{cls(day_pnl)}'>{day_pnl:+,.0f}</span> <small class='{cls(day_pnl)}'>{pc(day_pct, 2)}</small>", ""),
          ("ÖSSZES P&L", (f"<span class='{cls(tp)}'>{tp:+,.0f}</span> <small class='{cls(tp)}'>{pc(tp / cost, 1)}</small>" if pnl_ok else "–"), ""),
          ("ÉVES VOL.", pc(c["vol"], 1, False), ""), ("MAX ESÉS (múlt)", pc(c["maxdd"], 1, False), ""),
          ("VaR 95% (1 nap)", pc(c["var1"], 2, False), ""), ("BÉTA (SPY)", f"{c['beta_p']:.2f}", ""), ("EFF. POZÍCIÓ", f"{c['effn']:.1f}", "")]
    kpi = "".join(f"<div class='kpi'><span>{k}</span><b>{v}</b></div>" for k, v, _ in kp)

    # --- pozíciók
    rows = ""
    for t in pos.index:
        r = pos.loc[t]
        rows += (f"<tr data-t='{esc(t)}'><td class='am'>{esc(t)}</td><td>{last[t]:,.2f}</td><td>{cp(d1[t], 2)}</td><td>{cp(d5[t])}</td><td>{cp(d21[t])}</td>"
                 f"<td>{spark(A[t].iloc[-63:].values)}</td><td>{r['weight'] * 100:.1f}%</td><td>{r['value']:,.0f}</td>"
                 f"<td>{cp(r['pnl_pct']) if r['pnl_pct'] == r['pnl_pct'] else '–'}</td><td>{pc(c['sig'][t], 0, False)}</td><td>{c['beta_i'][t]:.2f}</td><td>{c['rc'][t] * 100:.0f}%</td></tr>")
    postable = ("<table class='t'><tr><th>TICKER</th><th>ÁR</th><th>1N</th><th>5N</th><th>1H</th><th>3 HÓ</th><th>SÚLY</th>"
                f"<th>ÉRTÉK ({base})</th><th>P&L%</th><th>VOL</th><th>BÉTA</th><th>KOCKÁZAT%</th></tr>{rows}</table>")

    # --- súly vs kockázat
    bars = ""
    for t in pos.index:
        w, rc = pos.loc[t, "weight"] * 100, c["rc"][t] * 100
        bars += (f"<div class='br'><span class='am'>{esc(t)}</span><div><i class='b1' style='width:{min(w, 100):.0f}%'></i><em>{w:.0f}% súly</em></div>"
                 f"<div><i class='b2' style='width:{min(rc, 100):.0f}%'></i><em>{rc:.0f}% kockázat</em></div></div>")

    # --- korreláció
    cm, labs = c["corr"].values, list(c["corr"].columns)
    corr = "<table class='t hm'><tr><th></th>" + "".join(f"<th>{esc(x)}</th>" for x in labs) + "</tr>"
    for i, x in enumerate(labs):
        corr += f"<tr><td class='am'>{esc(x)}</td>" + "".join(
            f"<td style='background:rgba(255,160,40,{max(cm[i, j], 0) * 0.85:.2f});color:#fff'>{cm[i, j]:.2f}</td>" for j in range(len(labs))) + "</tr>"
    corr += "</table>"

    # --- stressz + Monte Carlo
    sh = "".join(f"<tr><td>Piac (SPY) {s:+.0%}</td><td>{cp(v)}</td><td>{v * total:+,.0f}</td></tr>" for s, v in c["shocks"].items())
    ev = "".join(f"<tr><td>{esc(e['name'])}</td><td>{cp(e['ret'])}</td><td>{e['ret'] * total:+,.0f}</td></tr>" for e in c["events"])
    w21 = c["worst21"]
    ev += f"<tr><td>Legrosszabb 21 nap ({w21['start']:%Y-%m-%d} → {w21['end']:%Y-%m-%d})</td><td>{cp(w21['ret'])}</td><td>{w21['ret'] * total:+,.0f}</td></tr>"
    stress = f"<table class='t'><tr><th>FORGATÓKÖNYV</th><th>HATÁS</th><th>{base}</th></tr>{sh}{ev}</table>"
    term = c["mc"]["term"]
    mct = (f"<div class='mc'><span>ROSSZ (5.) <b class='{cls(np.percentile(term, 5))}'>{pc(np.percentile(term, 5), 0)}</b></span>"
           f"<span>MEDIÁN <b class='{cls(np.percentile(term, 50))}'>{pc(np.percentile(term, 50), 0)}</b></span>"
           f"<span>JÓ (95.) <b class='{cls(np.percentile(term, 95))}'>{pc(np.percentile(term, 95), 0)}</b></span>"
           f"<span>P(VESZTESÉG) <b>{np.mean(term < 0):.0%}</b></span><span>P(&lt;-20%) <b>{np.mean(term < -0.2):.0%}</b></span></div>")

    # --- riasztások
    alerts = "".join(f"<div class='al {k}'>{t}</div>" for k, t in pdash.flags(c))

    # --- earnings
    er = sorted(earn.items(), key=lambda x: x[1])
    earnh = ("<table class='t'><tr><th>TICKER</th><th>KÖVETKEZŐ JELENTÉS</th><th>NAP</th></tr>" +
             "".join(f"<tr><td class='am'>{esc(t)}</td><td>{d}</td><td>{(pd.Timestamp(d) - pd.Timestamp.today().normalize()).days}</td></tr>" for t, d in er) + "</table>") if er else "<div class='mu'>Nincs adat a közelgő jelentésekről.</div>"

    # --- hírek
    tks = list(pos.index)
    chips = "<button class='chip on' data-f='*'>MIND</button>" + "".join(f"<button class='chip' data-f='{esc(t)}'>{esc(t)}</button>" for t in tks)
    nh = ""
    for n in news:
        dot = "up" if n["s"] > 0.15 else "dn" if n["s"] < -0.15 else "mu"
        ttl = esc(n["title"])
        lnk = f"<a href='{esc(n['url'])}' target='_blank' rel='noopener'>{ttl}</a>" if n["url"].startswith("http") else ttl
        nh += f"<div class='nw' data-t='{esc(n['t'])}' data-ts='{n['ts']:.0f}'><span class='{dot}'>●</span> <b class='am'>{esc(n['t'])}</b> {lnk} <small class='mu'>{esc(n['src'])} · <span class='ago'></span></small></div>"
    newsh = f"<div class='chips'>{chips}</div><div id='nl'>{nh or '<div class=mu>Nem érkezett hír.</div>'}</div>"

    # --- idősorok a chartokhoz
    ix = c["eq"].index
    mcp = np.percentile(c["mc"]["paths"], [5, 25, 50, 75, 95], axis=0)
    data = {
        "gen": time.time(), "base": base, "total": total,
        "x": [d.strftime("%Y-%m-%d") for d in ix],
        "pf": [round(float(v), 5) for v in c["eq"].values],
        "spy": [round(float(v), 5) for v in c["spy_eq"].loc[ix].values],
        "dd": [round(float(v) * 100, 3) for v in c["dd"].values],
        "mcx": list(range(1, mcp.shape[1] + 1)), "mc": [[round(float(v), 4) for v in row] for row in mcp],
        "pos": [{"t": t, "v": float(pos.loc[t, "value"]), "b": float(c["beta_i"][t])} for t in pos.index],
    }
    return {"TAPE": tape, "KPI": kpi, "POSTABLE": postable, "BARS": bars, "CORR": corr, "STRESS": stress, "MCT": mct,
            "ALERTS": alerts, "EARN": earnh, "NEWS": newsh, "DATA": json.dumps(data).replace("</", "<\\/"),
            "ASOF": f"{c['last_date']:%Y-%m-%d}", "BASE": base, "N": str(len(pos))}


# =============================================================================
# SABLON (terminál-kinézet)
# =============================================================================
TEMPLATE = r"""<!doctype html><html lang="hu"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex,nofollow">
<title>PORTFOLIO TERMINAL</title><style>
:root{--bg:#000;--pn:#0b0b0b;--ln:#2b2b2b;--am:#ffa028;--tx:#e8e8e8;--mu:#858585;--up:#18d66b;--dn:#ff4d4d}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--tx);font:12.5px/1.4 "SF Mono",Menlo,Consolas,"Liberation Mono",monospace}
.top{background:#121212;border-bottom:2px solid var(--am);display:flex;gap:18px;padding:7px 12px;align-items:center;flex-wrap:wrap}
.top b.l{color:var(--am);letter-spacing:.12em}.top .r{margin-left:auto;color:var(--mu)}.top span{margin-right:4px}
.tape{overflow:hidden;white-space:nowrap;background:#050505;border-bottom:1px solid var(--ln);padding:4px 0}
.tape .in{display:inline-block;padding-left:100%;animation:tp 70s linear infinite}@keyframes tp{to{transform:translateX(-100%)}}
.ti{margin-right:26px}.ti b{color:var(--am)}
.grid{display:grid;grid-template-columns:repeat(12,minmax(0,1fr));gap:8px;padding:8px}
.p{background:var(--pn);border:1px solid var(--ln);min-width:0}.p>h3{margin:0;padding:4px 9px;background:#171717;color:var(--am);font-size:11px;letter-spacing:.12em;border-bottom:1px solid var(--ln);display:flex;justify-content:space-between;align-items:center}
.p .b{padding:9px}.c12{grid-column:span 12}.c8{grid-column:span 8}.c6{grid-column:span 6}.c4{grid-column:span 4}
@media(max-width:960px){.c8,.c6,.c4{grid-column:span 12}}
.kp{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:1px;background:var(--ln)}
.kpi{background:var(--pn);padding:8px 10px}.kpi span{color:var(--mu);font-size:10.5px;letter-spacing:.08em;display:block}.kpi b{font-size:17px;font-weight:600}.kpi small{font-size:11px}
.up{color:var(--up)}.dn{color:var(--dn)}.mu{color:var(--mu)}.am{color:var(--am);font-weight:600}
table.t{border-collapse:collapse;width:100%}table.t th{color:var(--am);font-weight:600;text-align:right;padding:4px 7px;border-bottom:1px solid var(--ln);font-size:10.5px;letter-spacing:.06em}
table.t td{text-align:right;padding:4px 7px;border-bottom:1px solid #161616;white-space:nowrap}table.t th:first-child,table.t td:first-child{text-align:left}
table.t tr:hover td{background:#141414}.scr{overflow-x:auto}
.hm td{text-align:center;padding:5px 3px}
.btn{background:#161616;color:var(--tx);border:1px solid var(--ln);padding:2px 8px;cursor:pointer;font:inherit;font-size:11px;margin-left:3px}.btn.on{background:var(--am);color:#000;border-color:var(--am)}
.chip{background:#141414;color:var(--mu);border:1px solid var(--ln);padding:2px 8px;cursor:pointer;font:inherit;font-size:11px;margin:0 4px 6px 0}.chip.on{color:#000;background:var(--am);border-color:var(--am)}
.ch{position:relative;width:100%}.ch svg{display:block}.tt{position:absolute;top:6px;left:56px;background:#000;border:1px solid var(--am);padding:3px 7px;font-size:11px;pointer-events:none;display:none;white-space:nowrap}
.br{display:grid;grid-template-columns:62px 1fr 1fr;gap:8px;margin:5px 0;align-items:center}.br div{background:#141414;height:15px;position:relative}
.br i{position:absolute;left:0;top:0;bottom:0}.b1{background:#2f6fc0}.b2{background:var(--am)}.br em{position:absolute;left:5px;top:0;font-style:normal;font-size:10px;color:#fff;line-height:15px;text-shadow:0 0 3px #000}
.al{padding:6px 9px;margin:5px 0;border-left:3px solid var(--am);background:#12100a}.al.info{border-color:#4aa3ff;background:#0a0f16}.al.ok{border-color:var(--up);background:#0a120d}
.mc{display:flex;flex-wrap:wrap;gap:6px 18px;margin-top:8px}.mc b{font-size:14px}.mc span{color:var(--mu)}
#nl{max-height:430px;overflow:auto}.nw{padding:4px 0;border-bottom:1px solid #161616}.nw a{color:var(--tx);text-decoration:none}.nw a:hover{color:var(--am)}
.sl{display:grid;grid-template-columns:70px 1fr 56px 100px;gap:8px;align-items:center;margin:4px 0}.sl input{width:100%;accent-color:#ffa028}
.stale{color:#000;background:var(--am);padding:2px 8px}
.foot{padding:10px 12px;color:var(--mu);font-size:11px;border-top:1px solid var(--ln)}
</style></head><body>
<div class="top"><b class="l">PORTFOLIO TERMINAL</b><span>BASE: %%BASE%%</span><span>POZÍCIÓK: %%N%%</span><span id="mk"></span><span class="r" id="age"></span></div>
<div class="tape">%%TAPE%%</div>
<div class="grid">
<div class="p c12"><h3>ÖSSZKÉP <span class="mu">adat: %%ASOF%%</span></h3><div class="kp">%%KPI%%</div></div>
<div class="p c12"><h3>POZÍCIÓK</h3><div class="b scr">%%POSTABLE%%</div></div>
<div class="p c8"><h3>PORTFÓLIÓ vs SPY (mai súlyokkal, %-os változás) <span id="r1"></span></h3><div class="b"><div class="ch" id="c1"></div></div></div>
<div class="p c4"><h3>RIASZTÁSOK</h3><div class="b">%%ALERTS%%</div></div>
<div class="p c6"><h3>DRAWDOWN % <span id="r2"></span></h3><div class="b"><div class="ch" id="c2"></div></div></div>
<div class="p c6"><h3>SÚLY vs KOCKÁZATI HOZZÁJÁRULÁS</h3><div class="b">%%BARS%%</div></div>
<div class="p c8"><h3>HÍRFOLYAM</h3><div class="b">%%NEWS%%</div></div>
<div class="p c4"><h3>EARNINGS NAPTÁR</h3><div class="b">%%EARN%%</div></div>
<div class="p c6"><h3>STRESSZ-TESZTEK</h3><div class="b scr">%%STRESS%%</div></div>
<div class="p c6"><h3>MONTE CARLO – KÖVETKEZŐ 12 HÓ (1.0 = MA)</h3><div class="b"><div class="ch" id="c3"></div>%%MCT%%</div></div>
<div class="p c6"><h3>KORRELÁCIÓ</h3><div class="b scr">%%CORR%%</div></div>
<div class="p c6"><h3>MI LENNE, HA…</h3><div class="b"><div class="sl"><b class="am">PIAC</b><input type="range" id="mkt" min="-50" max="30" value="0"><span id="mko">0%</span><span class="mu">béta szerint</span></div><div id="sls"></div>
<div style="margin-top:8px;border-top:1px solid var(--ln);padding-top:8px">VÁLTOZÁS: <b id="tot" style="font-size:16px"></b> <span id="totp"></span></div></div></div>
</div>
<div class="foot">Nem pénzügyi tanács. Az adatok a Yahoo Finance-ről érkeznek, késleltetettek lehetnek; a kockázati mutatók múltbeli adatokra épülnek, válság idején a valós veszteség nagyobb lehet. A frissítés időszakos, nem valós idejű.</div>
<script id="D" type="application/json">%%DATA%%</script>
<script>
var D=JSON.parse(document.getElementById('D').textContent);
function $(i){return document.getElementById(i)}
function fmt(n){return Math.round(n).toLocaleString('en-US')}
function lineChart(id,xs,series,o){
 var el=$(id);if(!el)return;var W=el.clientWidth||520,H=o.h||230,L=46,R=8,T=8,B=20;
 var n=xs.length,i0=o.n?Math.max(0,n-o.n):0,x=xs.slice(i0),mn=1e18,mxv=-1e18,S=[];
 series.forEach(function(s){var y=s.y.slice(i0);if(o.rebase){var b0=y[0];y=y.map(function(v){return (v/b0-1)*100})}
  S.push({c:s.c,n:s.n,y:y,w:s.w||1.4});y.forEach(function(v){if(v<mn)mn=v;if(v>mxv)mxv=v})});
 if(o.zero){mn=Math.min(mn,0);mxv=Math.max(mxv,0)}var pad=(mxv-mn)*.06||1;mn-=pad;mxv+=pad;
 var m=x.length;function px(i){return L+(W-L-R)*i/(m-1)}function py(v){return T+(H-T-B)*(1-(v-mn)/(mxv-mn))}
 var g='',k;for(k=0;k<=4;k++){var v=mn+(mxv-mn)*k/4,yy=py(v);g+='<line x1="'+L+'" x2="'+(W-R)+'" y1="'+yy+'" y2="'+yy+'" stroke="#1d1d1d"/><text x="'+(L-4)+'" y="'+(yy+3)+'" fill="#858585" font-size="10" text-anchor="end">'+v.toFixed(o.d===undefined?1:o.d)+(o.suf||'')+'</text>'}
 [0,Math.floor(m/2),m-1].forEach(function(i,j){g+='<text x="'+px(i)+'" y="'+(H-5)+'" fill="#858585" font-size="10" text-anchor="'+(j===0?'start':j===2?'end':'middle')+'">'+x[i]+'</text>'});
 if(mn<0&&mxv>0)g+='<line x1="'+L+'" x2="'+(W-R)+'" y1="'+py(0)+'" y2="'+py(0)+'" stroke="#555"/>';
 var P='';S.forEach(function(s,si){var d='';s.y.forEach(function(v,i){d+=(i?'L':'M')+px(i).toFixed(1)+','+py(v).toFixed(1)});
  if(o.area&&si===0){P+='<path d="'+d+'L'+px(m-1)+','+py(0)+'L'+px(0)+','+py(0)+'Z" fill="'+s.c+'" fill-opacity=".25"/>'}
  P+='<path d="'+d+'" fill="none" stroke="'+s.c+'" stroke-width="'+s.w+'"/>'});
 el.innerHTML='<svg width="'+W+'" height="'+H+'">'+g+P+'<line id="'+id+'x" y1="'+T+'" y2="'+(H-B)+'" stroke="#ffa028" stroke-opacity=".6" style="display:none"/></svg><div class="tt" id="'+id+'t"></div>';
 var svg=el.firstChild,xl=$(id+'x'),tt=$(id+'t');
 function mv(e){var r=svg.getBoundingClientRect(),cx=(e.touches?e.touches[0].clientX:e.clientX)-r.left,i=Math.round((cx-L)/(W-L-R)*(m-1));
  if(i<0||i>=m){return}xl.setAttribute('x1',px(i));xl.setAttribute('x2',px(i));xl.style.display='';tt.style.display='block';
  var t=x[i];S.forEach(function(s){t+='  <span style="color:'+s.c+'">'+(s.n||'')+' '+s.y[i].toFixed(o.d===undefined?2:o.d)+(o.suf||'')+'</span>'});tt.innerHTML=t}
 svg.addEventListener('mousemove',mv);svg.addEventListener('touchmove',mv);
 svg.addEventListener('mouseleave',function(){xl.style.display='none';tt.style.display='none'})}
var RG=[['1H',21],['3H',63],['6H',126],['1É',252],['MAX',0]],rn={c1:126,c2:252};
function btns(id,cid){var h='';RG.forEach(function(r){h+='<button class="btn'+((rn[cid]||0)===r[1]?' on':'')+'" data-c="'+cid+'" data-n="'+r[1]+'">'+r[0]+'</button>'});$(id).innerHTML=h}
function draw(){
 lineChart('c1',D.x,[{n:'PF',y:D.pf,c:'#ffa028',w:1.8},{n:'SPY',y:D.spy,c:'#6b7a8f',w:1.2}],{rebase:true,n:rn.c1,suf:'%',zero:true});
 lineChart('c2',D.x,[{n:'DD',y:D.dd,c:'#ff4d4d'}],{n:rn.c2,suf:'%',area:true,zero:true,h:200});
 lineChart('c3',D.mcx,[{n:'5.',y:D.mc[0],c:'#8a4040',w:1},{n:'25.',y:D.mc[1],c:'#a98b4a',w:1},{n:'50.',y:D.mc[2],c:'#ffa028',w:2},{n:'75.',y:D.mc[3],c:'#5f9a6b',w:1},{n:'95.',y:D.mc[4],c:'#18d66b',w:1}],{d:2,h:210});
 btns('r1','c1');btns('r2','c2')}
document.addEventListener('click',function(e){var t=e.target;
 if(t.className.indexOf('btn')>-1&&t.getAttribute('data-c')){rn[t.getAttribute('data-c')]=+t.getAttribute('data-n');draw()}
 if(t.className.indexOf('chip')>-1){var f=t.getAttribute('data-f'),cs=document.getElementsByClassName('chip'),i;for(i=0;i<cs.length;i++)cs[i].className='chip'+(cs[i]===t?' on':'');
  var ns=document.getElementsByClassName('nw');for(i=0;i<ns.length;i++)ns[i].style.display=(f==='*'||ns[i].getAttribute('data-t')===f)?'':'none'}});
var rz;window.addEventListener('resize',function(){clearTimeout(rz);rz=setTimeout(draw,150)});draw();
// hírek kora, adat kora, piac állapota
function ago(ts){var s=Date.now()/1000-ts;return s<3600?Math.max(1,Math.round(s/60))+' perce':s<86400?Math.round(s/3600)+' órája':Math.round(s/86400)+' napja'}
var ns=document.getElementsByClassName('ago'),nn=document.getElementsByClassName('nw'),q;for(q=0;q<nn.length;q++){ns[q].textContent=ago(+nn[q].getAttribute('data-ts'))}
var age=Math.round((Date.now()/1000-D.gen)/60);$('age').innerHTML=age>240?'<span class="stale">ADAT KORA: '+Math.round(age/60)+' ÓRA</span>':'ADAT KORA: '+age+' PERC';
try{var pp=new Intl.DateTimeFormat('en-US',{timeZone:'America/New_York',hour:'numeric',minute:'numeric',weekday:'short',hourCycle:'h23'}).formatToParts(new Date()),o={};pp.forEach(function(p){o[p.type]=p.value});
 var mins=(+o.hour)*60+(+o.minute),wd=o.weekday!=='Sat'&&o.weekday!=='Sun';$('mk').innerHTML='NYSE: '+(wd&&mins>=570&&mins<960?'<span class="up">NYITVA</span>':'<span class="mu">ZÁRVA</span>')}catch(e){}
// mi lenne, ha
var box=$('sls'),mkt=$('mkt'),TV=D.pos.reduce(function(a,x){return a+x.v},0);
D.pos.forEach(function(x,i){var d=document.createElement('div');d.className='sl';d.innerHTML='<b class="am">'+x.t+'</b><input type="range" min="-95" max="150" value="0" id="s'+i+'"><span id="o'+i+'">0%</span><span class="mu" id="v'+i+'"></span>';box.appendChild(d);d.getElementsByTagName('input')[0].addEventListener('input',up)});
function up(){var s=0;D.pos.forEach(function(x,i){var p=+$('s'+i).value;$('o'+i).textContent=(p>0?'+':'')+p+'%';var c=x.v*p/100;s+=c;$('v'+i).textContent=(c>=0?'+':'')+fmt(c)});
 var e=$('tot');e.textContent=(s>=0?'+':'')+fmt(s)+' '+D.base;e.className=s>=0?'up':'dn';var pp=s/TV*100;$('totp').textContent='('+(pp>=0?'+':'')+pp.toFixed(1)+'%)'}
mkt.addEventListener('input',function(){var m=+mkt.value;$('mko').textContent=(m>0?'+':'')+m+'%';D.pos.forEach(function(x,i){$('s'+i).value=Math.max(-95,Math.min(150,Math.round(x.b*m)))});up()});up();
</script></body></html>"""


def render(parts):
    out = TEMPLATE
    for k, v in parts.items():
        out = out.replace("%%" + k + "%%", v)
    return out


# =============================================================================
# TITKOSÍTÁS (AES-256-GCM + PBKDF2) – a böngésző a jelszóval oldja fel
# =============================================================================
LOCK = r"""<!doctype html><html lang="hu"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow"><title>Terminal</title><style>
body{margin:0;background:#000;color:#e8e8e8;font:14px "SF Mono",Menlo,Consolas,monospace;display:flex;align-items:center;justify-content:center;min-height:100vh}
.b{border:1px solid #2b2b2b;border-top:3px solid #ffa028;background:#0b0b0b;padding:26px;width:min(92vw,360px)}
h1{margin:0 0 4px;color:#ffa028;font-size:15px;letter-spacing:.14em}p{color:#858585;margin:0 0 16px;font-size:12px}
input[type=password]{width:100%;padding:10px;background:#000;border:1px solid #3a3a3a;color:#ffa028;font:inherit;margin-bottom:10px}
button{width:100%;padding:10px;background:#ffa028;border:0;color:#000;font:inherit;font-weight:700;cursor:pointer}
label{display:block;color:#858585;font-size:12px;margin:2px 0 12px}#e{color:#ff4d4d;font-size:12px;min-height:16px;margin-top:8px}
</style></head><body><div class="b"><h1>PORTFOLIO TERMINAL</h1><p>ZÁROLT – add meg a jelszót</p>
<input type="password" id="pw" autocomplete="current-password" autofocus><label><input type="checkbox" id="rm" checked> Emlékezz rám ezen az eszközön</label>
<button id="go">FELOLDÁS</button><div id="e"></div></div>
<script>
var S="%%SALT%%",IV="%%IV%%",CT="%%CT%%",IT=%%IT%%;
function b(s){var r=atob(s),a=new Uint8Array(r.length),i;for(i=0;i<r.length;i++)a[i]=r.charCodeAt(i);return a}
async function unlock(pw,save){
 var k=await crypto.subtle.importKey('raw',new TextEncoder().encode(pw),'PBKDF2',false,['deriveKey']);
 var key=await crypto.subtle.deriveKey({name:'PBKDF2',salt:b(S),iterations:IT,hash:'SHA-256'},k,{name:'AES-GCM',length:256},false,['decrypt']);
 var pt=await crypto.subtle.decrypt({name:'AES-GCM',iv:b(IV)},key,b(CT));
 if(save){try{localStorage.setItem('pt_pw',pw)}catch(e){}}
 var h=new TextDecoder().decode(pt);document.open();document.write(h);document.close()}
function go(){var pw=document.getElementById('pw').value;document.getElementById('e').textContent='';
 unlock(pw,document.getElementById('rm').checked).catch(function(){document.getElementById('e').textContent='Hibás jelszó.';try{localStorage.removeItem('pt_pw')}catch(e){}})}
document.getElementById('go').addEventListener('click',go);document.getElementById('pw').addEventListener('keydown',function(e){if(e.key==='Enter')go()});
try{var sv=localStorage.getItem('pt_pw');if(sv){unlock(sv,false).catch(function(){localStorage.removeItem('pt_pw')})}}catch(e){}
</script></body></html>"""


def encrypt_page(page, password, iterations=250_000):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

    salt, iv = os.urandom(16), os.urandom(12)
    key = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=iterations).derive(password.encode())
    ct = AESGCM(key).encrypt(iv, page.encode("utf-8"), None)
    b64 = lambda x: base64.b64encode(x).decode()
    return (LOCK.replace("%%SALT%%", b64(salt)).replace("%%IV%%", b64(iv)).replace("%%CT%%", b64(ct)).replace("%%IT%%", str(iterations)))


# =============================================================================
# MAIN
# =============================================================================
def main():
    ap = argparse.ArgumentParser(description="Portfólió-terminál")
    ap.add_argument("--file", default="portfolio.csv")
    ap.add_argument("--base", default="USD")
    ap.add_argument("--years", type=int, default=5)
    ap.add_argument("--paths", type=int, default=2000)
    ap.add_argument("--prior-return", type=float, default=0.07)
    ap.add_argument("--news-n", type=int, default=6)
    ap.add_argument("--out", default="terminal.html")
    ap.add_argument("--password", default=os.environ.get("PAGE_PASSWORD", ""), help="ha megadod, az oldal titkosított lesz")
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--ci", action="store_true", help="csendes mód (publikus naplóhoz): nem ír ki személyes adatot")
    ap.add_argument("--no-open", action="store_true")
    a = ap.parse_args()
    a.base = a.base.upper()
    say = (lambda *x: None) if a.ci else print
    if a.ci:
        logging.getLogger("yfinance").setLevel(logging.CRITICAL)

    try:
        port = pdash.load_portfolio(a.file) if not a.demo else pdash.load_portfolio_demo()
        fxs = pdash.fx_symbols(port, a.base)
        say("[1/4] Árak letöltése...")
        P = pdash.demo_prices(port, fxs) if a.demo else pdash.fetch_prices(list(port.index), fxs, a.years)
        say("[2/4] Kockázatelemzés...")
        c = pdash.analyze(port, P, fxs, a.base, argparse.Namespace(paths=a.paths, prior_return=a.prior_return))
        say("[3/4] Hírek és jelentések...")
        tks = list(port.index)
        news = demo_news(tks) if a.demo else fetch_news(tks + ["SPY"], a.news_n)
        earn = {t: (pd.Timestamp.today() + pd.Timedelta(days=7 + 9 * i)).strftime("%Y-%m-%d") for i, t in enumerate(tks[:3])} if a.demo else fetch_earnings(tks)
        page = render(build(c, news, earn, a))
    except SystemExit as e:
        if a.ci:
            print("HIBA: az adatlekérés vagy az elemzés nem sikerült (a részletek a biztonság miatt nincsenek a naplóban; futtasd helyben a --demo nélkül).")
            sys.exit(1)
        raise

    say("[4/4] Oldal írása...")
    if a.password:
        page = encrypt_page(page, a.password)
        say("      Titkosítva (jelszóval védett).")
    elif a.ci:
        print("HIBA: CI módban kötelező a PAGE_PASSWORD (különben a portfóliód publikus lenne).")
        sys.exit(1)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write(page)
    if a.ci:
        print("OK")
        return
    print(f"\nKész: {os.path.abspath(a.out)}  ({'titkosítva' if a.password else 'jelszó nélkül, csak helyi használatra!'})")
    if not a.no_open:
        webbrowser.open("file://" + os.path.abspath(a.out))


if __name__ == "__main__":
    main()
