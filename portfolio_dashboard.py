"""
portfolio_dashboard.py – saját portfólió-követő és kockázati dashboard
=====================================================================

Betöltöd a pozícióidat egy egyszerű CSV-ből, és egy HTML dashboardot kapsz:
  • értékek, súlyok, nyereség/veszteség (P&L), devizahatás (pl. USD → HUF)
  • kockázat: volatilitás, VaR/CVaR, max drawdown, béta, korreláció
  • KOCKÁZATI HOZZÁJÁRULÁS: melyik pozíció adja a portfólió kockázatának hány %-át
  • koncentráció-figyelmeztetések emberi nyelven
  • stressz-tesztek: piaci sokk, történelmi időszakok, legrosszabb 21 nap
  • Monte Carlo: lehetséges kimenetelek a következő évre
  • INTERAKTÍV "Mi lenne, ha…" panel csúszkákkal

Az adataid a gépeden maradnak: a pozíciók nem kerülnek sehova, csak az árakat tölti le a Yahoo Finance.

Használat:
  1) python3 portfolio_dashboard.py --init          (létrehoz egy minta portfolio.csv-t)
  2) Nyisd meg a portfolio.csv-t, és írd át a saját pozícióidra (ticker, shares, buy_price, currency)
  3) python3 portfolio_dashboard.py                 (USD-ben)
     python3 portfolio_dashboard.py --base HUF      (forintban, devizahatással)
     python3 portfolio_dashboard.py --demo          (szintetikus adat, internet nélkül)

Telepítés:  pip3 install pandas numpy yfinance matplotlib

A portfolio.csv oszlopai:
  ticker      pl. NVDA, MSFT, SPY, OTP.BD
  shares      darabszám (törtrész is lehet)
  buy_price   átlagos vételi ár a ticker SAJÁT devizájában (elhagyható, de akkor nincs P&L)
  currency    a ticker devizája: USD, EUR, HUF… (elhagyható, alapértelmezés USD)

FIGYELEM: nem pénzügyi tanács. A kockázati mutatók a múltbeli adatokra épülnek, nem garantálják a jövőt.
"""
import argparse
import base64
import html
import io
import json
import os
import warnings
import webbrowser
from datetime import datetime

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")
TD = 252
SAMPLE = """ticker,shares,buy_price,currency
NVDA,10,120,USD
MSFT,5,380,USD
GOOGL,8,150,USD
AMZN,6,175,USD
SPY,8,520,USD
"""
NAVY, RED, GREY, GREEN, ORANGE, TEAL = "#1f3a93", "#d64550", "#8a8fa3", "#2e9e6b", "#e08a1e", "#0f6b6e"
EVENTS = {
    "2022-es medvepiac (2022-01-03 → 2022-10-12)": ("2022-01-03", "2022-10-12"),
    "2025-ös áprilisi vámsokk (2025-02-19 → 2025-04-08)": ("2025-02-19", "2025-04-08"),
}


# =============================================================================
# 1) BEOLVASÁS ÉS ADATOK
# =============================================================================
def load_portfolio(path):
    if not os.path.exists(path):
        raise SystemExit(f"Nem találom a(z) {path} fájlt. Futtasd előbb: python3 portfolio_dashboard.py --init")
    df = pd.read_csv(path)
    df.columns = [c.strip().lower() for c in df.columns]
    if not {"ticker", "shares"} <= set(df.columns):
        raise SystemExit("A CSV-ben legalább a 'ticker' és 'shares' oszlop kell.")
    df["ticker"] = df["ticker"].astype(str).str.strip().str.upper()
    df["shares"] = pd.to_numeric(df["shares"], errors="coerce")
    df["buy_price"] = pd.to_numeric(df["buy_price"], errors="coerce") if "buy_price" in df else np.nan
    df["currency"] = df["currency"].fillna("USD").astype(str).str.upper() if "currency" in df else "USD"
    df = df.dropna(subset=["shares"])
    df = df[df["shares"] > 0]
    if df.empty:
        raise SystemExit("A CSV-ben nincs érvényes pozíció (shares > 0).")
    df["cost"] = df["shares"] * df["buy_price"]
    g = df.groupby("ticker").agg(shares=("shares", "sum"), cost=("cost", lambda s: s.sum(min_count=1)),
                                 currency=("currency", "first"))
    g["buy_price"] = g["cost"] / g["shares"]
    return g.drop(columns="cost")


