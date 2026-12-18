"""Local Pulse settings and opt-in public feeds."""
from datetime import datetime
from functools import wraps
import json
import re
import threading

from flask import jsonify, render_template, request

import market_pulse


def register(app, data_dir, holdings, watch=lambda: [], notes=lambda: {}):
    MARKET_BOARD = data_dir / "market_board.json"
    ECON_EVENTS = data_dir / "econ_events.json"
    EARNINGS_DONE = data_dir / "earnings_done.json"
    _FILE_LOCK = threading.RLock()

    def enabled():
        return app.config.get("MARKET_DATA") is True

    @app.before_request
    def restrict_feeds():
        if request.endpoint and request.endpoint.startswith("pulse_") and request.endpoint not in {
            "pulse_page", "pulse_api", "pulse_board_api", "pulse_earnings_done_api"
        } and not enabled():
            return jsonify(error="Enable market data in Setup."), 503

    def _read(path, default):
        with _FILE_LOCK:
            return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default

    def _write(path, value):
        with _FILE_LOCK:
            data_dir.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(value), encoding="utf-8")
            tmp.replace(path)

    def _serialized(fn):
        @wraps(fn)
        def inner(*args, **kwargs):
            with _FILE_LOCK:
                return fn(*args, **kwargs)
        return inner

    def _feed(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except (ValueError, RuntimeError, KeyError, TypeError, IndexError, OSError):
                return jsonify(error="Market feed unavailable. Try refreshing later."), 503
        return wrapper

    def _board() -> list:
        items = _read(MARKET_BOARD, {}).get("items")
        return items if isinstance(items, list) else list(market_pulse.DEFAULT_BOARD)


    @app.route("/pulse")
    def pulse_page():
        """Market Pulse: VIX, Fear & Greed, custom ticker board."""
        return render_template("pulse.html", market_data=enabled())


    @app.route("/api/pulse")
    def pulse_api():
        if not enabled():
            return jsonify(board=[dict(item=i, ok=False) for i in _board()])
        return jsonify(market_pulse.snapshot(_board()))


    @app.route("/api/pulse/board", methods=["POST"])
    @_serialized
    def pulse_board_api():
        """{"add": "BTC"} or {"remove": "BTC"}. Added items are checked against Yahoo first."""
        body = request.get_json(silent=True) or {}
        board = _board()
        try:
            if "remove" in body:
                board = [i for i in board if i != str(body["remove"]).strip().upper()]
            else:
                t = market_pulse.clean(str(body.get("add", "")))
                if t in board or market_pulse.resolve(t) in map(market_pulse.resolve, board):
                    raise ValueError(f"{t} is already on the board.")
                if len(board) >= market_pulse.MAX_BOARD:
                    raise ValueError(f"The board holds {market_pulse.MAX_BOARD}; remove one first.")
                board.append(market_pulse.check_new(t) if enabled() else t)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        _write(MARKET_BOARD, {"items": board})
        return jsonify({"items": board})


    _ECON_LOCK = threading.Lock()


    def _econ_events():
        with _ECON_LOCK:
            saved = _read(ECON_EVENTS, [])
            events = market_pulse.econ_update(saved)
            if events != saved:
                _write(ECON_EVENTS, events)
            return events


    @app.get('/api/pulse/sentiment')
    def pulse_sentiment():
        try:
            return jsonify(market_pulse.sentiment())
        except Exception:
            return jsonify(None)


    @app.route("/api/pulse/risk")
    @_feed
    def pulse_risk_api():
        return jsonify(market_pulse.risk(_econ_events()))


    @app.route("/api/pulse/sectors")
    @_feed
    def pulse_sectors_api():
        """The sector carpet: every period at once, so switching 1D/3M/YTD on the page needs no reload."""
        return jsonify({"sectors": market_pulse.sectors()})


    SECTOR_PE = data_dir / "sector_pe.json"


    @app.route("/api/pulse/valuation")
    @_feed
    def pulse_valuation_api():
        """Sector forward P/E now vs the end of last year (Yardeni's chart, from State Street's free numbers).
        The snapshots it reads are saved, so next year's comparison has its December baseline."""
        saved = _read(SECTOR_PE, {})
        rows, snaps = market_pulse.sector_pe(saved if isinstance(saved, dict) else {})
        if snaps != saved:
            with _FILE_LOCK:
                _write(SECTOR_PE, snaps)
        return jsonify({"rows": rows})


    @app.route("/api/pulse/fed")
    @_feed
    def pulse_fed_api():
        """Fed rate odds by CME's FedWatch method (matched CME's page to the decimal on 2026-12-10)."""
        return jsonify(market_pulse.fedwatch(_econ_events()))


    @app.route("/api/pulse/econ")
    @_feed
    def pulse_econ_api():
        """Red-folder news: the saved weeks + this week (FF), and the next 2 weeks' expected US ones (ahead)."""
        missing: list = []
        ahead = market_pulse.econ_ahead(missing=missing)
        return jsonify({"events": _econ_events(), "ahead": ahead, "ahead_missing": missing})


    def _earnings_tickers():
        why = {t: "notes" for t in notes()}
        why.update({t: "watch" for t in watch()})
        why.update({t: "held" for t in holdings()})
        return {t: why[t] for t in why if re.fullmatch(r"[A-Z0-9.\-]{1,12}", t)}


    @app.route("/api/pulse/earnings")
    @_feed
    def pulse_earnings_api():
        """Holdings, watchlist and noted tickers: 2 weeks back, 3 weeks ahead."""
        why = _earnings_tickers()
        rows, missing = market_pulse.earnings(set(why))
        done = _read(EARNINGS_DONE, {})
        theses = notes()
        for r in rows:
            r["key"] = f"{r['ticker']} {r['date']}"
            r["done"] = bool(done.get(r["key"]))
            r["list"] = why.get(r["ticker"], "notes")
            r["held"] = r["list"] == "held"
            call = f"{r['quarter']} earnings call".lower()
            r["has_note"] = any(call in (n.get("title") or "").lower() for n in (theses.get(r["ticker"]) or {}).get("notes", []))
        counts = {k: sum(1 for v in why.values() if v == k) for k in ("held", "watch", "notes")}
        return jsonify({"earnings": rows, "watching": sorted(why), "counts": counts, "missing_days": missing})


    @app.route("/api/pulse/earnings/done", methods=["POST"])
    @_serialized
    def pulse_earnings_done_api():
        body = request.get_json(silent=True) or {}
        key = str(body.get("key", ""))
        if not re.fullmatch(r"[A-Z0-9.\-]{1,12} \d{4}-\d{2}-\d{2}", key):
            return jsonify({"error": "bad key"}), 400
        done = _read(EARNINGS_DONE, {})
        if body.get("done"):
            done[key] = datetime.now().astimezone().isoformat(timespec="seconds")
        else:
            done.pop(key, None)
        _write(EARNINGS_DONE, done)
        return jsonify({"ok": True})
