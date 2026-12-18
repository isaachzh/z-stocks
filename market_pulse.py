"""Public market data for the optional Pulse dashboard."""
from __future__ import annotations

import html
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from statistics import mean
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests

TTL = 60                      # seconds a price stays cached: "1 min update"
FG_TTL = 600                  # crypto Fear & Greed changes once a day
HEADERS = {"User-Agent": "Z-Stocks/1.0 (personal dashboard)"}
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/"

# What you can type -> Yahoo symbol. Anything else goes to Yahoo as typed.
ALIASES = {
    "10Y": "^TNX", "30Y": "^TYX", "5Y": "^FVX", "3M": "^IRX",
    "VIX": "^VIX", "SPX": "^GSPC", "SP500": "^GSPC", "NDX": "^NDX", "NASDAQ": "^IXIC", "DOW": "^DJI",
    "OIL": "CL=F", "WTI": "CL=F", "BRENT": "BZ=F", "GOLD": "GC=F", "SILVER": "SI=F",
    "COPPER": "HG=F", "NATGAS": "NG=F", "DXY": "DX-Y.NYB", "USDMYR": "MYR=X",
}
NAMES = {"10Y": "US 10-year yield", "30Y": "US 30-year yield", "5Y": "US 5-year yield",
         "3M": "US 3-month yield", "SPX": "S&P 500", "SP500": "S&P 500", "NDX": "Nasdaq-100",
         "NASDAQ": "Nasdaq Composite", "DOW": "Dow Jones", "OIL": "Oil (WTI)", "WTI": "Oil (WTI)",
         "BRENT": "Oil (Brent)", "GOLD": "Gold", "SILVER": "Silver", "COPPER": "Copper",
         "NATGAS": "Natural gas", "DXY": "US dollar index", "USDMYR": "USD / MYR", "VIX": "VIX"}
YIELDS = {"^TNX", "^TYX", "^FVX", "^IRX"}       # quoted in %, a move is shown in basis points
# Coins whose plain ticker is a different US listing on Yahoo (BTC and ETH are Grayscale funds).
CRYPTO = {"BTC", "ETH", "SOL", "XRP", "BNB", "DOGE", "ADA", "AVAX", "LINK", "DOT", "LTC", "TRX",
          "TON", "SUI", "SHIB", "XLM", "BCH", "HYPE"}
DEFAULT_BOARD = ["SPX", "NDX", "10Y", "OIL", "GOLD", "DXY", "BTC", "ETH", "SOL"]
MAX_BOARD = 24
TYPED = re.compile(r"[A-Z0-9^=.\-]{1,20}")


_cache: dict = {}             # key -> (fetched_at, value). Note: two misses at once fetch twice; harmless.
_cool: dict = {}              # url -> time it may be asked again, after it answered 429 (Too Many Requests)
COOL_S = 300
_http = requests.Session()


def clean(typed: str) -> str:
    t = (typed or "").strip().upper()
    if not TYPED.fullmatch(t):
        raise ValueError("Use letters, digits and ^ = . - only (e.g. BTC, NVDA, 10Y, ^VIX).")
    return t


def resolve(t: str) -> str:
    """Board item (as you typed it) -> Yahoo symbol."""
    return ALIASES.get(t) or (t + "-USD" if t in CRYPTO else t)


def _get(url, params, ttl, text=False, headers=None, timeout=10):
    key = (url, tuple(sorted(params.items())))
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    if time.time() < _cool.get(url, 0):                   # 2026-12-10: FF's feed answered 429; retrying every
        if hit:
            return hit[1]
        raise RuntimeError(f"cooling down after 429: {url}")
    try:
        r = _http.get(url, params=params, headers=HEADERS if headers is None else headers, timeout=min(timeout, 12))
        if r.status_code == 429:
            _cool[url] = time.time() + COOL_S
        if r.status_code == 404:
            value = None                                  # no such symbol: cache the miss too
        else:
            r.raise_for_status()
            value = r.text if text else r.json()
    except Exception:
        if hit:                                           # a stale real number beats none; the page shows its age
            return hit[1]
        raise
    _cache[key] = (time.time(), value)
    return value


def parse_chart(raw) -> dict | None:
    """Yahoo chart JSON -> price, change vs the previous session's close, and the daily closes."""
    try:
        res = raw["chart"]["result"][0]
        meta = res["meta"]
        closes = res["indicators"]["quote"][0]["close"]
        stamps = res.get("timestamp") or []
    except (TypeError, KeyError, IndexError):
        return None
    offset = meta.get("gmtoffset") or 0
    by_day: dict = {}
    for ts, c in zip(stamps, closes):
        if c is not None:                                 # Yahoo sometimes sends the live bar twice: keep the last
            by_day[datetime.fromtimestamp(ts + offset, timezone.utc).date()] = (ts, round(c, 6))
    series = list(by_day.values())
    price = meta.get("regularMarketPrice")
    if price is None and series:
        price = series[-1][1]
    if price is None:
        return None
    # The last bar is the latest session (its close is the live price); the one before is the previous close.
    prev = series[-2][1] if len(series) >= 2 else None
    sym = meta.get("symbol", "")
    return {"symbol": sym, "name": meta.get("shortName") or meta.get("longName") or sym,
            "price": price, "prev": prev,
            "change": None if prev is None else price - prev,
            "change_pct": None if not prev else (price / prev - 1) * 100,
            "yield": sym in YIELDS, "type": meta.get("instrumentType"),
            "as_of": meta.get("regularMarketTime"), "series": series}


def quote_one(symbol: str, rng: str = "3mo") -> dict | None:
    return parse_chart(_get(YAHOO + quote(symbol, safe=""), {"range": rng, "interval": "1d"}, TTL))


def check_new(t: str) -> str:
    """The item to store for what you typed, or ValueError if Yahoo has nothing under it.
    An unknown plain ticker gets one more try as a coin (PEPE -> PEPE-USD)."""
    tries = [t] + ([t + "-USD"] if "-" not in t and t not in ALIASES and t not in CRYPTO else [])
    for item in tries:
        try:
            if quote_one(resolve(item)):
                return item
        except Exception:
            raise ValueError("Price source is not answering right now - try again in a minute.")
    raise ValueError(f"Nothing found for {t}. Stock symbols (NVDA), coins as BTC, "
                     "or one of: " + ", ".join(sorted(ALIASES)) + ".")