def fx_symbols(port, base):
    cur = set(port["currency"]) | {"USD"}
    return {c: f"{c}{base}=X" for c in cur if c != base}


def fetch_prices(tickers, fx_syms, years):
    import time

    import yfinance as yf

    syms = list(dict.fromkeys(tickers + ["SPY", "QQQ"] + list(fx_syms.values())))
    # A Yahoo/yfinance időnként átmenetileg hibázik (üres válasz, hiányzó
    # tickerek) – ilyenkor újrapróbálkozunk, mielőtt hibát dobnánk.
    missing = list(tickers)
    for attempt in range(1, 4):
        try:
            raw = yf.download(syms, period=f"{years}y", auto_adjust=True, progress=False, group_by="column")
            if raw is None or len(raw) == 0:
                raise ValueError("üres válasz a Yahoo Finance-től")
            close = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw[["Close"]]
            close = close.dropna(axis=1, how="all").ffill(limit=5)
            missing = [t for t in tickers if t not in close.columns]
            if not missing:
                return close
        except Exception:
            missing = list(tickers)
        if attempt < 3:
            time.sleep(20 * attempt)
    raise SystemExit(f"Nem sikerült árat letölteni ezekhez: {', '.join(missing)}. Ellenőrizd a ticker jelölését (pl. OTP.BD).")


def demo_prices(port, fx_syms, n=1900, seed=3):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(end=pd.Timestamp.today().normalize(), periods=n)
    f = rng.normal(0.0004, 0.010, n)
    cols = {}
    for t in list(port.index) + ["SPY", "QQQ"]:
        b = 1.0 if t == "SPY" else 1.2 if t == "QQQ" else rng.uniform(0.8, 1.7)
        cols[t] = 100 * np.exp(np.cumsum(b * f + rng.normal(0.0002, 0.009 if t not in ("SPY", "QQQ") else 0.002, n)))
    for c, sym in fx_syms.items():
        cols[sym] = 300 * np.exp(np.cumsum(rng.normal(0, 0.005, n)))
    return pd.DataFrame(cols, index=idx)


# =============================================================================
# 2) ELEMZÉS
# =============================================================================
def to_base(P, port, fx_syms, base):
    out = pd.DataFrame(index=P.index)
    for t, r in port.iterrows():
        s = P[t]
        if r["currency"] != base:
            s = s * P[fx_syms[r["currency"]]].reindex(P.index).ffill()
        out[t] = s
    bench = {}
    for b in ("SPY", "QQQ"):
        s = P[b]
        if base != "USD":
            s = s * P[fx_syms["USD"]].reindex(P.index).ffill()
        bench[b] = s
    return out, pd.DataFrame(bench)


