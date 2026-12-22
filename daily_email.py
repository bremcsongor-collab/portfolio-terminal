#!/usr/bin/env python3
"""
daily_email.py – professzionális napi piaci összefoglaló email grafikonokkal.

Mit tartalmaz az email?
  • Piaci összefoglaló táblázat: fő indexek (S&P 500, Nasdaq, Dow, Euro Stoxx 50,
    BUX), devizák (EUR/HUF, USD/HUF, EUR/USD), nyersanyagok (arany, olaj),
    és egy sorban a Bitcoin – nem ez a fókusz.
  • Portfólió szekció (ha van portfolio.csv): összérték, napi változás,
    legnagyobb mozgók, allokáció.
  • Grafikonok PNG-ként, az emailbe ágyazva (CID):
      1. Portfólió vs. S&P 500 – 6 hónap, 100-ra normalizálva
      2. Allokáció (fánkdiagram)
      3. Fő indexek – 1 hónap, 100-ra normalizálva
  • A nap fontos hírei megbízható RSS-forrásokból (CNBC, MarketWatch,
    Federal Reserve, EKB, Investing.com), kulcsszavak alapján rangsorolva.
    Legfeljebb 1 kriptós hír kerülhet be.
  • „Mai napra figyelj”: közelgő gyorsjelentések a portfólió papírjaira
    (ha elérhető az adat).

Használat:
  python daily_email.py                 # email küldése SMTP-n (env változókból)
  python daily_email.py --dry-run       # nem küld: email.html + PNG-k az out/ mappába
  python daily_email.py --demo --dry-run  # szintetikus adatokkal, hálózat nélkül

Környezeti változók (GitHub Secrets / helyi env):
  SMTP_HOST, SMTP_PORT (alap: 587), SMTP_USER, SMTP_PASSWORD, EMAIL_TO,
  EMAIL_FROM (opcionális), BASE_CCY (opcionális, alap: HUF)

Adatvédelem: CI-ban a program NEM írja ki a pozíciókat/értékeket a naplóba,
csak általános állapotüzeneteket. A portfólióadatok kizárólag az emailben
szerepelnek, amit csak a címzett kap meg.

FIGYELEM: nem pénzügyi tanács. Az adatok tájékoztató jellegűek.
"""
import argparse
import csv
import html as html_lib
import io
import os
import re
import smtplib
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formataddr

import numpy as np
import pandas as pd

# ---------------------------------------------------------------------------
# Beállítások
# ---------------------------------------------------------------------------
INDICES = [
    ("^GSPC", "S&P 500"),
    ("^IXIC", "Nasdaq Composite"),
    ("^DJI", "Dow Jones"),
    ("^STOXX50E", "Euro Stoxx 50"),
    ("^BUX", "BUX"),
]
FX = [
    ("EURHUF=X", "EUR/HUF"),
    ("USDHUF=X", "USD/HUF"),
    ("EURUSD=X", "EUR/USD"),
]
COMMODITIES = [
    ("GC=F", "Arany (USD/uncia)"),
    ("CL=F", "WTI olaj (USD/hordó)"),
]
CRYPTO = [("BTC-USD", "Bitcoin (USD)")]

# Ellenőrzött RSS-források (2026-12-22-én lekérdezve, XML-t adnak vissza).
NEWS_FEEDS = [
    ("CNBC", "https://www.cnbc.com/id/100003114/device/rss/rss.html"),
    ("CNBC Finance", "https://www.cnbc.com/id/10000664/device/rss/rss.html"),
    ("CNBC Economy", "https://www.cnbc.com/id/20910258/device/rss/rss.html"),
    ("CNBC Europe", "https://www.cnbc.com/id/19794221/device/rss/rss.html"),
    ("MarketWatch", "https://feeds.marketwatch.com/marketwatch/topstories/"),
    ("MarketWatch", "https://feeds.marketwatch.com/marketwatch/marketpulse/"),
    ("Federal Reserve", "https://www.federalreserve.gov/feeds/press_all.xml"),
    ("EKB", "https://www.ecb.europa.eu/rss/press.html"),
    ("Investing.com", "https://www.investing.com/rss/news.rss"),
]