def crypto_fear_greed() -> dict | None:
    raw = _get("https://api.alternative.me/fng/", {"limit": "2"}, FG_TTL)
    try:
        now, before = raw["data"][0], raw["data"][1]
        return {"value": int(now["value"]), "label": now["value_classification"],
                "prev": int(before["value"]), "as_of": int(now["timestamp"])}
    except (TypeError, KeyError, IndexError, ValueError):
        return None


def snapshot(board: list[str]) -> dict:
    """Everything the page shows, fetched in parallel. A source that fails is None, never a guess."""
    jobs = {("vix",): lambda: quote_one("^VIX", "5y"),
            ("cfg",): crypto_fear_greed,
            ("myr",): lambda: quote_one("MYR=X"),
            ("spx",): lambda: quote_one("^GSPC", "5d"), ("ndx",): lambda: quote_one("^NDX", "5d"),
            ("tnx",): lambda: quote_one("^TNX", "5d"), ("oil",): lambda: quote_one("CL=F", "5d"),
            ("gold",): lambda: quote_one("GC=F", "5d"),
            ("btc",): lambda: quote_one("BTC-USD"), ("sol",): lambda: quote_one("SOL-USD")}   # same calls as the board's
    for item in board:
        jobs[("board", item)] = (lambda s=resolve(item): quote_one(s))
    out: dict = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {k: pool.submit(fn) for k, fn in jobs.items()}
        for k, f in futures.items():
            try:
                out[k] = f.result()
            except Exception:
                out[k] = None
    rows = []
    for item in board:
        q = out[("board", item)]
        rows.append({"item": item, "label": NAMES.get(item) or (q or {}).get("name") or item, **(q or {}),
                     "ok": q is not None})
    return {"vix": out[("vix",)], "crypto_fg": out[("cfg",)],
            "board": rows, "ttl": TTL, "usdmyr": out[("myr",)], "spx": out[("spx",)], "ndx": out[("ndx",)], "tnx": out[("tnx",)], "oil": out[("oil",)], "gold": out[("gold",)],
            "btc": out[("btc",)], "sol": out[("sol",)],
            "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


# ── risk signals: each one says bullish / neutral / bearish and why ──────────
# The thresholds are common rules of thumb, written next to each signal so you can judge them.
FRED = "https://fred.stlouisfed.org/graph/fredgraph.csv"
SECTORS = [  # (ETF, name you reads first, what is in it, offense/defense)
    ("XLK", "Technology", "chips, software, Apple, Microsoft", "offense"),
    ("XLC", "Communication", "Google, Meta, Netflix", "offense"),
    ("XLY", "Consumer Discretionary", "Amazon, Tesla, shopping and travel", "offense"),
    ("XLF", "Financials", "banks, insurers, card companies", "offense"),
    ("XLI", "Industrials", "factories, planes, railroads", "offense"),
    ("XLB", "Materials", "chemicals, mining, packaging", ""),
    ("XLE", "Energy", "oil and gas", ""),
    ("XLRE", "Real Estate", "property trusts", ""),
    ("XLV", "Health Care", "drugmakers, hospitals, devices", "defense"),
    ("XLP", "Consumer Staples", "food, drinks, household goods", "defense"),
    ("XLU", "Utilities", "power and water companies", "defense"),
]


def fred(series_id: str, years: float = 3) -> list[tuple[str, float]]:
    """A FRED series as (date, value) rows, oldest first. FRED marks a missing day with '.'."""
    start = (date.today() - timedelta(days=int(365 * years))).isoformat()
    # FRED drops requests carrying our own client name (checked 2026-12-10) but serves the library's default.
    # 2026-12-13: FRED took 8.5-10.3 s a request, so the 10 s default dropped the Fed and yield-curve signals.
    text = _get(FRED, {"id": series_id, "cosd": start}, 6 * 3600, text=True, headers={}, timeout=20) or ""
    rows = []
    for line in text.splitlines()[1:]:
        day, _, value = line.partition(",")
        try:
            rows.append((day, float(value)))
        except ValueError:
            pass
    if not rows:
        raise ValueError(f"FRED {series_id}: no data")
    return rows


def ago(rows, days: int, key=lambda r: r[0]):
    """The last row at least `days` calendar days before the newest one."""
    last = key(rows[-1])
    newest = datetime.fromtimestamp(last, timezone.utc).date() if isinstance(last, (int, float)) else date.fromisoformat(last)
    cutoff = newest - timedelta(days=days)
    for row in reversed(rows):
        k = key(row)
        d = datetime.fromtimestamp(k, timezone.utc).date() if isinstance(k, (int, float)) else date.fromisoformat(k)
        if d <= cutoff:
            return row
    return rows[0]


def ret(q, days: int) -> float | None:
    """% change of a Yahoo quote over `days` calendar days (price now vs the close back then)."""
    s = (q or {}).get("series") or []
    if len(s) < 2:
        return None
    then = ago(s, days)[1]
    return (q["price"] / then - 1) * 100 if then else None


def _dm(iso: str) -> str:
    """2026-08-28 -> 28 Aug"""
    d = date.fromisoformat(iso[:10])
    return f"{d.day} {d:%b}"


def _sig(key, group, name, value, verdict, detail, why, rule, as_of=None, tag=""):
    return {"key": key, "group": group, "name": name, "value": value, "verdict": verdict,
            "detail": detail, "why": why, "rule": rule, "as_of": as_of, "tag": tag}


def _hy_spread():
    rows = fred("BAMLH0A0HYM2", 3)
    d, v = rows[-1]
    m1 = v - ago(rows, 30)[1]
    since = (date.fromisoformat(d) - timedelta(days=182)).isoformat()
    low = min((r for r in rows if r[0] >= since), key=lambda r: r[1])
    rise = v - low[1]
    # 2026-12-10: the level alone read "bullish" while CNN's junk-bond gauge read extreme fear; the spread
    # had climbed from 2.60% (28 Aug) to 3.60%. A climb off the recent low now counts too.
    verdict = ("bear" if v >= 5 or m1 >= 0.75 or rise >= 0.75 else
               "neutral" if v >= 4 or m1 >= 0.4 or rise >= 0.4 else "bull")
    return _sig("hy", "Credit", "Junk-bond spread (credit risk)", f"{v:.2f}%", verdict,
                "Over 5%: lenders fear defaults" if v >= 5 else
                f"Up {rise:.2f} pts since its {_dm(low[0])} low: lenders are getting nervous" if rise >= 0.4 else
                "Between 4 and 5%: worth watching" if v >= 4 else "Low and steady: lenders are relaxed",
                "The extra interest risky companies pay over US government bonds. Lenders demand more when "
                "they fear defaults, and it often widens before stocks fall. Both the level and how fast it "
                "is climbing matter; CNN's junk-bond gauge looks at the climb against recent months.",
                "Bearish over 5%, or up 0.75 pts from the 6-month low or in a month · watch 4-5% or up 0.4 pts "
                "· bullish under 4% and not climbing", d)


def _claims():
    rows = fred("ICSA", 2)
    avg4 = [mean(r[1] for r in rows[i - 3:i + 1]) for i in range(3, len(rows))]
    now, low = avg4[-1], min(avg4[-52:])
    rise = (now / low - 1) * 100
    verdict = "bull" if rise < 10 else "neutral" if rise < 20 else "bear"
    return _sig("claims", "Jobs", "Weekly jobless claims", f"{now / 1000:,.0f}K (4-week avg)", verdict,
                ("Few layoffs: at the 1-year low" if rise < 1 else f"Few layoffs: {rise:.0f}% above the 1-year low"
                 if verdict == "bull" else
                 f"Layoffs rising: {rise:.0f}% above the 1-year low" if verdict == "neutral" else
                 f"Layoffs climbing: {rise:.0f}% above the 1-year low, a pre-recession pattern"),
                "New unemployment filings each week. Few filings = few layoffs = a healthy economy, which is "
                "why low claims read bullish (this is about the economy, not about Fed cuts). Hiring is a "
                "different number: see Monthly jobs. A steady rise of about 20% off the low has come before "
                "past recessions.",
                "Bullish under +10% off the low · bearish +20% or more", rows[-1][0])


def _payrolls():
    rows = fred("PAYEMS", 2)
    ch = [(rows[i][0], rows[i][1] - rows[i - 1][1]) for i in range(1, len(rows))]
    last, avg3 = ch[-1], mean(c for _, c in ch[-3:])
    verdict = "bull" if avg3 >= 100 else "neutral" if avg3 >= 50 else "bear"
    month = date.fromisoformat(last[0]).strftime("%b %Y")
    return _sig("jobs", "Jobs", "Monthly jobs (nonfarm payrolls)", f"{last[1]:+,.0f}K in {month}", verdict,
                f"{'Hiring solid' if verdict == 'bull' else 'Hiring slowing' if verdict == 'neutral' else 'Hiring weak'}: "
                f"{avg3:+,.0f}K a month over 3 months",
                "Jobs the US economy added last month (the first-Friday jobs report). Weak hiring means a "
                "slowing economy. Roughly 50-100K a month is needed just to keep unemployment steady.",
                "Bullish at a 3-month average of 100K+ · neutral 50-100K · bearish under 50K", last[0])


def _sahm():
    rows = fred("SAHMREALTIME", 2)
    d, v = rows[-1]
    verdict = "bull" if v < 0.3 else "neutral" if v < 0.5 else "bear"
    return _sig("sahm", "Recession", "Sahm rule (recession alarm)", f"{v:.2f}", verdict,
                ("Far from the 0.5 recession line" if verdict == "bull" else "Close to the 0.5 recession line"
                 if verdict == "neutral" else "Over 0.5: the recession alarm is on") + f" ({date.fromisoformat(d):%b} data)",
                "Built from the jobless rate. 0.5 or more has come at the start of every US recession since "
                "1970, with one false alarm in 2024.", "Bullish under 0.3 · bearish at 0.5 or more", d)


def _fed(events=None):
    rows = fred("DFEDTARU", 2)
    upper, day = current_upper(events)                 # FRED posts a day late; a fresh decision wins
    if upper != rows[-1][1]:
        rows = rows + [(day, upper)]
    d, v = rows[-1]
    last = next(((rows[i][0], rows[i][1] - rows[i - 1][1]) for i in range(len(rows) - 1, 0, -1)
                 if rows[i][1] != rows[i - 1][1]), None)
    recent = last and date.fromisoformat(d) - date.fromisoformat(last[0]) < timedelta(days=365)
    verdict = "neutral" if not recent else "bear" if last[1] > 0 else "bull"
    detail = (f"{'Hiked' if last[1] > 0 else 'Cut'} {abs(last[1]):.2f} pts on {_dm(last[0])}" if last
              else "No change in 2 years")
    return _sig("fed", "Rates", "Fed policy rate", f"{v:.2f}% (top of range)", verdict, detail,
                "Hikes make borrowing dearer and usually weigh on stocks; cuts do the opposite. "
                "FRED updates a day after a Fed meeting.", "Bullish if the last move (past year) was a cut · "
                "bearish if a hike", d)


def _yield10():
    q = quote_one("^TNX", "3mo")
    m1 = q["price"] - ago(q["series"], 30)[1]
    verdict = "bear" if q["price"] >= 5 or m1 >= 0.3 else "bull" if m1 <= -0.3 else "neutral"
    return _sig("y10", "Rates", "10-year Treasury yield", f"{q['price']:.2f}%", verdict,
                "At 5% or more: pressure on stock prices" if q["price"] >= 5 else
                f"Up {m1 * 100:.0f} bp in a month: rising fast" if m1 >= 0.3 else
                f"Down {-m1 * 100:.0f} bp in a month: easing" if m1 <= -0.3 else
                f"Little change in a month ({round(m1 * 100):+d} bp)",
                "Higher long rates make future profits worth less today; growth and tech stocks feel it most. "
                "Around 5% has been a pressure point.", "Bearish at 5%+ or +0.30 pts in a month · bullish "
                "-0.30 pts in a month", q.get("as_of"))


def _curve():
    """10-year minus 2-year."""
    t10, t2 = dict(fred("DGS10", 2)), dict(fred("DGS2", 2))
    rows = [(d, t10[d] - t2[d]) for d in sorted(t10) if d in t2]
    d, v = rows[-1]
    year_ago = (date.fromisoformat(d) - timedelta(days=365)).isoformat()
    low = min(x for day, x in rows if day >= year_ago)
    turned = v >= 0 and low < 0                      # back above 0 within a year of an inversion
    verdict = "bear" if v < 0 or turned else "neutral" if v < 0.5 else "bull"
    say = ("Inverted: the 2-year pays more than the 10-year" if v < 0 else
           "Just turned positive after an inversion: in past cycles the recession came around here" if turned else
           "Flat: long bonds barely pay more" if v < 0.5 else "Normal: long bonds pay more than short ones")
    return _sig("curve", "Rates", "Yield curve (10-year minus 2-year)", f"{v:+.2f} pts", verdict,
                f"{say} (10Y {t10[d]:.2f}%, 2Y {t2[d]:.2f}%)",
                "Normally the 10-year pays more than the 2-year. The curve inverts when the Fed holds short rates "
                "high while investors buy long bonds expecting a slowdown and rate cuts (buying a bond pushes its "
                "yield down). Every US recession since 1976 came after an inversion, usually once the curve had "
                "turned positive again; no recession has followed the 2022-24 inversion, the longest on record, so far.",
                "Bearish below 0, or back above 0 within a year of an inversion · neutral 0 to 0.5 · bullish 0.5 or more", d)


def _move(key, group, name, sym, up_bad, why, rule, says, days=30):
    q = quote_one(sym, "3mo")
    m = ret(q, days)
    verdict = "neutral"
    if m is not None and m >= up_bad[0]:
        verdict = "bear"
    elif m is not None and up_bad[1] is not None and m <= up_bad[1]:
        verdict = "bull"
    return _sig(key, group, name, f"{m:+.1f}% in 1 month" if m is not None else "-", verdict,
                f"{says[verdict]} (now {q['price']:,.2f})", why, rule, q.get("as_of"))


def _gold_vs_stocks():
    g, s = quote_one("GC=F", "3mo"), quote_one("^GSPC", "3mo")
    gm, sm = ret(g, 30), ret(s, 30)
    verdict = "bear" if gm is not None and sm is not None and gm >= 5 and sm < 0 else "neutral"
    return _sig("gold", "Safety", "Gold vs stocks", f"Gold {gm:+.1f}% · S&P {sm:+.1f}%", verdict,
                ("Money is running to safety" if verdict == "bear" else "No rush to safety") + " (1 month)", "Gold jumping while stocks fall = money running for safety.",
                "Bearish when gold is up 5%+ in a month while the S&P is down", g.get("as_of"))


def _breadth():
    r, s = quote_one("RSP", "6mo"), quote_one("SPY", "6mo")
    gap = ret(r, 91) - ret(s, 91)
    verdict = "bull" if gap >= 0 else "neutral" if gap > -3 else "bear"
    return _sig("breadth", "Breadth", "Equal-weight vs S&P 500", f"{gap:+.1f} pts in 3 months", verdict,
                "The average stock is keeping up: a broad rally" if verdict == "bull" else
                "The average stock lags a little" if verdict == "neutral" else "A few giants carry the index: fragile",
                "If the average stock keeps up with the index, the rally is broad and healthy. Lagging badly "
                "means a few giants carry it, which is fragile.", "Bullish 0 or more · bearish -3 pts or worse",
                r.get("as_of"))


def risk(events: list | None = None) -> dict:
    """All signals in parallel. A signal whose source fails is left out and named in `missing`.
    events = the saved red-folder news, so a Fed decision shows before FRED posts it."""
    jobs = {
        "hy": _hy_spread, "claims": _claims, "jobs": _payrolls, "sahm": _sahm,
        "fed": lambda: _fed(events), "y10": _yield10, "curve": _curve, "breadth": _breadth, "gold": _gold_vs_stocks,
        "vix": lambda: _vix_signal(),
        "dxy": lambda: _move("dxy", "Rates", "US dollar (DXY)", "DX-Y.NYB", (3, -3),
                             "A fast-rising dollar tightens money worldwide and weighs on gold, commodities "
                             "and US firms' overseas profits.", "Bearish +3% in a month · bullish -3%",
                             {"bear": "Rising fast: tighter money worldwide", "bull": "Falling: easier money worldwide",
                              "neutral": "No big move"}),
        "oil": lambda: _move("oil", "Growth", "Oil (WTI)", "CL=F", (20, None),
                             "A spike feeds inflation and can stop rate cuts. A crash can mean weak demand.",
                             "Bearish +20% in a month · otherwise neutral",
                             {"bear": "Spiking: an inflation risk", "neutral": "No spike"}),
    }
    out, missing = {}, []
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {k: pool.submit(fn) for k, fn in jobs.items()}
        for k, f in futures.items():
            try:
                out[k] = f.result()
            except Exception:
                missing.append(k)
    order = ["vix", "hy", "claims", "jobs", "sahm", "fed", "y10", "curve", "dxy", "breadth", "gold", "oil"]
    return {"signals": [out[k] for k in order if k in out], "missing": missing,
            "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def _vix_signal():
    q = quote_one("^VIX", "3mo")
    v = q["price"]
    verdict = "bull" if v < 20 else "neutral" if v < 30 else "bear"
    return _sig("vix", "Fear", "VIX (expected swings)", f"{v:.2f}", verdict,
                f"{'Calm' if v < 15 else 'Normal swings' if v < 20 else 'Nervous: bigger swings expected' if v < 30 else 'High volatility'}"
                f" ({ret(q, 30):+.0f}% in a month)", "How big a move options traders expect over the next "
                "month. Spikes come with selloffs.", "Bullish under 20 · neutral 20-30 · bearish 30+",
                q.get("as_of"), tag="High volatility" if v >= 30 else "")


# ── Forex Factory red-folder news, with actuals from Nasdaq's calendar ──────────────────────────────
FF_WEEK = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"   # FF's own free export; this week only
NQ_ECON = "https://api.nasdaq.com/api/calendar/economicevents"
COUNTRY = {"USD": ("United States",), "EUR": ("Euro Zone", "Germany", "France", "Italy", "Spain"),
           "GBP": ("United Kingdom",), "JPY": ("Japan",), "AUD": ("Australia",), "NZD": ("New Zealand",),
           "CAD": ("Canada",), "CHF": ("Switzerland",), "CNY": ("China",)}
POLICY_RATE = re.compile(r"(Funds|Cash|Overnight|Policy|Refinancing|Bank) Rate$")
KEEP_DAYS = 21


def num(text) -> float | None:
    t = re.sub(r"[%KMBT$,\s]|&nbsp;", "", str(text or ""))
    try:
        return float(t)
    except ValueError:
        return None


def _tokens(title: str) -> set:
    t = title.lower().replace("m/m", " mom ").replace("y/y", " yoy ").replace("q/q", " qoq ")
    return set(re.findall(r"[a-z]+", t)) - {"the", "of", "and", "s", "change", "index"}


def _nasdaq_day(day: date, ttl: int = 900, timeout: int = 10) -> list:
    raw = _get(NQ_ECON, {"date": day.isoformat()}, ttl, timeout=min(timeout, 12)) or {}
    return ((raw.get("data") or {}).get("rows")) or []


def find_actual(ev: dict) -> str | None:
    """Nasdaq's actual for one FF event, or None. Must match country and the previous value, plus the
    time or a shared word. Nasdaq files events a day late (its date=D+1 holds day D, checked
    2026-12-10), so both days are searched. Two different answers = no answer."""
    when = datetime.fromisoformat(ev["date"])
    prev = num(ev.get("previous"))
    hits = {}
    for day in (when.date(), when.date() + timedelta(days=1)):
        for row in _nasdaq_day(day):
            actual = (row.get("actual") or "").replace("&nbsp;", "").strip()
            if row.get("country") not in COUNTRY.get(ev["country"], ()) or not actual:
                continue
            if prev is None or num(row.get("previous")) != prev:
                continue
            same_time = row.get("gmt") == when.strftime("%H:%M")
            words = len(_tokens(ev["title"]) & _tokens(row.get("eventName", "")))
            if not (same_time or words):
                continue
            score = 2 * same_time + words + (num(row.get("consensus")) == num(ev.get("forecast")))
            hits.setdefault(score, set()).add(actual)
    if not hits:
        return None
    best = hits[max(hits)]
    return next(iter(best)) if len(best) == 1 else None


def read_tag(ev: dict) -> str:
    """Hike/cut/hold for policy rates; hot/cool for US inflation prints. Nothing for the rest."""
    a, f, p = num(ev.get("actual")), num(ev.get("forecast")), num(ev.get("previous"))
    if a is None:
        return ""
    if POLICY_RATE.search(ev["title"]) and p is not None:
        return "Hike: bearish" if a > p else "Cut: bullish" if a < p else "Hold"
    if ev["country"] == "USD" and re.search(r"\b(CPI|PPI|PCE)\b", ev["title"]) and f is not None:
        return "Hotter than expected: bearish" if a > f else "Cooler than expected: bullish" if a < f else "As expected"
    return ""


def econ_update(store: list, now: datetime | None = None) -> list:
    """Merge this week's red-folder events into the saved list (so past weeks stay visible), fill in
    actuals once released, drop anything older than KEEP_DAYS."""
    now = now or datetime.now(timezone.utc)
    events = {(e["date"], e["country"], e["title"]): e for e in store if isinstance(e, dict) and e.get("date")}
    try:
        week = _get(FF_WEEK, {}, 1800) or []
    except Exception:
        week = []
    for raw in week:
        if raw.get("impact") != "High" and not (raw.get("country") == "USD" and raw.get("title") in JOBS_FF):
            continue
        key = (raw["date"], raw["country"], raw["title"])
        ev = events.setdefault(key, {"date": raw["date"], "country": raw["country"], "title": raw["title"]})
        ev["forecast"], ev["previous"], ev["impact"] = raw.get("forecast", ""), raw.get("previous", ""), raw.get("impact", "")
    keep = []
    for ev in events.values():
        when = datetime.fromisoformat(ev["date"])
        if when < now - timedelta(days=KEEP_DAYS):
            continue
        if not ev.get("actual") and (ev.get("forecast") or ev.get("previous")) and now > when + timedelta(minutes=2):
            try:
                ev["actual"] = find_actual(ev) or ""
            except Exception:
                pass
        ev["tag"] = read_tag(ev)
        keep.append(ev)
    return sorted(keep, key=lambda e: datetime.fromisoformat(e["date"]))


# The 2 weeks after FF's feed. FF publishes one week
# at a time and FXStreet/TradingView need a key, so: Nasdaq's US schedule, kept to the releases FF rated red
# (High) most weeks across 20 archived weeks of its feed, May-Dec 2026, in Nasdaq's names. Retail sales and
# consumer confidence were mostly orange there, so they are left out; US jobs data is added below (JOBS_*).
RED_US = {"Nonfarm Payrolls", "Unemployment Rate", "Average Hourly Earnings", "CPI", "Core CPI", "PPI", "Core PPI",
          "Core PCE Price Index", "GDP", "ISM Manufacturing PMI", "ISM Non-Manufacturing PMI",
          "Fed Interest Rate Decision", "FOMC Statement", "FOMC Press Conference", "FOMC Meeting Minutes",
          "FOMC Economic Projections"}
FED_CHAIR = re.compile(r"Fed Chair \w+ (Speaks|Testifies)")
# US jobs data (2026-12-11), though FF usually rates it orange (Medium). FF names, then Nasdaq's.
JOBS_FF = {"Unemployment Claims", "JOLTS Job Openings", "ADP Non-Farm Employment Change"}
JOBS_US = {"Initial Jobless Claims", "JOLTS Job Openings", "ADP Nonfarm Employment Change"}
FF_NAME = {"ISM Non-Manufacturing PMI": "ISM Services PMI", "Fed Interest Rate Decision": "Federal Funds Rate",
           "Initial Jobless Claims": "Unemployment Claims", "ADP Nonfarm Employment Change": "ADP Non-Farm Employment Change"}
ET = ZoneInfo("America/New_York")
AHEAD_DAYS = 14


def econ_ahead(week: list | None = None, today: date | None = None, missing: list | None = None) -> list:
    """Expected red-folder US events + US jobs data for the 2 weeks after FF's week (Sunday to Saturday, ET). No forecasts
    yet: FF rates them when their week starts, and then they come from FF like any other."""
    if week is None:
        week = _safe(_get, FF_WEEK, {}, 1800) or []
    dates = [datetime.fromisoformat(e["date"]).date() for e in week if e.get("date")]
    first = min(dates) if dates else (today or datetime.now(ET).date())
    saturday = first + timedelta(days=(5 - first.weekday()) % 7)

    def day_rows(d):  # Nasdaq files ET day d under date d+1 (checked 2026-12-10)
        rows = _safe(_nasdaq_day, d + timedelta(days=1), 21600, 20)
        if rows is None and missing is not None:      # 2026-12-14: a 10 s timeout silently dropped 23 Dec (PCE, GDP)
            missing.append(d.isoformat())
        return d, rows or []

    out = {}
    with ThreadPoolExecutor(max_workers=AHEAD_DAYS) as pool:   # all at once: Nasdaq took ~10 s a call that day
        for d, rows in pool.map(day_rows, [saturday + timedelta(days=i) for i in range(1, AHEAD_DAYS + 1)]):
            for r in rows:
                name = r.get("eventName", "")
                red = name in RED_US or bool(FED_CHAIR.fullmatch(name))
                if r.get("country") != "United States" or not (red or name in JOBS_US):
                    continue
                hm = re.fullmatch(r"(\d\d):(\d\d)", r.get("gmt") or "")
                when = datetime(d.year, d.month, d.day, int(hm[1]) if hm else 0, int(hm[2]) if hm else 0, tzinfo=ET)
                out.setdefault((when, name), {"date": when.isoformat(), "country": "USD", "title": FF_NAME.get(name, name),
                                              "forecast": "", "previous": "", "expected": True, "time_known": bool(hm),
                                              "impact": "High" if red else "Medium"})
    return [out[k] for k in sorted(out)]


# ── earnings for followed tickers: 2 weeks back, 2 weeks ahead ───────────────────────────────────────────
NQ_EARN = "https://api.nasdaq.com/api/calendar/earnings"
NQ_FORECAST = "https://api.nasdaq.com/api/analyst/{}/earnings-forecast"
MONTH = {m: i for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), 1)}
SUFFIX = re.compile(r",?\s+(Corporation|Corp\.?|Incorporated|Inc\.?|Holdings?|Ltd\.?|Limited|plc|PLC|"
                    r"Co\.|Company|Oyj|N\.V\.|S\.A\.|AG|SE|Group|Class [A-C].*)$")