def analyze(port, P, fx_syms, base, a):
    A, Bm = to_base(P, port, fx_syms, base)
    last = A.iloc[-1]
    pos = port.copy()
    pos["price_base"] = last
    pos["value"] = pos["shares"] * last
    total = float(pos["value"].sum())
    pos["weight"] = pos["value"] / total
    # P&L a pozíció saját devizájában (árfolyamhatás nélkül), majd mai árfolyamon átváltva
    loc_price = pd.Series({t: P[t].iloc[-1] for t in pos.index})
    pos["pnl_pct"] = loc_price / pos["buy_price"] - 1
    fx_now = pos["price_base"] / loc_price
    pos["pnl"] = (loc_price - pos["buy_price"]) * pos["shares"] * fx_now
    w = pos["weight"]

    R = A.pct_change().iloc[1:]
    Rm = Bm.pct_change().iloc[1:]
    ok = R.dropna(how="any")
    if len(ok) < 300:
        short = R.notna().sum().idxmin()
        raise SystemExit(f"Kevés közös történeti adat (legrövidebb: {short}). Növeld a --years értéket, vagy vedd ki az újonnan jegyzett papírt.")
    R, Rm = ok, Rm.loc[ok.index]
    pr = (R * w.values).sum(axis=1)  # a mai súlyokkal "visszatartott" portfólió
    eq = (1 + pr).cumprod()
    dd = eq / eq.cummax() - 1
    vol = pr.std() * np.sqrt(TD)
    cov = R.cov().values * TD
    wv = w.values
    pvar = wv @ cov @ wv
    rc = pd.Series(wv * (cov @ wv) / pvar, index=w.index)
    sig = np.sqrt(np.diag(cov))
    beta_i = pd.Series({t: np.cov(R[t], Rm["SPY"])[0, 1] / np.var(Rm["SPY"], ddof=1) for t in R.columns})
    beta_p = float((beta_i * w).sum())
    q5 = np.percentile(pr, 5)
    r21 = np.expm1(np.log1p(pr).rolling(21).sum()).dropna()
    corr = R.corr()
    k = len(w)
    avgcorr = float((corr.values.sum() - k) / (k * (k - 1))) if k > 1 else np.nan
    lw = np.log1p(pr).rolling(21).sum()
    wend = lw.idxmin()
    wstart = pr.index[max(pr.index.get_loc(wend) - 21, 0)]

    # stressz: piaci sokk bétával
    shocks = {s: float((beta_i * w).sum() * s) for s in (-0.10, -0.20, -0.30)}
    # stressz: történelmi események (a mai súlyokkal, a rendelkezésre álló pozíciókkal)
    events = []
    for name, (d0, d1) in EVENTS.items():
        i0, i1 = A.index.searchsorted(pd.Timestamp(d0)), A.index.searchsorted(pd.Timestamp(d1))
        if i0 >= len(A) or i1 >= len(A) or i0 == 0 and A.index[0] > pd.Timestamp(d0) + pd.Timedelta(days=7):
            continue
        p0, p1 = A.iloc[i0], A.iloc[i1]
        av = p0.notna() & p1.notna()
        if av.sum() == 0:
            continue
        ww = w[av] / w[av].sum()
        events.append({"name": name, "ret": float((ww * (p1[av] / p0[av] - 1)).sum()), "n": int(av.sum()), "of": k})

    # Monte Carlo: a portfólióhozamok blokk-bootstrapje, megszelídített driftellel
    rng = np.random.default_rng(42)
    x = pr.values - pr.values.mean() + a.prior_return / TD
    block, H = 10, TD
    nb = int(np.ceil(H / block))
    st = rng.integers(0, len(x) - block + 1, size=(a.paths, nb))
    idx = (st[:, :, None] + np.arange(block)).reshape(a.paths, -1)[:, :H]
    paths = np.cumprod(1 + x[idx], axis=1)
    term = paths[:, -1] - 1
    mdd = (paths / np.maximum.accumulate(paths, axis=1) - 1).min(axis=1)

    spy_eq = (1 + Rm["SPY"]).cumprod()
    return {
        "pos": pos, "total": total, "pr": pr, "eq": eq, "dd": dd, "vol": float(vol),
        "ret1y": float(eq.iloc[-1] / eq.iloc[-TD - 1] - 1) if len(eq) > TD else np.nan,
        "sharpe": float(pr.mean() / pr.std() * np.sqrt(TD)), "maxdd": float(dd.min()),
        "var1": float(-q5), "cvar1": float(-pr[pr <= q5].mean()), "var21": float(-np.percentile(r21, 5)),
        "beta_p": beta_p, "beta_i": beta_i, "rc": rc, "sig": pd.Series(sig, index=w.index),
        "corr": corr, "avgcorr": avgcorr, "effn": float(1 / (wv ** 2).sum()),
        "divr": float((wv * sig).sum() / np.sqrt(pvar)), "shocks": shocks, "events": events,
        "worst21": {"ret": float(np.expm1(lw.min())), "start": wstart, "end": wend},
        "mc": {"paths": paths, "term": term, "mdd": mdd}, "spy_eq": spy_eq, "Rm": Rm, "R": R,
        "base": base, "A": A, "last_date": A.index[-1],
    }