# Kulcsszavak és súlyok a hírek rangsorolásához (angol + magyar).
KEYWORD_WEIGHTS = {
    "federal reserve": 6, "fed ": 5, "powell": 5, "ecb": 6, "european central bank": 6,
    "lagarde": 4, "mnb": 6, "magyar nemzeti bank": 6, "jegybank": 5,
    "inflation": 6, "infláció": 6, "cpi": 5, "pce": 5, "interest rate": 6,
    "kamat": 5, "rate cut": 6, "rate hike": 6, "gdp": 5, "recession": 5,
    "earnings": 5, "gyorsjelentés": 5, "guidance": 3, "jobs report": 5,
    "unemployment": 4, "munkanélküliség": 4, "oil": 3, "olaj": 3, "opec": 4,
    "tariff": 4, "vám": 4, "hungary": 6, "hungarian": 6, "magyar": 4,
    "forint": 6, "bux": 4, "otp": 4, "mol ": 3, "richter": 3,
    "stock market": 3, "wall street": 3, "s&p 500": 3, "nasdaq": 3,
    "treasury": 3, "bond yield": 4, "állampapír": 3, "election": 3,
    "war": 3, "háború": 3, "sanction": 3, "szankció": 3,
}
CRYPTO_WORDS = ("bitcoin", "crypto", "ethereum", "btc", "kriptó", "kripto")

NAVY = "#14213d"
TEAL = "#0f6b6e"
GREY = "#6b7280"
GREEN = "#1a7f4b"
RED = "#c0392b"
LIGHT_BG = "#f4f6f9"
CHART_COLORS = ["#14213d", "#0f6b6e", "#c98a2d", "#7a5ea8", "#c0392b",
                "#2e86ab", "#5b8e7d", "#bc4b51", "#4a4e69", "#9a8c98"]


# ---------------------------------------------------------------------------
# Portfólió beolvasása (toleráns CSV-olvasó)
# ---------------------------------------------------------------------------
def load_portfolio(path):
    """portfolio.csv -> lista dict-ekből: ticker, shares, buy_price, currency."""
    if not os.path.exists(path):
        return []
    aliases = {
        "ticker": ("ticker", "symbol", "szimbólum", "papír"),
        "shares": ("shares", "quantity", "darab", "db", "mennyiség"),
        "buy_price": ("buy_price", "avg_price", "average_price", "vételi ár", "veteli ar"),
        "currency": ("currency", "deviza", "ccy"),
    }
    positions = []
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        if not reader.fieldnames:
            return []
        colmap = {}
        lowered = {str(f).strip().lower(): f for f in reader.fieldnames}
        for key, names in aliases.items():
            for name in names:
                if name in lowered:
                    colmap[key] = lowered[name]
                    break
        if "ticker" not in colmap or "shares" not in colmap:
            return []
        for row in reader:
            try:
                ticker = str(row[colmap["ticker"]]).strip().upper()
                shares = float(str(row[colmap["shares"]]).replace(",", ".").strip())
            except (TypeError, ValueError):
                continue
            if not ticker or shares <= 0:
                continue
            buy_price = None
            if "buy_price" in colmap:
                try:
                    buy_price = float(str(row[colmap["buy_price"]]).replace(",", ".").strip())
                except (TypeError, ValueError):
                    buy_price = None
            currency = "USD"
            if "currency" in colmap and row.get(colmap["currency"]):
                currency = str(row[colmap["currency"]]).strip().upper() or "USD"
            positions.append({
                "ticker": ticker, "shares": shares,
                "buy_price": buy_price, "currency": currency,
            })
    return positions


def demo_portfolio():
    return [
        {"ticker": "AAPL", "shares": 12, "buy_price": 180.0, "currency": "USD"},
        {"ticker": "MSFT", "shares": 6, "buy_price": 350.0, "currency": "USD"},
        {"ticker": "NVDA", "shares": 15, "buy_price": 95.0, "currency": "USD"},
        {"ticker": "OTP.BD", "shares": 40, "buy_price": 16500.0, "currency": "HUF"},
        {"ticker": "VWCE.DE", "shares": 25, "buy_price": 105.0, "currency": "EUR"},
    ]