def short_name(name: str) -> str:
    for _ in range(3):
        name = SUFFIX.sub("", name.strip())
    return name


def quarter_label(period_end: str, fy_end: str | None) -> str:
    """'Oct/2026' + fiscal year ending 'Jan 2027' -> 'Q3 FY2027'; calendar-year firms -> 'Q3 2026'."""
    m = re.match(r"([A-Z][a-z]{2})\W(\d{4})", period_end or "")
    f = re.match(r"([A-Z][a-z]{2})", fy_end or "")
    if not m:
        return "latest quarter"
    pm, py = MONTH.get(m.group(1)), int(m.group(2))
    fm = MONTH.get(f.group(1)) if f else None
    if not pm or not fm:
        return f"quarter ending {m.group(1)} {py}"
    q = ((pm - fm - 1) % 12) // 3 + 1
    fy = py if pm <= fm else py + 1
    return f"Q{q} {fy}" if fm == 12 else f"Q{q} FY{fy}"


def _fy_end(ticker: str) -> str | None:
    raw = _get(NQ_FORECAST.format(quote(ticker.lower(), safe="")), {}, 7 * 86400) or {}
    years = (((raw.get("data") or {}).get("yearlyForecast")) or {}).get("rows") or []
    return years[0].get("fiscalEnd") if years else None