def flags(c):
    pos, L = c["pos"], []
    big = pos["weight"].idxmax()
    if pos["weight"].max() > 0.25:
        L.append(("warn", f"<b>{big}</b> a portfólió {pos['weight'].max():.0%}-a: egyetlen papír rossz napja jelentősen megmozgatja az egészet (koncentrációs kockázat)."))
    top3 = pos["weight"].nlargest(3).sum()
    if len(pos) > 3 and top3 > 0.70:
        L.append(("warn", f"A 3 legnagyobb pozíció együtt {top3:.0%}: a portfólió kevés tételre épül."))
    if c["effn"] < max(3, len(pos) * 0.5):
        L.append(("warn", f"A {len(pos)} pozíció kockázat szempontjából csak ~{c['effn']:.1f} egyenlő pozíciónak felel meg."))
    rcm = c["rc"].idxmax()
    if c["rc"].max() > 0.40:
        L.append(("warn", f"<b>{rcm}</b> adja a portfólió kockázatának {c['rc'].max():.0%}-át (súlya csak {pos.loc[rcm, 'weight']:.0%})."))
    if not np.isnan(c["avgcorr"]) and c["avgcorr"] > 0.6:
        L.append(("warn", f"Magas az átlagos korreláció ({c['avgcorr']:.2f}): a pozíciók jellemzően együtt esnek, a diverzifikáció gyenge."))
    if c["beta_p"] > 1.3:
        L.append(("warn", f"A portfólió bétája {c['beta_p']:.2f}: a piacnál átlagosan {c['beta_p']:.1f}-szer erősebben ingadozik."))
    if c["maxdd"] < -0.30:
        L.append(("warn", f"A mai súlyokkal a múltbeli legnagyobb esés {c['maxdd']:.0%} lett volna. Fel tudsz készülni erre lelkileg és pénzügyileg?"))
    hv = pos.index[c["sig"][pos.index] > 0.60].tolist()
    if hv:
        L.append(("warn", "Nagyon volatilis pozíció(k) (>60% éves ingadozás): " + ", ".join(hv) + "."))
    if pos["currency"].nunique() > 1 or (pos["currency"] != c["base"]).any():
        L.append(("info", f"Devizakockázat: a pozíciók egy része nem {c['base']}-ban jegyzett, ezért az árfolyam is mozgatja az értéket."))
    if not L:
        L.append(("ok", "Nincs kiemelt figyelmeztetés: a koncentráció és a korreláció mérsékelt."))
    return L


# =============================================================================
# 3) ÁBRÁK
# =============================================================================
def _plt():
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams.update({"axes.spines.top": False, "axes.spines.right": False, "axes.grid": True, "grid.color": "#e6e8ef",
                         "grid.linewidth": 0.7, "axes.facecolor": "#fbfbfd", "font.size": 9, "axes.titleweight": "bold",
                         "axes.titlesize": 11})
    return plt


def b64(fig, plt):
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=125, bbox_inches="tight")
    plt.close(fig)
    return base64.b64encode(buf.getvalue()).decode()


