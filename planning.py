"""Local planning data is deliberately independent of imports."""
from pathlib import Path
import functools
import json
import math
import os
import re
import threading
from datetime import datetime

from flask import jsonify, request
from dashboard_preferences import DashboardPreferenceError, DashboardPreferenceStore
from prompt_watchlist import PromptWatchlistError, PromptWatchlistStore
from thesis_store import clean_ticker


def register(app, DATA, holdings):
    TARGETS = DATA / "targets.json"
    DEPOSITS = DATA / "deposits.json"
    WISHLIST = DATA / "want_to_add.json"
    PROMPT_WATCHLIST = PromptWatchlistStore(DATA / "prompt_watchlist.json")
    DASHBOARD_PREFERENCES = DashboardPreferenceStore(DATA / "dashboard_preferences.json")

    LOCKS = DATA / "locks.json"

    def _read(path: Path, default):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return default


    _FILE_LOCK = threading.RLock()


    def _serialized(fn):
        @functools.wraps(fn)
        def run(*args, **kwargs):
            with _FILE_LOCK:
                return fn(*args, **kwargs)
        return run


    def _write(path: Path, obj) -> None:
        scratch = path.with_name(f".{path.name}.{threading.get_ident()}.tmp")
        scratch.write_text(json.dumps(obj, indent=1), encoding="utf-8")
        os.replace(scratch, path)


    def _load_locks() -> dict:
        locks = _read(LOCKS, {})
        return locks if isinstance(locks, dict) else {}


    def _locked(key: str) -> bool:
        return bool(_load_locks().get(key))

    @app.route("/api/dashboard-preferences", methods=["GET", "PATCH"])
    def dashboard_preferences_api():
        try:
            if request.method == "GET":
                return jsonify({"ok": True, "preferences": DASHBOARD_PREFERENCES.get(),
                                "read_only": False})
            body = request.get_json(silent=True) or {}
            if "morning_brief_expanded" not in body:
                return jsonify({"ok": False, "error": "morning_brief_expanded is required"}), 400
            preferences = DASHBOARD_PREFERENCES.set_morning_brief_expanded(
                body["morning_brief_expanded"])
            return jsonify({"ok": True, "preferences": preferences, "read_only": False})
        except DashboardPreferenceError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

    @app.route("/api/locks", methods=["GET", "POST"])
    @_serialized
    def locks_api():
        """Locks are server-side so a lock made on one device holds on every device."""
        locks = _load_locks()
        if request.method == "POST":
            body = request.get_json(silent=True) or {}
            key = str(body.get("key", ""))
            valid = key.startswith("thesis:") and _valid_thesis_key(key)
            if not valid:
                return jsonify({"ok": False, "error": "unknown lock key"}), 400
            locks[key] = bool(body.get("locked"))
            if not locks[key]:
                locks.pop(key, None)
            _write(LOCKS, locks)
        return jsonify({"ok": True, "locks": locks})


    def _valid_thesis_key(key: str) -> bool:
        try:
            clean_ticker(key.split(":", 1)[1])
            return True
        except ValueError:
            return False

    @app.route("/api/allocation/targets", methods=["GET", "POST"])
    @_serialized
    def targets():
        if request.method == "POST":
            body = request.get_json(silent=True) or {}
            clean = {}
            for k, v in (body.get("targets") or {}).items():
                k = str(k).strip().upper()
                if not re.fullmatch(r"[A-Z0-9][A-Z0-9._+=^-]{0,31}", k):
                    continue
                try:
                    pct = float(v.get("pct") if isinstance(v, dict) else v)
                except (TypeError, ValueError):
                    continue
                if 0 <= pct <= 100:
                    clean[k] = {"pct": round(pct, 2),
                                "track": bool(v.get("track", False)) if isinstance(v, dict) else False}
            _write(TARGETS, clean)
            return jsonify({"ok": True, "targets": clean})
        return jsonify({"ok": True, "targets": {k: v for k, v in _read(TARGETS, {}).items()
                                                if not k.startswith("_")}})


    @app.route("/api/allocation/deposits", methods=["GET", "POST"])
    @_serialized
    def deposits():
        rows = _read(DEPOSITS, {}).get("deposits", [])
        if request.method == "POST":
            b = request.get_json(silent=True) or {}
            if "delete_id" in b:
                rows = [r for r in rows if r.get("id") != b["delete_id"]]
            else:
                try:
                    d = datetime.strptime(str(b.get("date", "")), "%Y-%m-%d").date()
                    amt = round(float(b.get("amount_myr")), 2)
                except (ValueError, TypeError):
                    return jsonify({"ok": False, "error": "need date YYYY-MM-DD and a numeric amount"}), 400
                if not math.isfinite(amt) or amt <= 0:
                    return jsonify({"ok": False, "error": "amount must be positive"}), 400
                rows.append({"id": max((r.get("id", 0) for r in rows), default=0) + 1,
                             "date": d.isoformat(), "amount_myr": amt,
                             "note": str(b.get("note", ""))[:120]})
            _write(DEPOSITS, {"deposits": rows})
        rows.sort(key=lambda r: (r.get("date", ""), r.get("id", 0)), reverse=True)
        return jsonify({"ok": True, "deposits": rows,
                        "total_myr": round(sum(r.get("amount_myr", 0) for r in rows), 2),
                        "count": len(rows)})


    @app.route("/api/allocation/wishlist", methods=["GET", "POST"])
    @_serialized
    def wishlist():
        rows = _read(WISHLIST, {}).get("tickers", [])
        if request.method == "POST":
            b = request.get_json(silent=True) or {}
            if b.get("delete"):
                rows = [r for r in rows if r.get("ticker") != str(b["delete"]).upper()]
            elif "alert" in b:
                t = str(b.get("ticker", "")).upper()
                raw = b.get("alert")
                try:
                    price = None if raw in (None, "", False) else round(float(raw), 4)
                except (TypeError, ValueError):
                    return jsonify({"ok": False, "error": "alert must be a number"}), 400
                if price is not None and (not math.isfinite(price) or price <= 0):
                    return jsonify(ok=False, error="Enter a positive target price."), 400
                for r in rows:
                    if r.get("ticker") == t:
                        if price is None:
                            r.pop("alert_price", None); r.pop("hit_at", None)
                        else:
                            if r.get("alert_price") != price:
                                r.pop("hit_at", None)
                            r["alert_price"] = price
            else:
                t = str(b.get("ticker", "")).strip().upper()
                if not re.fullmatch(r"[A-Z0-9][A-Z0-9._+=^-]{0,31}", t):
                    return jsonify({"ok": False, "error": "not a valid ticker"}), 400
                if t not in [r.get("ticker") for r in rows]:
                    rows.append({"ticker": t, "added": datetime.now().date().isoformat()})
            _write(WISHLIST, {"tickers": rows})
        return jsonify({"ok": True, "tickers": rows})


    @app.route("/api/allocation/prompt-watchlist", methods=["GET", "POST"])
    def prompt_watchlist():
        """Edit the names shown in the morning prompt as watched but not owned."""
        try:
            if request.method == "POST":
                body = request.get_json(silent=True) or {}
                if body.get("delete"):
                    PROMPT_WATCHLIST.delete(body["delete"])
                elif body.get("ticker"):
                    PROMPT_WATCHLIST.add(body["ticker"])
                else:
                    return jsonify({"ok": False, "error": "ticker is required"}), 400
            tickers = PROMPT_WATCHLIST.list_tickers()
        except PromptWatchlistError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 503

        owned = set(holdings())
        want_to_add = {str(row.get("ticker", "")).upper()
                       for row in _read(WISHLIST, {}).get("tickers", [])}
        available = [ticker for ticker in tickers
                     if ticker not in owned and ticker not in want_to_add]
        return jsonify({"ok": True, "tickers": tickers, "available": available})