def earnings(tickers: set, today: date | None = None, days: int = 14, ahead: int = 21) -> tuple[list[dict], list[str]]:
    """(rows, days that could not be loaded). One slow day no longer sinks the whole list (2026-12-14: a single
    Nasdaq timeout made every earnings call vanish from the page)."""
    today = today or datetime.now(timezone.utc).date()
    span = [today + timedelta(days=d) for d in range(-days, ahead + 1)]   # ahead 3 weeks: the calendar shows 4
    span = [d for d in span if d.weekday() < 5]
    found = []

    def one(day):
        try:
            raw = _get(NQ_EARN, {"date": day.isoformat()}, 6 * 3600 if day >= today else 24 * 3600, timeout=20) or {}
        except Exception:
            return day, None
        return day, ((raw.get("data") or {}).get("rows")) or []

    missing = []

    with ThreadPoolExecutor(max_workers=16) as pool:
        for day, rows in pool.map(one, span):
            if rows is None:
                missing.append(day.isoformat())
                continue
            for r in rows:
                t = (r.get("symbol") or "").upper()
                if t in tickers:
                    found.append({"ticker": t, "date": day.isoformat(), "name": short_name(r.get("name") or t),
                                  "time": {"time-pre-market": "before US open", "time-after-hours": "after US close"}
                                  .get(r.get("time"), "time not set"),
                                  "period_end": r.get("fiscalQuarterEnding") or "",
                                  "eps_forecast": r.get("epsForecast") or ""})
        names = sorted({e["ticker"] for e in found})
        fys = dict(zip(names, pool.map(lambda t: _safe(_fy_end, t), names)))
    # Rough start time so the page can show it in local time and file it on the right day:
    # companies say "before the open" (most report about 7-8 AM New York) or "after the close" (about 4:05 PM).
    clock = {"before US open": (8, 0), "after US close": (16, 5)}
    for e in found:
        hm = clock.get(e["time"])
        d = date.fromisoformat(e["date"])
        e["at"] = datetime(d.year, d.month, d.day, *hm, tzinfo=ET).isoformat() if hm else None
        e["quarter"] = quarter_label(e["period_end"], fys.get(e["ticker"]))
        e["title"] = f"{e['name']} ({e['ticker']}) {e['quarter']} earnings call · " \
                     f"{date.fromisoformat(e['date']).strftime('%d %b %Y').lstrip('0')}"
    return sorted(found, key=lambda e: (e["date"], e["ticker"])), missing