# ---------------------------------------------------------------------------
# Árfolyamadatok (yfinance, újrapróbálkozással)
# ---------------------------------------------------------------------------
def fetch_prices(symbols, attempts=3):
    """Záróárak DataFrame-je. Átmeneti Yahoo-hibákra újrapróbálkozik."""
    import yfinance as yf

    symbols = list(dict.fromkeys(symbols))
    last_error = None
    for attempt in range(1, attempts + 1):
        try:
            raw = yf.download(
                symbols, period="1y", auto_adjust=True, progress=False,
                group_by="column", threads=False,
            )
            if raw is None or len(raw) == 0:
                raise ValueError("üres válasz")
            if isinstance(raw.columns, pd.MultiIndex):
                close = raw["Close"]
            else:
                close = raw[["Close"]].rename(columns={"Close": symbols[0]})
            close = close.dropna(axis=1, how="all").ffill(limit=5)
            if len(close.columns) == 0:
                raise ValueError("nincs érvényes oszlop")
            # Ha a szimbólumok több mint fele hiányzik, valószínűleg átmeneti hiba.
            if len(close.columns) < max(1, len(symbols) // 2) and attempt < attempts:
                raise ValueError("túl sok hiányzó szimbólum")
            return close
        except Exception as exc:  # hálózati / Yahoo átmeneti hiba
            last_error = exc
            if attempt < attempts:
                wait = 20 * attempt
                print(f"Adatlekérés nem sikerült ({attempt}. próbálkozás), "
                      f"újrapróbálkozás {wait} mp múlva…")
                time.sleep(wait)
    raise RuntimeError(f"Nem sikerült árfolyamadatokat letölteni: {last_error}")


def demo_prices(symbols, n=260, seed=7):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(end=pd.Timestamp.today().normalize(), periods=n)
    market = rng.normal(0.0004, 0.009, n)
    cols = {}
    base_levels = {"EURHUF=X": 395, "USDHUF=X": 365, "EURUSD=X": 1.08,
                   "GC=F": 2600, "CL=F": 72, "BTC-USD": 95000,
                   "^GSPC": 5900, "^IXIC": 19000, "^DJI": 44000,
                   "^STOXX50E": 4900, "^BUX": 80000, "OTP.BD": 19000}
    for sym in symbols:
        level = base_levels.get(sym, float(rng.uniform(80, 420)))
        beta = rng.uniform(0.3, 1.4)
        vol = 0.003 if sym.endswith("=X") else rng.uniform(0.008, 0.018)
        rets = beta * market + rng.normal(0.0002, vol, n)
        cols[sym] = level * np.exp(np.cumsum(rets - rets.mean() + 0.0003))
    return pd.DataFrame(cols, index=idx)


def pct_change(series, periods):
    s = series.dropna()
    if len(s) <= periods:
        return None
    return float(s.iloc[-1] / s.iloc[-1 - periods] - 1) * 100


def ytd_change(series):
    s = series.dropna()
    if len(s) == 0:
        return None
    year_start = pd.Timestamp(year=s.index[-1].year, month=1, day=1)
    this_year = s[s.index >= year_start]
    before = s[s.index < year_start]
    if len(this_year) == 0:
        return None
    base = before.iloc[-1] if len(before) else this_year.iloc[0]
    if base == 0:
        return None
    return float(s.iloc[-1] / base - 1) * 100


def series_stats(prices, symbol):
    if symbol not in prices.columns:
        return None
    s = prices[symbol].dropna()
    if len(s) == 0:
        return None
    return {
        "last": float(s.iloc[-1]),
        "d1": pct_change(s, 1),
        "w1": pct_change(s, 5),
        "ytd": ytd_change(s),
    }


# ---------------------------------------------------------------------------
# Portfólió értékelése
# ---------------------------------------------------------------------------
def fx_symbol(currency, base):
    return None if currency == base else f"{currency}{base}=X"


def portfolio_valuation(positions, prices, base):
    """Visszaad: (érték-idősor, pozíciónkénti részletek lista)."""
    value_series = None
    details = []
    for pos in positions:
        ticker = pos["ticker"]
        if ticker not in prices.columns:
            continue
        price = prices[ticker].ffill()
        fx_sym = fx_symbol(pos["currency"], base)
        if fx_sym and fx_sym in prices.columns:
            fx = prices[fx_sym].reindex(price.index).ffill()
            price_base = price * fx
        elif fx_sym:
            continue  # nincs árfolyam az átváltáshoz
        else:
            price_base = price
        series = price_base * pos["shares"]
        value_series = series if value_series is None else value_series.add(series, fill_value=0)
        last_price = float(price.dropna().iloc[-1])
        details.append({
            **pos,
            "price": last_price,
            "value": float(series.dropna().iloc[-1]),
            "d1": pct_change(price, 1),
            "pnl_pct": (last_price / pos["buy_price"] - 1) * 100 if pos["buy_price"] else None,
        })
    total = sum(d["value"] for d in details)
    for d in details:
        d["weight"] = d["value"] / total * 100 if total else 0.0
    return value_series, details


# ---------------------------------------------------------------------------
# Grafikonok (matplotlib, letisztult professzionális stílus)
# ---------------------------------------------------------------------------
def _style_ax(ax, title):
    ax.set_title(title, fontsize=12, color=NAVY, weight="bold", loc="left", pad=12)
    ax.grid(True, axis="y", color="#e5e7eb", linewidth=0.7)
    ax.set_axisbelow(True)
    for spine in ("top", "right", "left"):
        ax.spines[spine].set_visible(False)
    ax.spines["bottom"].set_color("#d1d5db")
    ax.tick_params(colors=GREY, labelsize=9)


def _fig_to_png(fig):
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight", facecolor="white")
    import matplotlib.pyplot as plt
    plt.close(fig)
    return buf.getvalue()


def chart_portfolio_vs_sp500(value_series, prices):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(8, 3.4))
    cutoff = value_series.index[-1] - pd.Timedelta(days=182)
    port = value_series[value_series.index >= cutoff].dropna()
    if len(port) > 1:
        ax.plot(port.index, port / port.iloc[0] * 100, color=NAVY, linewidth=2.2,
                label="Portfólió")
    if "^GSPC" in prices.columns:
        sp = prices["^GSPC"].dropna()
        sp = sp[sp.index >= cutoff]
        if len(sp) > 1:
            ax.plot(sp.index, sp / sp.iloc[0] * 100, color=TEAL, linewidth=1.8,
                    linestyle="--", label="S&P 500")
    ax.axhline(100, color="#d1d5db", linewidth=0.9)
    _style_ax(ax, "Portfólió vs. S&P 500 – 6 hónap (indulás = 100)")
    ax.legend(frameon=False, fontsize=9, loc="upper left")
    fig.autofmt_xdate(rotation=0)
    return _fig_to_png(fig)