def charts(c):
    plt = _plt()
    pos, out = c["pos"].sort_values("weight"), {}
    fig, ax = plt.subplots(figsize=(7.5, 0.5 * len(pos) + 1.6))
    ax.barh(pos.index, pos["weight"] * 100, color=NAVY)
    for i, (t, r) in enumerate(pos.iterrows()):
        ax.text(r["weight"] * 100 + 0.5, i, f"{r['weight']:.0%}  ({r['value']:,.0f} {c['base']})", va="center", fontsize=8)
    ax.set_xlim(0, max(pos["weight"]) * 100 * 1.5)
    ax.set_title("Allokáció (a portfólió %-a)")
    out["alloc"] = b64(fig, plt)

    fig, ax = plt.subplots(figsize=(7.5, 3.8))
    ix = c["eq"].index
    ax.plot(ix, c["eq"] / c["eq"].iloc[0], color=NAVY, lw=2, label="Portfólió (mai súlyokkal)")
    ax.plot(ix, c["spy_eq"].loc[ix] / c["spy_eq"].loc[ix].iloc[0], color=GREY, lw=1.4, label="SPY")
    ax.set_title("Hogyan teljesített volna a mai portfólió? (kezdet = 1)")
    ax.legend(fontsize=8)
    out["eq"] = b64(fig, plt)

    fig, ax = plt.subplots(figsize=(7.5, 3.2))
    ax.fill_between(ix, c["dd"] * 100, 0, color=RED, alpha=0.35)
    ax.set_title("Drawdown (%): mennyit esett a portfólió a csúcsáról")
    out["dd"] = b64(fig, plt)

    fig, ax = plt.subplots(figsize=(7.5, 0.5 * len(pos) + 1.8))
    y = np.arange(len(pos))
    ax.barh(y + 0.2, pos["weight"] * 100, 0.4, color=NAVY, label="Súly (%)")
    ax.barh(y - 0.2, c["rc"][pos.index] * 100, 0.4, color=ORANGE, label="Hozzájárulás a kockázathoz (%)")
    ax.set_yticks(y)
    ax.set_yticklabels(pos.index)
    ax.set_title("Súly vs. kockázati hozzájárulás: ahol az narancs hosszabb, ott a papír 'drágább' kockázatban")
    ax.legend(fontsize=8)
    out["rc"] = b64(fig, plt)

    k = len(c["corr"])
    if k > 1:
        fig, ax = plt.subplots(figsize=(0.7 * k + 3, 0.6 * k + 2.4))
        ax.imshow(c["corr"].values, cmap="YlOrRd", vmin=0, vmax=1)
        ax.set_xticks(range(k))
        ax.set_xticklabels(c["corr"].columns, rotation=45)
        ax.set_yticks(range(k))
        ax.set_yticklabels(c["corr"].index)
        ax.grid(False)
        for i in range(k):
            for j in range(k):
                ax.text(j, i, f"{c['corr'].values[i, j]:.2f}", ha="center", va="center", fontsize=7)
        ax.set_title("Korreláció (napi hozamok)")
        out["corr"] = b64(fig, plt)

    fig, ax = plt.subplots(figsize=(7.5, 3.8))
    p = c["mc"]["paths"]
    xs = np.arange(1, p.shape[1] + 1)
    q = np.percentile(p, [5, 25, 50, 75, 95], axis=0)
    ax.fill_between(xs, q[0], q[4], color=NAVY, alpha=0.12, label="5–95 percentilis")
    ax.fill_between(xs, q[1], q[3], color=NAVY, alpha=0.25, label="25–75 percentilis")
    ax.plot(xs, q[2], color=NAVY, lw=2, label="Medián")
    ax.axhline(1, color="black", lw=0.8)
    ax.set_xlabel("Kereskedési nap")
    ax.set_title("Monte Carlo: a portfólió lehetséges útjai a következő évben (1 = most)")
    ax.legend(fontsize=8, loc="upper left")
    out["mc"] = b64(fig, plt)
    return out


# =============================================================================
# 4) HTML
# =============================================================================
CSS = """
body{font-family:-apple-system,Segoe UI,Roboto,sans-serif;background:#f3f4f9;color:#1c2033;margin:0}
.wrap{max-width:960px;margin:0 auto;padding:18px}h1{margin:0;font-size:26px}
h2{margin:30px 0 10px;font-size:19px;border-bottom:2px solid #1f3a93;padding-bottom:6px}
.sub{color:#6b7090;font-size:13px}.card{background:#fff;border-radius:12px;padding:16px 18px;box-shadow:0 1px 3px rgba(20,30,70,.08);margin:12px 0}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px;margin:14px 0}
.k{background:#fff;border-radius:10px;padding:12px 14px;box-shadow:0 1px 3px rgba(20,30,70,.08)}
.k b{display:block;font-size:22px}.k span{font-size:12px;color:#6b7090}
img{max-width:100%}.grid2{display:grid;grid-template-columns:1fr 1fr;gap:12px}@media(max-width:760px){.grid2{grid-template-columns:1fr}}
table{border-collapse:collapse;width:100%;font-size:13px}th{background:#1f3a93;color:#fff;text-align:right;padding:6px 8px}
th:first-child,td:first-child{text-align:left}td{padding:5px 8px;text-align:right;border-bottom:1px solid #e8eaf3}
tr:nth-child(even) td{background:#f8f9fd}.pos{color:#1f8a5b;font-weight:600}.neg{color:#d64550;font-weight:600}
.fl{padding:10px 14px;border-radius:8px;margin:8px 0;font-size:14px}.warn{background:#fff7e6;border-left:4px solid #e08a1e}
.info{background:#eaf1fb;border-left:4px solid #1f3a93}.ok{background:#e8f6ee;border-left:4px solid #2e9e6b}
.small{font-size:12px;color:#6b7090}.scroll{overflow-x:auto}
.sl{display:grid;grid-template-columns:90px 1fr 70px 110px;gap:8px;align-items:center;margin:6px 0;font-size:13px}.sl input{width:100%}
.big{font-size:26px;font-weight:700}
@media print{body{background:#fff;-webkit-print-color-adjust:exact;print-color-adjust:exact}.card{box-shadow:none;border:1px solid #e1e4ef;break-inside:avoid}}
@page{size:A4;margin:12mm}
"""