def _safe(fn, *args):
    try:
        return fn(*args)
    except Exception:
        return None


NQ_SUMMARY = "https://api.nasdaq.com/api/quote/{}/summary"
# Trading-day lookbacks for the carpet (1D is the previous close). StockCharts' 1D numbers matched these
# to the hundredth on 2026-12-10.
PERIODS = {"1W": 5, "1M": 21, "3M": 63, "6M": 126, "1Y": 252}


def _mcap(etf: str) -> float | None:
    raw = _get(NQ_SUMMARY.format(etf), {"assetclass": "etf"}, 86400) or {}
    cell = (((raw.get("data") or {}).get("summaryData") or {}).get("MarketCap") or {}).get("value")
    return num(cell)


def period_returns(q) -> dict:
    """Price change (no dividends) over each carpet period, from Yahoo's daily closes."""
    s, price = q["series"], q["price"]
    out = {"1D": q["change_pct"]}
    for name, n in PERIODS.items():
        out[name] = (price / s[-1 - n][1] - 1) * 100 if len(s) > n else None
    year = datetime.now(timezone.utc).year
    before = [c for ts, c in s if datetime.fromtimestamp(ts, timezone.utc).year < year]
    out["YTD"] = (price / before[-1] - 1) * 100 if before else None
    return out