def chart_allocation(details):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(4.6, 3.4))
    labels = [d["ticker"] for d in details]
    weights = [d["weight"] for d in details]
    colors = [CHART_COLORS[i % len(CHART_COLORS)] for i in range(len(details))]
    wedges, _ = ax.pie(
        weights, colors=colors, startangle=90, counterclock=False,
        wedgeprops={"width": 0.42, "edgecolor": "white", "linewidth": 1.5},
    )
    ax.legend(
        wedges,
        [f"{t} – {w:.1f}%" for t, w in zip(labels, weights)],
        loc="center left", bbox_to_anchor=(0.92, 0.5), frameon=False, fontsize=9,
    )
    ax.set_title("Allokáció", fontsize=12, color=NAVY, weight="bold", loc="left")
    return _fig_to_png(fig)


def chart_indices(prices):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(8, 3.4))
    shown = [("^GSPC", "S&P 500"), ("^IXIC", "Nasdaq"), ("^STOXX50E", "Euro Stoxx 50"),
             ("^BUX", "BUX")]
    for i, (sym, name) in enumerate(shown):
        if sym not in prices.columns:
            continue
        s = prices[sym].dropna().tail(22)  # kb. 1 hónap kereskedési nap
        if len(s) > 1:
            ax.plot(s.index, s / s.iloc[0] * 100,
                    color=CHART_COLORS[i % len(CHART_COLORS)], linewidth=1.9, label=name)
    ax.axhline(100, color="#d1d5db", linewidth=0.9)
    _style_ax(ax, "Fő indexek – 1 hónap (indulás = 100)")
    ax.legend(frameon=False, fontsize=9, ncol=4, loc="upper left")
    fig.autofmt_xdate(rotation=0)
    return _fig_to_png(fig)


# ---------------------------------------------------------------------------
# Hírek RSS-ből
# ---------------------------------------------------------------------------
def _clean_text(text, limit=220):
    if not text:
        return ""
    text = re.sub(r"<[^>]+>", " ", text)
    text = html_lib.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit].rstrip() + ("…" if len(text) > limit else "")