def pc(v, d=0, sign=False):
    return "–" if v is None or (isinstance(v, float) and np.isnan(v)) else (f"{v * 100:+.{d}f}%" if sign else f"{v * 100:.{d}f}%")


def col(v, d=1):
    return f"<span class='{'pos' if v > 0 else 'neg' if v < 0 else ''}'>{pc(v, d, True)}</span>"


def tbl(h, rows):
    return ("<div class='scroll'><table><tr>" + "".join(f"<th>{x}</th>" for x in h) + "</tr>" +
            "".join("<tr>" + "".join(f"<td>{x}</td>" for x in r) + "</tr>" for r in rows) + "</table></div>")


def build_html(c, ch, demo):
    pos, base, total = c["pos"].sort_values("value", ascending=False), c["base"], c["total"]
    m = c["mc"]
    pnl_ok = pos["pnl"].notna().all()
    cost = float((pos["value"] - pos["pnl"]).sum()) if pnl_ok else np.nan
    S = [f"<h1>Portfólió kockázati dashboard{' – DEMO ADAT' if demo else ''}</h1>"
         f"<div class='sub'>Adat: {c['last_date']:%Y-%m-%d} | {len(pos)} pozíció | alap-deviza: {base} | a múltbeli kockázat a MAI súlyokkal számolva</div>"]
    cards = [(f"{total:,.0f} {base}", "Portfólió értéke"),
             (pc(pos["pnl"].sum() / cost, 1, True) if pnl_ok else "–", "Összes P&L (vételi áron)"),
             (pc(c["vol"]), "Éves volatilitás"), (pc(c["maxdd"]), "Max. esés (múltban)"),
             (pc(c["var1"], 1), "1 napi VaR (95%)"), (pc(c["var21"], 1), "21 napi VaR (95%)"),
             (f"{c['beta_p']:.2f}", "Béta a piachoz (SPY)"), (f"{c['effn']:.1f}", "Effektív pozíciószám")]
    S.append("<div class='cards'>" + "".join(f"<div class='k'><b>{a}</b><span>{b}</span></div>" for a, b in cards) + "</div>")
    S.append("<h2>Mire figyelj?</h2>" + "".join(f"<div class='fl {k}'>{t}</div>" for k, t in flags(c)))
    S.append(f"<h2>Pozíciók</h2><div class='card'>" + tbl(
        ["Ticker", f"Érték ({base})", "Súly", "P&L %", f"P&L ({base})", "Éves vol.", "Béta", "Kockázati hozzájárulás"],
        [[f"<b>{t}</b>", f"{r['value']:,.0f}", pc(r["weight"]), col(r["pnl_pct"]) if not np.isnan(r["pnl_pct"]) else "–",
          f"{r['pnl']:+,.0f}" if not np.isnan(r["pnl"]) else "–", pc(c["sig"][t]), f"{c['beta_i'][t]:.2f}", pc(c["rc"][t])]
         for t, r in pos.iterrows()]) +
        "<div class='small'>A P&L a vételi ár és a mai ár különbsége a ticker saját devizájában, a mai árfolyamon átváltva (a vételkori árfolyamhatás nélkül).</div></div>")
    S.append(f"<div class='grid2'><div class='card'><img src='data:image/png;base64,{ch['alloc']}'></div>"
             f"<div class='card'><img src='data:image/png;base64,{ch['rc']}'></div></div>")
    S.append(f"<h2>Teljesítmény és esések (múltbeli, a mai súlyokkal)</h2><div class='grid2'><div class='card'><img src='data:image/png;base64,{ch['eq']}'></div>"
             f"<div class='card'><img src='data:image/png;base64,{ch['dd']}'></div></div>")
    if "corr" in ch:
        S.append(f"<div class='card'><img src='data:image/png;base64,{ch['corr']}' style='max-width:520px'><div class='small'>"
                 f"Átlagos páronkénti korreláció: {c['avgcorr']:.2f} | diverzifikációs hányados: {c['divr']:.2f} (1 = nincs diverzifikációs előny, magasabb = jobb)</div></div>")

    S.append("<h2>Stressz-tesztek</h2><div class='card'><b>Piaci sokk (béta alapján)</b>" +
             tbl(["Ha a piac (SPY)…", "A portfólió becsült változása", f"≈ {base}"],
                 [[f"{s:+.0%}", col(v, 1), f"{v * total:+,.0f}"] for s, v in c["shocks"].items()]) +
             "<div class='small'>Lineáris közelítés: a valóságban válsághelyzetben a korrelációk nőnek, így a veszteség nagyobb lehet.</div>")
    if c["events"]:
        S.append("<br><b>Történelmi időszakok a mai súlyokkal</b>" + tbl(
            ["Időszak", "Portfólió hozama", "Pozíciók adata"],
            [[e["name"], col(e["ret"], 1), f"{e['n']}/{e['of']}"] for e in c["events"]]))
    w21 = c["worst21"]
    S.append(f"<br><b>Legrosszabb 21 napos ablak a mintában:</b> {w21['start']:%Y-%m-%d} → {w21['end']:%Y-%m-%d}: {col(w21['ret'], 1)}</div>")

    t = m["term"]
    S.append("<h2>Monte Carlo – a következő 12 hónap</h2><div class='card'>"
             f"<img src='data:image/png;base64,{ch['mc']}'>" +
             tbl(["", "Rossz eset (5.)", "Alsó negyed (25.)", "Medián", "Felső negyed (75.)", "Jó eset (95.)"],
                 [["Hozam"] + [col(np.percentile(t, p), 0) for p in (5, 25, 50, 75, 95)],
                  [f"Érték ({base})"] + [f"{total * (1 + np.percentile(t, p)):,.0f}" for p in (5, 25, 50, 75, 95)]]) +
             f"<div class='small'>Esély a veszteségre: <b>{np.mean(t < 0):.0%}</b> | 20%-nál nagyobb veszteségre: <b>{np.mean(t < -0.2):.0%}</b> | "
             f"medián max. esés menet közben: <b>{pc(np.median(m['mdd']))}</b>. A történeti hozamokból újramintázva, a drift visszafogott "
             "(a múltbeli átlaghozamot nem vetíti előre).</div></div>")

    data = [{"t": tk, "v": float(r["value"]), "b": float(c["beta_i"][tk])} for tk, r in pos.iterrows()]
    S.append("<h2>Mi lenne, ha…? (interaktív)</h2><div class='card'>"
             "<div class='sl'><b>Piac (SPY)</b><input type='range' id='mk' min='-50' max='30' value='0'><output id='mko'></output><span class='small'>a béta alapján</span></div>"
             "<div id='sls'></div><hr style='border:0;border-top:1px solid #e8eaf3'>"
             f"<div>Portfólió változása: <span class='big' id='tot'></span> <span id='totp'></span></div>"
             "<div class='small'>Húzd a piaci csúszkát, és a pozíciók a bétájuk szerint mozdulnak. Utána pozíciónként felülírhatod (pl. egy cégre jó vagy rossz hír).</div></div>")
    S.append("<div class='fl info' style='margin-top:30px'><b>Fontos:</b> ez nem befektetési tanács. A kockázati mutatók a múltbeli adatokra épülnek (VaR = a 95%-os "
             "esetben ennél nem rosszabb a veszteség, a maradék 5%-ban viszont igen), és válság idején a valós veszteség nagyobb lehet. "
             "Az adatokat a Yahoo Finance adja, késhet vagy hibás lehet.</div>")
    js = ("var D=" + json.dumps(data) + ",BASE=" + json.dumps(base) + """,T=D.reduce(function(a,x){return a+x.v},0);
var box=document.getElementById('sls'),mk=document.getElementById('mk');
D.forEach(function(x,i){var d=document.createElement('div');d.className='sl';
 d.innerHTML='<b>'+x.t+'</b><input type="range" min="-95" max="150" value="0" id="s'+i+'"><output id="o'+i+'"></output><span class="small" id="v'+i+'"></span>';box.appendChild(d);
 d.querySelector('input').addEventListener('input',up)});
function fmt(n){return Math.round(n).toLocaleString('hu-HU')}
function up(){var s=0;D.forEach(function(x,i){var p=+document.getElementById('s'+i).value;document.getElementById('o'+i).textContent=(p>0?'+':'')+p+'%';
 var ch=x.v*p/100;s+=ch;document.getElementById('v'+i).textContent=(ch>=0?'+':'')+fmt(ch)+' '+BASE});
 var e=document.getElementById('tot');e.textContent=(s>=0?'+':'')+fmt(s)+' '+BASE;e.style.color=s>=0?'#1f8a5b':'#d64550';
 var pp=s/T*100;document.getElementById('totp').textContent='('+(pp>=0?'+':'')+pp.toFixed(1)+'%)';}
mk.addEventListener('input',function(){var m=+mk.value;document.getElementById('mko').textContent=(m>0?'+':'')+m+'%';
 D.forEach(function(x,i){var v=Math.max(-95,Math.min(150,Math.round(x.b*m)));document.getElementById('s'+i).value=v});up()});
document.getElementById('mko').textContent='0%';up();""")
    return (f"<!doctype html><html lang='hu'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>Portfólió dashboard</title><style>{CSS}</style></head><body><div class='wrap'>{''.join(S)}</div><script>{js}</script></body></html>")