def sectors() -> list[dict]:
    names = [etf for etf, *_ in SECTORS] + ["SPY"]
    with ThreadPoolExecutor(max_workers=8) as pool:
        quotes = dict(zip(names, pool.map(lambda e: _safe(quote_one, e, "2y"), names)))
        caps = dict(zip(names, pool.map(lambda e: _safe(_mcap, e), names)))
    out = []
    for etf, name, holds, side in SECTORS + [("SPY", "S&P 500", "the whole index, for comparison", "benchmark")]:
        q = quotes.get(etf)
        if not q:
            out.append({"etf": etf, "name": name, "holds": holds, "side": side, "ok": False})
            continue
        p = period_returns(q)
        out.append({"etf": etf, "name": name, "holds": holds, "side": side, "ok": True, "price": q["price"],
                    "as_of": q.get("as_of"), "mcap": caps.get(etf), "p": p, "m1": p["1M"]})
    return out


# ── sector valuations: forward P/E now vs the end of last year ──
# Yardeni uses LSEG's 12-month forward P/E (paid). Free equivalent: State Street's "Price/Earnings Ratio FY1" on
# each SPDR fund page (share price over forecast one-year earnings, FactSet estimates), checked 2026-12-11.
SSGA = "https://www.ssga.com/us/en/intermediary/etfs/state-street-{}"
SSGA_SLUG = {"XLK": "technology-select-sector-spdr-etf-xlk", "XLC": "communication-services-select-sector-spdr-etf-xlc",
             "XLY": "consumer-discretionary-select-sector-spdr-etf-xly", "XLF": "financial-select-sector-spdr-etf-xlf",
             "XLI": "industrial-select-sector-spdr-etf-xli", "XLB": "materials-select-sector-spdr-etf-xlb",
             "XLE": "energy-select-sector-spdr-etf-xle", "XLRE": "real-estate-select-sector-spdr-etf-xlre",
             "XLV": "health-care-select-sector-spdr-etf-xlv", "XLP": "consumer-staples-select-sector-spdr-etf-xlp",
             "XLU": "utilities-select-sector-spdr-etf-xlu", "SPY": "spdr-sp-500-etf-trust-spy"}