def _parse_pubdate(text):
    if not text:
        return None
    for fmt in ("%a, %d %b %Y %H:%M:%S %z", "%a, %d %b %Y %H:%M:%S %Z",
                "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%SZ"):
        try:
            dt = datetime.strptime(text.strip(), fmt)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def fetch_news(limit=8):
    """Fontos napi hírek: dedupe + kulcsszavas rangsor, max. 1 kriptós hír."""
    items = []
    seen = set()
    cutoff = datetime.now(timezone.utc) - timedelta(hours=36)
    for source, url in NEWS_FEEDS:
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": "Mozilla/5.0 (daily-email; RSS reader)"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                root = ET.fromstring(resp.read())
        except Exception:
            continue  # egy forrás kiesése ne vigye el az egészet
        for item in root.iter("item"):
            title = _clean_text(item.findtext("title"), 300)
            link = (item.findtext("link") or "").strip()
            if not title or not link:
                continue
            key = re.sub(r"[^a-z0-9]+", "", title.lower())[:80]
            if key in seen:
                continue
            seen.add(key)
            published = _parse_pubdate(item.findtext("pubDate"))
            if published and published < cutoff:
                continue
            snippet = _clean_text(item.findtext("description"))
            haystack = f"{title} {snippet}".lower()
            score = sum(w for kw, w in KEYWORD_WEIGHTS.items() if kw in haystack)
            if published:  # frissebb hír előrébb
                age_h = (datetime.now(timezone.utc) - published).total_seconds() / 3600
                score += max(0.0, 6 - age_h / 6)
            items.append({
                "source": source, "title": title, "link": link,
                "snippet": snippet, "score": score,
                "crypto": any(w in haystack for w in CRYPTO_WORDS),
            })
    items.sort(key=lambda x: x["score"], reverse=True)
    selected, crypto_count = [], 0
    for item in items:
        if item["crypto"]:
            if crypto_count >= 1:
                continue
            crypto_count += 1
        selected.append(item)
        if len(selected) >= limit:
            break
    return selected


# ---------------------------------------------------------------------------
# Közelgő gyorsjelentések
# ---------------------------------------------------------------------------
def fetch_earnings(tickers, days=14):
    """[(ticker, dátum)] a következő `days` napra; hiba esetén üres lista."""
    try:
        import yfinance as yf
    except Exception:
        return []
    today = datetime.now(timezone.utc).date()
    upcoming = []
    for ticker in tickers:
        try:
            cal = yf.Ticker(ticker).calendar
            dates = []
            if isinstance(cal, dict):
                raw = cal.get("Earnings Date") or cal.get("EarningsDate") or []
                dates = raw if isinstance(raw, (list, tuple)) else [raw]
            for d in dates:
                d = pd.Timestamp(d).date()
                if today <= d <= today + timedelta(days=days):
                    upcoming.append((ticker, d))
                    break
        except Exception:
            continue
    return sorted(upcoming, key=lambda x: x[1])


# ---------------------------------------------------------------------------
# HTML email összeállítása
# ---------------------------------------------------------------------------
def fmt_num(value, decimals=2):
    if value is None:
        return "–"
    text = f"{value:,.{decimals}f}"
    # Magyar formátum: szóköz ezres elválasztó, vessző tizedesjel.
    return text.replace(",", " ").replace(".", ",")


def fmt_pct(value):
    if value is None:
        return '<span style="color:#6b7280">–</span>'
    color = GREEN if value > 0 else RED if value < 0 else GREY
    sign = "+" if value > 0 else ""
    return f'<span style="color:{color};font-weight:600">{sign}{fmt_num(value)}%</span>'


