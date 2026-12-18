"""Local research, notes and prompt routes."""
import json
import re
import threading
from datetime import datetime, timedelta

from flask import Flask, jsonify, render_template, request
from markupsafe import Markup

from custom_prompts import (CustomPromptError, CustomPromptStore,
                            CustomPromptStoreError, framework_prompt_bodies)
from dashboard_preferences import DashboardPreferenceError, DashboardPreferenceStore
from macro_notes import MacroNoteError, MacroNoteStore, MacroNoteStoreError
from prompt_watchlist import PromptWatchlistError, PromptWatchlistStore
from thesis_store import RevisionConflict, StoreCorruptionError, ThesisStore, clean_ticker, normalize_template, render_notes
import brief_history


def register(app, data_dir, holdings):
    DATA = data_dir
    DASHBOARD_PREFERENCES = DashboardPreferenceStore(DATA / "dashboard_preferences.json")
    PROMPT_WATCHLIST = PromptWatchlistStore(DATA / "prompt_watchlist.json")
    THESES = ThesisStore(DATA / "theses.json")
    CUSTOM_PROMPTS = CustomPromptStore(DATA / "custom_prompts.json")
    MACRO_NOTES = MacroNoteStore(DATA / "macro_notes.json")

    def _locked(key):
        path = DATA / "locks.json"
        return bool(path.exists() and json.loads(path.read_text(encoding="utf-8")).get(key))

    def _ticker_summary(ticker):
        rows = [p for p in app.config.get("POSITION_ROWS", list)() if p["symbol"] == ticker]
        if len(rows) != 1:
            return {}
        p = rows[0]
        out = {"change_pct": None, "currency": p["currency"]}
        out["position"] = {"value": float(p["market_value"]), "pl_pct": None,
                           "pct": float(p["weight_pct"]) if p.get("weight_pct") else None}
        if p.get("current_price"):
            out.update(price=float(p["current_price"]), price_note="CSV")
        return out

    @app.template_filter("human_time")
    def _human_time(value):
        try:
            d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return value
        if d.tzinfo:
            d = d.astimezone()
        return f"{d.day} {d:%b %Y}, {d:%I:%M %p}".replace(", 0", ", ")

    @app.template_filter("thesis_notes")
    def _thesis_notes(value):
        return Markup(render_notes(value))


    @app.route("/thesis/<ticker>")
    def thesis_page(ticker: str):
        try:
            ticker = clean_ticker(ticker)
            thesis, history = THESES.get_thesis(ticker)
        except ValueError:
            return "Not a valid ticker", 404
        try:
            framework_prompts = framework_prompt_bodies(CUSTOM_PROMPTS.list_prompts())
        except CustomPromptStoreError:
            framework_prompts = {"tom_nash": "", "everything_money": ""}
        return render_template(
            "thesis.html", ticker=ticker, thesis=thesis, history=history, summary=_ticker_summary(ticker),
            thesis_template=THESES.get_template(), read_only=False, source="Local",
            lock_key=f"thesis:{ticker}", locked=_locked(f"thesis:{ticker}"),
            framework_prompts=framework_prompts,
        )


    @app.route("/tickers")
    def tickers_page():
        try:
            rows, warning = THESES.written(), None
        except StoreCorruptionError as exc:
            rows, warning = [], str(exc)
        held = set(holdings())
        return render_template("tickers.html", rows=rows, held=held, warning=warning)
    @app.route("/thesis/template")
    def thesis_template_page():
        return render_template(
            "thesis_template.html", thesis_template=THESES.get_template(), read_only=False,
        )


    @app.route("/api/thesis/<ticker>", methods=["GET", "POST"])
    def thesis_api(ticker: str):
        try:
            ticker = clean_ticker(ticker)
            if request.method == "POST":
                body = request.get_json(silent=True) or {}
                if _locked(f"thesis:{ticker}") and not body.get("force"):
                    return jsonify({"ok": False, "locked": True,
                                    "error": "This thesis is locked — confirm to change it"}), 409
                thesis, history = THESES.save_thesis(ticker, body.get("thesis"))
            else:
                thesis, history = THESES.get_thesis(ticker)
            return jsonify({
                "ok": True, "ticker": ticker, "thesis": thesis, "history": history,
                "template": THESES.get_template(), "read_only": False,
                "source": "Local",
            })
        except RevisionConflict as exc:
            return jsonify({"ok": False, "error": str(exc), "conflict": True}), 409
        except (ValueError, StoreCorruptionError) as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400


    @app.route("/api/investment-statuses", methods=["GET", "POST"])
    def investment_statuses_api():
        if request.method == "GET":
            try:
                return jsonify({"ok": True, "statuses": THESES.list_investment_statuses(),
                                "options": THESES.get_template()["investment_status_options"],
                                "read_only": False, "source": "Local"})
            except StoreCorruptionError as exc:
                return jsonify({"ok": False, "error": str(exc)}), 400
        body = request.get_json(silent=True) or {}
        try:
            ticker = clean_ticker(body.get("ticker"))
            if _locked(f"thesis:{ticker}") and not body.get("force"):
                return jsonify({"ok": False, "locked": True,
                                "error": "This thesis is locked — unlock it before changing its status"}), 409
            thesis = THESES.set_investment_status(ticker, body.get("status"))
            return jsonify({"ok": True, "ticker": ticker, "status": thesis["investment_status"],
                            "thesis": thesis, "read_only": False, "source": "Local"})
        except (ValueError, StoreCorruptionError) as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400


    @app.route("/api/thesis/<ticker>/view-state", methods=["PATCH"])
    def thesis_view_state_api(ticker: str):
        body = request.get_json(silent=True) or {}
        try:
            ticker = clean_ticker(ticker)
            thesis = THESES.set_view_state(ticker, body.get("key"), body.get("expanded"))
            return jsonify({"ok": True, "ticker": ticker, "thesis": thesis,
                            "read_only": False, "source": "Local"})
        except (ValueError, StoreCorruptionError) as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400


    @app.route("/api/thesis/<ticker>/restore", methods=["POST"])
    def thesis_restore_api(ticker: str):
        try:
            body = request.get_json(silent=True) or {}
            ticker = clean_ticker(ticker)
            if _locked(f"thesis:{ticker}") and not body.get("force"):
                return jsonify({"ok": False, "locked": True,
                                "error": "This thesis is locked — confirm to change it"}), 409
            index = int(body.get("history_index"))
            thesis, history = THESES.restore(ticker, index, body.get("base_revision"))
            return jsonify({"ok": True, "ticker": ticker, "thesis": thesis,
                            "history": history, "template": THESES.get_template(),
                            "read_only": False, "source": "Local"})
        except RevisionConflict as exc:
            return jsonify({"ok": False, "error": str(exc), "conflict": True}), 409
        except (TypeError, ValueError, StoreCorruptionError) as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400


    @app.route("/api/thesis-template", methods=["GET", "POST"])
    def thesis_template_api():
        try:
            body = request.get_json(silent=True) or {}
            if request.method == "POST":
                old_statuses = THESES.list_investment_statuses()
                normalized = normalize_template(body.get("template"))
                new_labels = {row["label"] for row in normalized.get("investment_status_options", [])}
                rename = body.get("rename_status") or {}
                source = str(rename.get("from") or "")
                target = str(rename.get("to") or "")
                affected = [ticker for ticker, status in old_statuses.items()
                            if status and (target if status == source and source not in new_labels and target in new_labels
                                           else status if status in new_labels else "") != status]
                locked = [ticker for ticker in affected if _locked(f"thesis:{ticker}")]
                if locked:
                    return jsonify({"ok": False, "locked": True,
                                    "error": "Unlock assigned theses before changing these labels: " + ", ".join(locked)}), 409
                template = THESES.save_template(body.get("template"), body.get("rename_status"))
            else:
                template = THESES.get_template()
            return jsonify({"ok": True, "template": template, "read_only": False,
                            "source": "Local"})
        except (ValueError, StoreCorruptionError) as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
    _BRIEF_READ_PATH = DATA / "brief_read.json"
    _BRIEF_READ_LOCK = threading.Lock()


    def _load_brief_entries() -> dict:
        return brief_history.load(_BRIEF_READ_PATH)


    def _save_brief_entries(entries: dict) -> dict:
        return brief_history.save(_BRIEF_READ_PATH, entries)


    def _brief_history_days() -> list:
        """Last 7 days including today, oldest first, with read flags."""
        today = datetime.now().date()
        read = brief_history.read_set(_load_brief_entries())
        days = []
        for i in range(6, -1, -1):
            d = today - timedelta(days=i)
            iso = d.isoformat()
            days.append({
                "date": iso,
                "label": d.strftime("%a %d %b"),
                "read": iso in read,
                "is_today": i == 0,
            })
        return days


    def _brief_history_block() -> str:
        """Coverage-window override so ChatGPT only briefs what is NEW since last read."""
        days = _brief_history_days()
        today = days[-1]
        read_dates = [d for d in days if d["read"]]
        unread = [d for d in days if not d["read"]]
        fmt = lambda d: datetime.strptime(d, "%Y-%m-%d").strftime("%a %d %b %Y")
        if today["read"]:
            return (
                "BRIEFING HISTORY — what I have already read (auto-tracked, I tick days after reading):\n"
                f"  - I already marked TODAY ({fmt(today['date'])}) as READ — this is a second run the same day.\n"
                "  - COVERAGE RULE: report ONLY what is NEW since my earlier read today (after-hours, overnight, fresh filings).\n"
                "    Do NOT re-brief anything already covered. For each item say NEW vs UPDATE in the detail line.\n"
                '  - If I explicitly write \"brief me on <date>\", ignore this and brief that date instead.'
            )
        if not read_dates:
            return (
                "BRIEFING HISTORY — what I have already read (auto-tracked, I tick days after reading):\n"
                "  - No read record in the last 7 days — assume I missed everything.\n"
                "  - COVERAGE RULE: catch me up on DISTINCT developments since "
                f"{fmt(unread[0]['date'])} (7-day window), deduplicated. Do NOT repeat the same story across days — "
                "one home per unique story, note which day it broke.\n"
                '  - If I explicitly write \"brief me on <date>\", ignore this and brief that date instead.'
            )
        last_read = max(read_dates, key=lambda d: d["date"])
        unread_after = [d for d in days if d["date"] > last_read["date"]]
        unread_labels = ", ".join(fmt(d["date"]) for d in unread_after)
        if len(unread_after) == 1 and unread_after[0]["is_today"]:
            return (
                "BRIEFING HISTORY — what I have already read (auto-tracked, I tick days after reading):\n"
                f"  - Last brief I marked READ: {fmt(last_read['date'])}.\n"
                f"  - NOT YET READ: TODAY ({fmt(today['date'])}) only — I am caught up.\n"
                "  - COVERAGE RULE: cover the last 24 hours only. Do NOT re-brief anything from "
                f"{fmt(last_read['date'])} unless 1-line context for a developing story. Weekend with no US session: "
                "say so in one line, do not pad.\n"
                '  - If I explicitly write \"brief me on <date>\", ignore this and brief that date instead.'
            )
        return (
            "BRIEFING HISTORY — what I have already read (auto-tracked, I tick days after reading):\n"
            f"  - Last brief I marked READ: {fmt(last_read['date'])}.\n"
            f"  - NOT YET READ (cover these): {unread_labels}.\n"
            "  - COVERAGE RULE: brief ONLY what is NEW since "
            f"{fmt(last_read['date'])} close. Do NOT re-brief {fmt(last_read['date'])} content unless 1-line context "
            "for a developing story. For each item say NEW vs UPDATE in the detail line. If a weekend day had no US "
            "session and no material weekend news, say so in one line, do not pad or invent moves.\n"
            '  - If I explicitly write \"brief me on <date>\", ignore this and brief that date instead.'
        )



    def _build_morning_prompt(mode="search"):
        task = ("Use only the news pasted below. Flag missing dates and unsupported claims."
                if mode == "paste" else
                "Search current sources for market news. Cite each source with its date and a direct link.")
        owned = set(holdings())
        wishlist = DATA / "want_to_add.json"
        entries = json.loads(wishlist.read_text(encoding="utf-8")).get("tickers", []) if wishlist.exists() else []
        planned = {row["ticker"] for row in entries} - owned
        try:
            watching = set(PROMPT_WATCHLIST.list_tickers()) - owned - planned
        except PromptWatchlistError:
            watching = set()
        return "\n\n".join([
            f"Write a morning market briefing for {datetime.now():%Y-%m-%d}. {task}",
            _brief_history_block(),
            "Imported positions: " + (", ".join(sorted(owned)) or "none"),
            "Want to add: " + (", ".join(sorted(planned)) or "none"),
            "Research watchlist: " + (", ".join(sorted(watching)) or "none"),
            "Start with market context, volatility, sector moves and the economic calendar. "
            "Then cover material company news and upcoming earnings for the symbols above. "
            "Separate confirmed developments from speculation and identify which events still need verification."
        ]) + ("\n\nNews to analyse:\n" if mode == "paste" else "")


    def _split_morning_prompt(prompt: str) -> tuple[str, str]:
        """Split the generated brief at the nearest paragraph to half its size."""
        boundaries = [match.end() for match in re.finditer(r"\n[ \t]*\n", prompt)]
        cut = min(boundaries, key=lambda position: abs(position - len(prompt) // 2)) if boundaries else len(prompt) // 2
        first = prompt[:cut].strip()
        second = prompt[cut:].strip()
        return (
            first + "\n\nIMPORTANT: This is Part 1 of 2. I will send Part 2 in my next message in this same chat. Do not research or write the brief yet. Reply only: Ready for Part 2.",
            "MORNING BRIEF — PART 2 OF 2\nUse Part 1 already in this conversation together with the rest below. Now carry out the complete brief, following the instructions from both parts. If Part 1 is not present, ask me to send it first.\n\n" + second,
        )


    def _morning_prompt_parts(mode: str = "search") -> tuple[str, str]:
        return _split_morning_prompt(_build_morning_prompt(mode))


    @app.route("/prompt")
    def prompt_page():
        try:
            custom_prompts = CUSTOM_PROMPTS.list_prompts()
            custom_warning = None
        except CustomPromptStoreError as exc:
            custom_prompts = []
            custom_warning = f"{exc}. Prompt editing is disabled until this is fixed."
        try:
            morning_brief_expanded = DASHBOARD_PREFERENCES.get()["morning_brief_expanded"]
            preference_read_only = False
        except DashboardPreferenceError:
            morning_brief_expanded = True
            preference_read_only = True
        prompt_search = _build_morning_prompt("search")
        prompt_paste = _build_morning_prompt("paste")
        search_parts = _split_morning_prompt(prompt_search)
        paste_parts = _split_morning_prompt(prompt_paste)
        return render_template("prompt.html",
                               prompt_search_full=prompt_search,
                               prompt_paste_full=prompt_paste,
                               prompt_search_1=search_parts[0], prompt_search_2=search_parts[1],
                               prompt_paste_1=paste_parts[0], prompt_paste_2=paste_parts[1],
                               custom_prompts=custom_prompts,
                               custom_prompts_read_only=bool(custom_warning),
                               custom_prompts_warning=custom_warning,
                               morning_brief_expanded=morning_brief_expanded,
                               preference_read_only=preference_read_only)


    @app.route("/notes", defaults={"kind": "macro-notes"})
    def notes_page(kind: str):
        try:
            notes = MACRO_NOTES.list_notes()
            warning = None
        except MacroNoteStoreError as exc:
            notes = []
            warning = f"{exc}. Note editing is disabled until this is fixed."
        return render_template("macro_notes.html", notes=notes, kind=kind,
                               read_only=bool(warning), warning=warning)


    @app.route("/api/prompt")
    def api_prompt():
        from flask import Response
        mode = request.args.get("mode", "search")
        part = request.args.get("part")
        if request.args.get("bundle") == "1":
            prompt = _build_morning_prompt(mode)
            return jsonify({"full": prompt, "parts": _split_morning_prompt(prompt)})
        if part in ("1", "2"):
            return Response(_morning_prompt_parts(mode)[int(part) - 1], mimetype="text/plain")
        return Response(_build_morning_prompt(mode), mimetype="text/plain")


    @app.route("/api/custom-prompts", methods=["GET", "POST"])
    def custom_prompts_api():
        """User-authored prompts. Name + arbitrary text; no content restrictions."""
        if request.method == "GET":
            try:
                return jsonify({"ok": True, "prompts": CUSTOM_PROMPTS.list_prompts(),
                                "read_only": False})
            except CustomPromptStoreError as exc:
                return jsonify({"ok": False, "error": str(exc)}), 400
        body = request.get_json(silent=True) or {}
        try:
            prompt = CUSTOM_PROMPTS.create(body.get("name"), body.get("body"))
        except CustomPromptError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        return jsonify({"ok": True, "prompt": prompt, "prompts": CUSTOM_PROMPTS.list_prompts(),
                        "read_only": False})


    @app.route("/api/custom-prompts/order", methods=["PUT"])
    def custom_prompts_order_api():
        body = request.get_json(silent=True) or {}
        try:
            prompts = CUSTOM_PROMPTS.reorder(body.get("ids"))
            return jsonify({"ok": True, "prompts": prompts, "read_only": False})
        except CustomPromptError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400


    @app.route("/api/custom-prompts/<prompt_id>", methods=["PUT", "DELETE"])
    def custom_prompt_api(prompt_id: str):
        try:
            if request.method == "PUT":
                body = request.get_json(silent=True) or {}
                prompt = CUSTOM_PROMPTS.update(prompt_id, body.get("name"), body.get("body"))
                return jsonify({"ok": True, "prompt": prompt,
                                "prompts": CUSTOM_PROMPTS.list_prompts(), "read_only": False})
            if not CUSTOM_PROMPTS.delete(prompt_id):
                return jsonify({"ok": False, "error": "prompt not found"}), 404
            return jsonify({"ok": True, "prompts": CUSTOM_PROMPTS.list_prompts(),
                            "read_only": False})
        except KeyError:
            return jsonify({"ok": False, "error": "prompt not found"}), 404
        except CustomPromptError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400


    @app.route('/api/macro-notes', methods=["GET", "POST"])
    def macro_notes_api():
        store = MACRO_NOTES
        if request.method == "GET":
            try:
                return jsonify({"ok": True, "notes": store.list_notes(),
                                "read_only": False})
            except MacroNoteStoreError as exc:
                return jsonify({"ok": False, "error": str(exc)}), 400
        body = request.get_json(silent=True) or {}
        try:
            note = store.create(body.get("heading"), body.get("content"))
        except MacroNoteError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        return jsonify({"ok": True, "note": note, "notes": store.list_notes(),
                        "read_only": False})


    @app.route('/api/macro-notes/<note_id>', methods=["PUT", "PATCH", "DELETE"])
    def macro_note_api(note_id: str):
        store = MACRO_NOTES
        try:
            if request.method == "PUT":
                body = request.get_json(silent=True) or {}
                note = store.update(note_id, body.get("heading"), body.get("content"))
                return jsonify({"ok": True, "note": note,
                                "notes": store.list_notes(), "read_only": False})
            if request.method == "PATCH":
                body = request.get_json(silent=True) or {}
                note = store.set_expanded(note_id, body.get("expanded") is True)
                return jsonify({"ok": True, "note": note,
                                "notes": store.list_notes(), "read_only": False})
            if not store.delete(note_id):
                return jsonify({"ok": False, "error": "note not found"}), 404
            return jsonify({"ok": True, "notes": store.list_notes(),
                            "read_only": False})
        except KeyError:
            return jsonify({"ok": False, "error": "note not found"}), 404
        except MacroNoteError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400


    @app.route("/api/prompt/history", methods=["GET", "POST"])
    def prompt_history():
        with _BRIEF_READ_LOCK:
            entries = _load_brief_entries()
            if request.method == "POST":
                body = request.get_json(silent=True) or {}
                date = str(body.get("date", ""))[:10]
                try:
                    datetime.strptime(date, "%Y-%m-%d")
                except ValueError:
                    return jsonify({"ok": False, "error": "date must be YYYY-MM-DD"}), 400
                entries[date] = {"read": bool(body.get("read")),
                                 "at": brief_history.now_stamp()}
                entries = _save_brief_entries(entries)
            return jsonify({"ok": True, "days": _brief_history_days()})