# End of 2025: the same State Street pages as the Internet Archive saved them (read 2026-12-11), with their dates.
# Later years need no table: the app saves what it reads, and next year compares with the last December snapshot.
PE_END_2025 = {"XLK": (29.64, "2025-12-24"), "XLC": (19.89, "2025-12-30"), "XLY": (30.40, "2025-12-29"),
               "XLF": (18.14, "2025-12-24"), "XLI": (25.69, "2025-12-24"), "XLB": (20.99, "2025-12-24"),
               "XLE": (16.65, "2025-12-29"), "XLRE": (36.93, "2025-12-26"), "XLV": (19.72, "2025-12-24"),
               "XLP": (19.78, "2025-12-24"), "XLU": (19.57, "2025-12-26"), "SPY": (24.99, "2025-12-24")}
PE_RE = re.compile(r"Price/Earnings Ratio FY1 .{0,400}?included in the calculation\.\s+([\d,]+\.\d+)")
ASOF_RE = re.compile(r"Fund Characteristics\s+as of\s+([A-Z][a-z]{2} \d{1,2} \d{4})")


def parse_ssga(page: str) -> tuple[float, str] | None:
    """(forward P/E, as-of date) from a State Street fund page, or None if the layout changed."""
    t = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", page or "")))
    pe, asof = PE_RE.search(t), ASOF_RE.search(t)
    if not (pe and asof):
        return None
    return float(pe[1].replace(",", "")), datetime.strptime(asof[1], "%b %d %Y").date().isoformat()


def sector_pe(saved: dict | None = None) -> tuple[list[dict], dict]:
    """Each sector fund's forward P/E now and at the end of last year. saved = {as_of: {etf: pe}}, the snapshots
    the app keeps; returned updated so the caller can store them."""
    def one(etf):
        return etf, _safe(lambda: parse_ssga(_get(SSGA.format(SSGA_SLUG[etf]), {}, 12 * 3600, text=True)))
    with ThreadPoolExecutor(max_workers=6) as pool:
        now = dict(pool.map(one, SSGA_SLUG))
    snaps = {d: dict(v) for d, v in (saved or {}).items() if isinstance(v, dict)}
    for etf, got in now.items():
        if got:
            snaps.setdefault(got[1], {})[etf] = got[0]
    rows = []
    for etf, name, *_ in SECTORS + [("SPY", "S&P 500")]:
        got = now.get(etf)
        if not got:
            rows.append({"etf": etf, "name": name, "ok": False})
            continue
        pe, as_of = got
        year_end = f"{int(as_of[:4]) - 1}-12-31"
        past = [(d, v[etf]) for d, v in snaps.items() if d <= year_end and etf in v]
        then = max(past) if past else ((PE_END_2025[etf][1], PE_END_2025[etf][0]) if year_end == "2025-12-31" else None)
        rows.append({"etf": etf, "name": name, "ok": True, "pe": pe, "as_of": as_of, "year": int(year_end[:4]),
                     "then": then[1] if then else None, "then_as_of": then[0] if then else None,
                     "change_pct": round((pe / then[1] - 1) * 100, 1) if then else None})
    return rows, snaps


# ── Fed rate odds, CME FedWatch method, from 30-day fed funds futures on Yahoo ─────────────────────
# Meeting dates (decision day) from federalreserve.gov/monetarypolicy/fomccalendars.htm, checked
# 2026-12-10. Note: add 2028 here when the Fed publishes it; the card says when the list runs out.
FOMC = ["2026-10-28", "2026-12-09", "2027-01-27", "2027-03-17", "2027-04-28", "2027-06-09", "2027-07-28",
        "2027-09-15", "2027-10-27", "2027-11-17"]
ZQ_CODE = "FGHJKMNQUVXZ"


def _zq_rate(y: int, m: int) -> float | None:
    """Average fed funds rate the market expects for that month: 100 minus the futures price."""
    q = _safe(quote_one, f"ZQ{ZQ_CODE[m - 1]}{y % 100:02d}.CBT", "5d")
    return 100 - q["price"] if q else None