def market_table(title, rows):
    """rows: [(név, stats dict)]"""
    body = ""
    for name, st in rows:
        if st is None:
            body += (f'<tr><td style="padding:7px 10px">{name}</td>'
                     f'<td colspan="4" style="padding:7px 10px;color:#6b7280">nincs adat</td></tr>')
            continue
        decimals = 4 if st["last"] < 10 else 2
        body += (
            f'<tr style="border-top:1px solid #e5e7eb">'
            f'<td style="padding:7px 10px;font-weight:600;color:{NAVY}">{name}</td>'
            f'<td style="padding:7px 10px;text-align:right">{fmt_num(st["last"], decimals)}</td>'
            f'<td style="padding:7px 10px;text-align:right">{fmt_pct(st["d1"])}</td>'
            f'<td style="padding:7px 10px;text-align:right">{fmt_pct(st["w1"])}</td>'
            f'<td style="padding:7px 10px;text-align:right">{fmt_pct(st["ytd"])}</td></tr>'
        )
    return f"""
    <h3 style="color:{NAVY};font-size:15px;margin:22px 0 8px">{title}</h3>
    <table width="100%" cellpadding="0" cellspacing="0"
           style="border-collapse:collapse;font-size:13px;background:#ffffff;
                  border:1px solid #e5e7eb;border-radius:8px">
      <tr style="background:{LIGHT_BG};color:{GREY};font-size:11px;text-transform:uppercase">
        <th style="padding:7px 10px;text-align:left">Eszköz</th>
        <th style="padding:7px 10px;text-align:right">Utolsó</th>
        <th style="padding:7px 10px;text-align:right">1 nap</th>
        <th style="padding:7px 10px;text-align:right">1 hét</th>
        <th style="padding:7px 10px;text-align:right">Év eleje óta</th>
      </tr>{body}
    </table>"""