# =============================================================================
# MAIN
# =============================================================================
def main():
    ap = argparse.ArgumentParser(description="Portfólió kockázati dashboard")
    ap.add_argument("--file", default="portfolio.csv")
    ap.add_argument("--init", action="store_true", help="minta portfolio.csv létrehozása")
    ap.add_argument("--base", default="USD", help="alap-deviza: USD, HUF, EUR…")
    ap.add_argument("--years", type=int, default=5)
    ap.add_argument("--paths", type=int, default=3000)
    ap.add_argument("--prior-return", type=float, default=0.07, help="feltételezett éves hozam a Monte Carlóban")
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--no-open", action="store_true")
    ap.add_argument("--out", default="portfolio_dashboard.html")
    a = ap.parse_args()
    a.base = a.base.upper()

    if a.init:
        if os.path.exists(a.file):
            raise SystemExit(f"A(z) {a.file} már létezik, nem írom felül.")
        open(a.file, "w", encoding="utf-8").write(SAMPLE)
        print(f"Létrehoztam a(z) {a.file} fájlt. Írd át a saját pozícióidra, majd futtasd újra a scriptet.")
        return

    port = load_portfolio(a.file) if not a.demo else load_portfolio_demo()
    fxs = fx_symbols(port, a.base)
    print(f"[1/4] Adatok letöltése ({'DEMO' if a.demo else 'yfinance'}): {', '.join(port.index)}")
    P = demo_prices(port, fxs) if a.demo else fetch_prices(list(port.index), fxs, a.years)
    for cur, sym in fxs.items():
        if sym not in P.columns:
            raise SystemExit(f"Nem találom az árfolyamot: {sym}. Ellenőrizd a 'currency' oszlopot és a --base értéket.")
    print("[2/4] Kockázatelemzés...")
    c = analyze(port, P, fxs, a.base, a)
    print("[3/4] Ábrák és dashboard...")
    ch = charts(c)
    open(a.out, "w", encoding="utf-8").write(build_html(c, ch, a.demo))
    p = c["pos"]
    print("\n" + "=" * 66 + f"\n PORTFÓLIÓ: {c['total']:,.0f} {a.base}  |  vol {c['vol']:.0%}  |  béta {c['beta_p']:.2f}  |  max esés {c['maxdd']:.0%}\n" + "=" * 66)
    for t, r in p.sort_values("weight", ascending=False).iterrows():
        print(f"  {t:<8}{r['weight']:>6.0%} súly   {c['rc'][t]:>6.0%} kockázat")
    print(f"\n[4/4] Dashboard: {os.path.abspath(a.out)}\nNem pénzügyi tanács.")
    if not a.no_open:
        webbrowser.open("file://" + os.path.abspath(a.out))


def load_portfolio_demo():
    d = pd.read_csv(io.StringIO(SAMPLE))
    d["cost"] = d["shares"] * d["buy_price"]
    g = d.set_index("ticker")[["shares", "currency", "buy_price"]]
    return g


if __name__ == "__main__":
    main()