def _month(y, m, step):
    m += step
    return y + (m - 1) // 12, (m - 1) % 12 + 1


def _fed_decision(meeting: date) -> float | None:
    """Nasdaq's "Fed Interest Rate Decision" result for a meeting day (filed under the next date)."""
    for r in _nasdaq_day(meeting + timedelta(days=1)):
        if r.get("country") == "United States" and r.get("eventName") == "Fed Interest Rate Decision":
            return num(r.get("actual"))
    return None


def current_upper(events: list, today: date | None = None) -> tuple[float, str]:
    """Top of today's target range: FRED, unless a newer Fed decision is known. FRED posts the day after a
    meeting, so until then: Nasdaq's decision row (2026-12-10: Forex Factory answered 429 and the card fell
    back to the pre-hike rate), or the saved red-folder news."""
    rows = fred("DFEDTARU", 0.2)
    upper, day = rows[-1][1], rows[-1][0]
    today = today or datetime.now(ET).date()
    met = max((d for d in FOMC if d <= today.isoformat()), default=None)
    if met and met >= day:
        got = _safe(_fed_decision, date.fromisoformat(met))
        if got is not None:
            upper, day = got, met
    for ev in events or []:
        if ev.get("country") == "USD" and ev.get("title") == "Federal Funds Rate" and num(ev.get("actual")) is not None:
            if datetime.fromisoformat(ev["date"]).date().isoformat() >= day:
                upper, day = num(ev["actual"]), datetime.fromisoformat(ev["date"]).date().isoformat()
    return upper, day


def fed_odds(upper: float, rates: dict, today: date, meetings: list[date] | None = None) -> list[dict]:
    """CME FedWatch arithmetic. rates[(y, m)] = implied average rate for that month. For each meeting:
    the rate before and after it (from the neighbouring month without a meeting where possible), the
    move it implies in 25 bp steps, then the odds of each target range, carried meeting to meeting."""
    all_meetings = [date.fromisoformat(d) for d in FOMC]
    has_meeting = {(d.year, d.month) for d in all_meetings}
    out, dist, prev_end = [], {0: 1.0}, None
    for d in meetings or [x for x in all_meetings if x > today]:
        y, m = d.year, d.month
        days = (date(*_month(y, m, 1), 1) - date(y, m, 1)).days
        n1, n2 = d.day, days - d.day                    # the new rate starts the day after the decision
        avg, nxt, prv = rates.get((y, m)), _month(y, m, 1), _month(y, m, -1)
        if avg is None:
            break
        if nxt not in has_meeting and rates.get(nxt) is not None:
            end = rates[nxt]
            start = (avg * days - end * n2) / n1
        elif prv not in has_meeting and rates.get(prv) is not None:
            start = rates[prv]
            end = (avg * days - start * n1) / n2
        elif prev_end is not None:
            start = prev_end
            end = (avg * days - start * n1) / n2
        else:
            break
        prev_end = end
        x = (end - start) / 0.25
        k = int(x // 1)
        p = x - k
        new = {}
        for steps, pr in dist.items():
            new[steps + k] = new.get(steps + k, 0) + pr * (1 - p)
            new[steps + k + 1] = new.get(steps + k + 1, 0) + pr * p
        dist = {s: v for s, v in new.items() if v > 1e-6}
        ranges = [{"low": round(upper - 0.25 + 0.25 * s, 2), "high": round(upper + 0.25 * s, 2),
                   "pct": round(v * 100, 1), "current": s == 0} for s, v in sorted(dist.items()) if v * 100 >= 0.05]
        here = ({"hike": 100.0, "hold": 0.0, "cut": 0.0} if k >= 1 else {"hike": 0.0, "hold": 0.0, "cut": 100.0} if k <= -2
                else {"hike": round(p * 100, 1), "hold": round((1 - p) * 100, 1), "cut": 0.0} if k == 0
                else {"hike": 0.0, "hold": round(p * 100, 1), "cut": round((1 - p) * 100, 1)})
        out.append({"date": d.isoformat(), "implied_after": round(end, 3), "move_bp": round((end - start) * 100, 1),
                    "this_meeting": here,
                    "ranges": ranges,
                    "hike": round(sum(v for s, v in dist.items() if s > 0) * 100, 1),
                    "hold": round(dist.get(0, 0) * 100, 1),
                    "cut": round(sum(v for s, v in dist.items() if s < 0) * 100, 1)})
    return out


def fedwatch(events: list | None = None, today: date | None = None) -> dict:
    today = today or datetime.now(timezone.utc).date()
    upper, as_of = current_upper(events, today)
    future = [date.fromisoformat(d) for d in FOMC if date.fromisoformat(d) > today]
    months = set()
    for d in future:
        for step in (-1, 0, 1):
            months.add(_month(d.year, d.month, step))
    with ThreadPoolExecutor(max_workers=8) as pool:
        rates = dict(zip(sorted(months), pool.map(lambda ym: _zq_rate(*ym), sorted(months))))
    meetings = fed_odds(upper, rates, today, future)
    return {"upper": upper, "lower": round(upper - 0.25, 2), "as_of": as_of, "meetings": meetings,
            "list_ends": FOMC[-1], "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


if __name__ == "__main__":
    # Self-check, no network: Yahoo's double live bar, the previous-close rule, a yield, the aliases.
    day = 86400
    raw = {"chart": {"result": [{"meta": {"symbol": "^TNX", "regularMarketPrice": 4.973, "gmtoffset": -21600},
                                 "timestamp": [day * 10, day * 11, day * 12, day * 12 + 3600],
                                 "indicators": {"quote": [{"close": [5.076, None, 5.004, 4.973]}]}}]}}
    q = parse_chart(raw)
    assert [c for _, c in q["series"]] == [5.076, 4.973], q["series"]
    assert q["prev"] == 5.076 and q["yield"] and round(q["change_pct"], 2) == -2.03
    assert parse_chart({"chart": {"result": None}}) is None
    assert resolve("BTC") == "BTC-USD" and resolve("10Y") == "^TNX" and resolve("NVDA") == "NVDA"
    for bad in ("", "BT C", "<script>", "A" * 21):
        try:
            clean(bad)
            raise AssertionError(bad)
        except ValueError:
            pass
    print("market_pulse self-check OK")


def sentiment():
    return _get("https://production.dataviz.cnn.io/index/fearandgreed/graphdata", {}, FG_TTL)