def build_html(prices, positions, details, value_series, news, earnings, base, demo):
    today = datetime.now()
    weekdays = ["hétfő", "kedd", "szerda", "csütörtök", "péntek", "szombat", "vasárnap"]
    months = ["január", "február", "március", "április", "május", "június", "július",
              "augusztus", "szeptember", "október", "november", "december"]
    date_str = (f"{today.year}. {months[today.month - 1]} {today.day}. "
                f"({weekdays[today.weekday()]})")

    sections = []
    sections.append(market_table(
        "Piaci összefoglaló – indexek",
        [(name, series_stats(prices, sym)) for sym, name in INDICES]))
    sections.append(market_table(
        "Devizák és nyersanyagok",
        [(name, series_stats(prices, sym)) for sym, name in FX + COMMODITIES + CRYPTO]))

    chart_imgs = []
    if details and value_series is not None:
        total = sum(d["value"] for d in details)
        day_change = pct_change(value_series, 1)
        movers = sorted([d for d in details if d["d1"] is not None],
                        key=lambda d: abs(d["d1"]), reverse=True)[:3]
        mover_rows = "".join(
            f'<tr style="border-top:1px solid #e5e7eb">'
            f'<td style="padding:7px 10px;font-weight:600;color:{NAVY}">{d["ticker"]}</td>'
            f'<td style="padding:7px 10px;text-align:right">{fmt_pct(d["d1"])}</td>'
            f'<td style="padding:7px 10px;text-align:right">{fmt_num(d["weight"], 1)}%</td>'
            f'<td style="padding:7px 10px;text-align:right">{fmt_pct(d["pnl_pct"])}</td></tr>'
            for d in movers)
        sections.append(f"""
    <h3 style="color:{NAVY};font-size:15px;margin:22px 0 8px">Portfólió</h3>
    <div style="background:{LIGHT_BG};border-radius:8px;padding:14px 16px;font-size:14px">
      Összérték: <strong style="color:{NAVY}">{fmt_num(total, 0)} {base}</strong>
      &nbsp;·&nbsp; Napi változás: {fmt_pct(day_change)}
      &nbsp;·&nbsp; Pozíciók: {len(details)}
    </div>
    <table width="100%" cellpadding="0" cellspacing="0"
           style="border-collapse:collapse;font-size:13px;background:#ffffff;
                  border:1px solid #e5e7eb;border-radius:8px;margin-top:10px">
      <tr style="background:{LIGHT_BG};color:{GREY};font-size:11px;text-transform:uppercase">
        <th style="padding:7px 10px;text-align:left">Legnagyobb mozgók</th>
        <th style="padding:7px 10px;text-align:right">Ma</th>
        <th style="padding:7px 10px;text-align:right">Súly</th>
        <th style="padding:7px 10px;text-align:right">P&amp;L vételtől</th>
      </tr>{mover_rows}
    </table>
    <p style="margin:16px 0 4px"><img src="cid:chart_portfolio" width="100%"
       style="max-width:640px;border:1px solid #e5e7eb;border-radius:8px"
       alt="Portfólió vs. S&P 500 grafikon"></p>
    <p style="margin:10px 0 4px;text-align:center"><img src="cid:chart_allocation"
       style="max-width:520px;width:100%;border:1px solid #e5e7eb;border-radius:8px"
       alt="Allokáció grafikon"></p>""")
        chart_imgs += ["chart_portfolio", "chart_allocation"]

    sections.append(f"""
    <p style="margin:18px 0 4px"><img src="cid:chart_indices" width="100%"
       style="max-width:640px;border:1px solid #e5e7eb;border-radius:8px"
       alt="Fő indexek grafikon"></p>""")
    chart_imgs.append("chart_indices")

    if news:
        items = ""
        for n in news:
            snippet = (f'<div style="color:{GREY};font-size:12px;margin-top:2px">'
                       f'{html_lib.escape(n["snippet"])}</div>') if n["snippet"] else ""
            items += f"""
      <li style="margin-bottom:12px">
        <span style="color:{TEAL};font-size:11px;font-weight:700;
                     text-transform:uppercase">{html_lib.escape(n["source"])}</span><br>
        <a href="{html_lib.escape(n["link"], quote=True)}"
           style="color:{NAVY};font-size:14px;font-weight:600;text-decoration:none">
           {html_lib.escape(n["title"])}</a>{snippet}
      </li>"""
        sections.append(f"""
    <h3 style="color:{NAVY};font-size:15px;margin:22px 0 8px">A nap fontos hírei</h3>
    <ul style="padding-left:18px;margin:0">{items}</ul>""")
    elif demo:
        sections.append(f"""
    <h3 style="color:{NAVY};font-size:15px;margin:22px 0 8px">A nap fontos hírei</h3>
    <p style="color:{GREY};font-size:13px">Demo módban a hírek kihagyva – éles
    futásban itt a CNBC, MarketWatch, Fed, EKB és Investing.com legfontosabb
    hírei szerepelnek.</p>""")

    if earnings:
        rows = "".join(
            f'<li style="margin-bottom:6px"><strong style="color:{NAVY}">{t}</strong>'
            f' – gyorsjelentés: {d.strftime("%Y. %m. %d.")}</li>'
            for t, d in earnings)
        sections.append(f"""
    <h3 style="color:{NAVY};font-size:15px;margin:22px 0 8px">Mai napra figyelj</h3>
    <ul style="padding-left:18px;margin:0;font-size:13px">{rows}</ul>""")

    demo_badge = ('<div style="background:#fef3c7;color:#92400e;padding:8px 12px;'
                  'border-radius:6px;font-size:12px;margin-bottom:14px">'
                  'DEMO – szintetikus adatok, nem valós piaci értékek.</div>') if demo else ""

    html = f"""<!DOCTYPE html>
<html lang="hu"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"></head>
<body style="margin:0;background:{LIGHT_BG};font-family:-apple-system,'Segoe UI',
             Roboto,Helvetica,Arial,sans-serif;color:#1f2937">
<div style="max-width:680px;margin:0 auto;padding:24px 16px">
  <div style="background:#ffffff;border-radius:12px;padding:26px 28px;
              border:1px solid #e5e7eb">
    <div style="border-bottom:3px solid {TEAL};padding-bottom:14px">
      <div style="font-size:22px;font-weight:800;color:{NAVY}">Napi piaci összefoglaló</div>
      <div style="color:{GREY};font-size:13px;margin-top:4px">{date_str}</div>
    </div>
    <div style="margin-top:16px">{demo_badge}</div>
    {''.join(sections)}
    <div style="border-top:1px solid #e5e7eb;margin-top:26px;padding-top:12px;
                color:{GREY};font-size:11px;line-height:1.5">
      Adatok: Yahoo Finance (yfinance), hírek: CNBC, MarketWatch, Federal Reserve,
      EKB, Investing.com RSS. A százalékok záróárak alapján számoltak.
      Ez az email tájékoztató jellegű, nem pénzügyi tanács.
    </div>
  </div>
</div>
</body></html>"""
    return html, chart_imgs


# ---------------------------------------------------------------------------
# Küldés SMTP-n
# ---------------------------------------------------------------------------
SMTP_SETUP_HU = """
HIBA: hiányoznak az SMTP beállítások, az email nem küldhető el.

Állítsd be ezeket GitHub Secrets-ként (repo → Settings → Secrets and
variables → Actions → New repository secret), vagy helyi futáshoz
környezeti változóként:

  SMTP_HOST      pl. smtp.gmail.com
  SMTP_PORT      587 (alapértelmezés, elhagyható)
  SMTP_USER      a küldő email-cím
  SMTP_PASSWORD  Gmail esetén ALKALMAZÁSJELSZÓ (App Password), nem a
                 szokásos jelszó – és soha ne oszd meg chatben!
  EMAIL_TO       a címzett email-címe
  EMAIL_FROM     opcionális feladó (alap: SMTP_USER)
""".strip()


def send_email(html, charts):
    host = os.environ.get("SMTP_HOST", "").strip()
    port = int(os.environ.get("SMTP_PORT", "587") or 587)
    user = os.environ.get("SMTP_USER", "").strip()
    password = os.environ.get("SMTP_PASSWORD", "")
    email_to = os.environ.get("EMAIL_TO", "").strip()
    email_from = os.environ.get("EMAIL_FROM", "").strip() or user
    if not (host and user and password and email_to):
        print(SMTP_SETUP_HU, file=sys.stderr)
        return 2

    today = datetime.now().strftime("%Y. %m. %d.")
    msg = EmailMessage()
    msg["Subject"] = f"Napi piaci összefoglaló – {today}"
    msg["From"] = formataddr(("Portfólió Terminál", email_from))
    msg["To"] = email_to
    msg.set_content("A napi piaci összefoglaló HTML formátumban érhető el. "
                    "Kérlek, HTML-képes levelezőben nyisd meg.")
    msg.add_alternative(html, subtype="html")
    html_part = msg.get_payload()[-1]
    for cid, png in charts.items():
        html_part.add_related(png, maintype="image", subtype="png", cid=f"<{cid}>")

    if port == 465:
        server = smtplib.SMTP_SSL(host, port, timeout=60)
    else:
        server = smtplib.SMTP(host, port, timeout=60)
        server.starttls()
    with server:
        server.login(user, password)
        server.send_message(msg)
    print("OK – napi email elküldve.")
    return 0


# ---------------------------------------------------------------------------
# Főprogram
# ---------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="Napi piaci összefoglaló email")
    ap.add_argument("--file", default="portfolio.csv", help="portfólió CSV útvonala")
    ap.add_argument("--base", default=os.environ.get("BASE_CCY", "HUF"),
                    help="bázisdeviza (alap: HUF vagy BASE_CCY env)")
    ap.add_argument("--demo", action="store_true",
                    help="szintetikus adatok, hálózat nélkül")
    ap.add_argument("--dry-run", action="store_true",
                    help="nem küld emailt: email.html + PNG-k az out mappába")
    ap.add_argument("--out-dir", default="out", help="dry-run kimeneti mappa")
    args = ap.parse_args()
    base = args.base.upper()

    positions = demo_portfolio() if args.demo else load_portfolio(args.file)
    symbols = [s for s, _ in INDICES + FX + COMMODITIES + CRYPTO]
    symbols += [p["ticker"] for p in positions]
    for p in positions:
        sym = fx_symbol(p["currency"], base)
        if sym:
            symbols.append(sym)

    print("Árfolyamadatok lekérése…")
    prices = demo_prices(symbols) if args.demo else fetch_prices(symbols)

    value_series, details = (None, [])
    if positions:
        value_series, details = portfolio_valuation(positions, prices, base)

    print("Grafikonok készítése…")
    charts = {"chart_indices": chart_indices(prices)}
    if details and value_series is not None:
        charts["chart_portfolio"] = chart_portfolio_vs_sp500(value_series, prices)
        charts["chart_allocation"] = chart_allocation(details)

    news, earnings = [], []
    if not args.demo:
        print("Hírek lekérése…")
        news = fetch_news(limit=8)
        if positions:
            earnings = fetch_earnings([p["ticker"] for p in positions])

    html, _ = build_html(prices, positions, details, value_series,
                         news, earnings, base, args.demo)

    if args.dry_run:
        os.makedirs(args.out_dir, exist_ok=True)
        with open(os.path.join(args.out_dir, "email.html"), "w", encoding="utf-8") as fh:
            fh.write(html)
        for cid, png in charts.items():
            with open(os.path.join(args.out_dir, f"{cid}.png"), "wb") as fh:
                fh.write(png)
        print(f"OK – dry-run kész: {args.out_dir}/email.html + {len(charts)} grafikon PNG.")
        return 0

    return send_email(html, charts)


if __name__ == "__main__":
    sys.exit(main())
