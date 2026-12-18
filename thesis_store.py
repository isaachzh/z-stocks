from __future__ import annotations

import copy
import html
import json
import os
import re
import shutil
import threading
import uuid
from datetime import datetime
from pathlib import Path


DEFAULT_TEMPLATE = {
    "sections": [
        "What does the company do?",
        "Why is this a good business?",
        "What is it worth?",
        "Buy, wait, or hold?",
        "What would prove me wrong?",
    ],
    "thesis_statuses": ["Intact", "Watch", "Broken"],
    "position_statuses": [
        "Researching",
        "Waiting for Improvement",
        "Ready",
        "Holding",
        "Exit",
    ],
    "valuation_suggestions": [
        "Estimated fair value",
        "Expected annual return",
        "Low value",
        "Base value",
        "High value",
        "Valuation date",
        "Confidence",
        "Time horizon",
    ],
}

# Fixed worksheet sections are added to every ticker's existing thesis. The answers
# remain user-written; these are labels and blank prompts, not calculated analysis.
FRAMEWORK_SECTIONS = (
    {
        "id": "framework-tom-nash-five-gates",
        "title": "Tom Nash — 5 Gates",
        "body": "",
    },
    {
        "id": "framework-everything-money-eight-pillars",
        "title": "Everything Money — 8 Pillars",
        "body": "",
    },
)

# These exact worksheet bodies were added automatically in earlier versions. Clear
# only those untouched defaults; preserve any framework text the user has replaced.
_LEGACY_FRAMEWORK_DEFAULTS = {
    "framework-tom-nash-five-gates": (
        "- **Gate 1 — No BS Rule** (2 of 3 needed): 3-year revenue growing ___; "
        "positive TTM FCF ___; cash greater than total debt ___; result ___/3, ___/25.\n"
        "- **Gate 2 — Rule of 40**: revenue growth ___% + FCF margin ___% = ___; "
        "tier and score ___/25.\n"
        "- **Gate 3 — Moat**: engineering ___; brand ___; data ___; switching costs ___; "
        "network effects ___; scale/cost advantage ___; evidence and score ___/25.\n"
        "- **Gate 4 — CEO Filter**: founder/tenure ___; execution record ___; ownership ___; "
        "vision ___; communication ___; score ___/25.\n"
        "- **Gate 5 — Mispricing**: market thinks ___; reality ___; catalyst ___; "
        "5-year bear-case upside ___%; tier and score ___/25.\n"
        "- **Total**: ___/125. FCF/net-income quality check (supporting only): ___."
    ),
    "framework-everything-money-eight-pillars": (
        "- **P1 — 5-year P/E**: value ___; limit ___; result ___.\n"
        "- **P2 — 5-year ROIC**: value ___%; target >9%; result ___.\n"
        "- **P3 — Revenue growth**: now ___; 5 years ago ___; result ___.\n"
        "- **P4 — Net-income growth**: now ___; 5 years ago ___; result ___.\n"
        "- **P5 — Shares decreasing**: change over 5 years ___%; result ___.\n"
        "- **P6 — Long-term liabilities / average 5-year FCF**: ___×; limit <5×; result ___.\n"
        "- **P7 — FCF growth**: now ___; 5 years ago ___; result ___.\n"
        "- **P8 — 5-year P/FCF**: value ___; ROIC-adjusted limit ___; result ___.\n"
        "- **Total**: ___/8 passing; ___/25. 5-year FCF/net-income cross-check: ___."
    ),
}
_EMPTY_FRAMEWORK_MARKERS = {"**\n**"}
THESIS_VIEW_KEYS = {"notes", "thesis", "tom_nash", "valuation", "everything_money", "companies"}
DEFAULT_INVESTMENT_STATUS_OPTIONS = [
    {"label": "Buy now", "color": "#16a34a"},
    {"label": "Hold", "color": "#d97706"},
    {"label": "Not yet", "color": "#dc2626"},
]
INVESTMENT_STATUSES = {row["label"] for row in DEFAULT_INVESTMENT_STATUS_OPTIONS}

_TICKER_RE = re.compile(r"^[A-Z0-9][A-Z0-9._+=^-]{0,31}$")
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_ITALIC_RE = re.compile(r"(?<!\*)\*([^*]+?)\*(?!\*)")
_UNDERLINE_RE = re.compile(r"\[\[u\]\](.*?)\[\[/u\]\]")
_HIGHLIGHT_RE = re.compile(r"==(.+?)==")
# Only named colors become markup; user-authored HTML remains escaped by render_notes.
_COLOR_RE = re.compile(r"\[\[(red|orange|green|blue|purple)\]\](.*?)\[\[/color\]\]")
# Display only, the saved text never changes. "Label: text" at the
# start of a bullet or a short line shows the label bold, his note style; a short line ending in ":" shows as a lead-in.
_LABEL_RE = re.compile(r"^([^:*=\[\]|`]{2,48}?):\s+(?=\S)")
_LEAD_RE = re.compile(r"^([^:*=\[\]|`]{3,60}):$")
_ITALIC_LABEL_RE = re.compile(r"^\*([^*:]{2,48}):\*\s+(?=\S)")   # *Debt:* text -> a bold label too


class RevisionConflict(ValueError):
    pass


class StoreCorruptionError(RuntimeError):
    pass


def clean_ticker(value: str) -> str:
    ticker = str(value or "").strip().upper()
    if not _TICKER_RE.fullmatch(ticker):
        raise ValueError("not a valid ticker")
    return ticker


def _clean_text(value, limit: int) -> str:
    return str(value or "").replace("\x00", "")[:limit].strip()


def _clean_labels(values, fallback) -> list[str]:
    labels = []
    for value in values if isinstance(values, list) else []:
        label = _clean_text(value, 80)
        if label and label not in labels:
            labels.append(label)
    return labels or list(fallback)


def _clean_investment_status_options(values) -> list[dict]:
    if not isinstance(values, list):
        return copy.deepcopy(DEFAULT_INVESTMENT_STATUS_OPTIONS)
    options = []
    known = set()
    for raw in values if isinstance(values, list) else []:
        if not isinstance(raw, dict):
            continue
        label = _clean_text(raw.get("label"), 20)
        color = str(raw.get("color") or "").strip().lower()
        if (not label or label.casefold() in known
                or not re.fullmatch(r"#[0-9a-f]{6}", color)):
            continue
        options.append({"label": label, "color": color})
        known.add(label.casefold())
        if len(options) >= 23:
            break
    return options


def normalize_template(payload) -> dict:
    payload = payload if isinstance(payload, dict) else {}
    sections = _clean_labels(payload.get("sections"), DEFAULT_TEMPLATE["sections"])
    return {
        "sections": sections[:100],
        "thesis_statuses": _clean_labels(
            payload.get("thesis_statuses"), DEFAULT_TEMPLATE["thesis_statuses"]
        )[:30],
        "position_statuses": _clean_labels(
            payload.get("position_statuses"), DEFAULT_TEMPLATE["position_statuses"]
        )[:30],
        "valuation_suggestions": _clean_labels(
            payload.get("valuation_suggestions"), DEFAULT_TEMPLATE["valuation_suggestions"]
        )[:50],
        "investment_status_options": _clean_investment_status_options(
            payload.get("investment_status_options")
        ),
    }


def new_thesis(ticker: str, template: dict) -> dict:
    ticker = clean_ticker(ticker)
    template = normalize_template(template)
    return {
        "ticker": ticker,
        "revision": 0,
        "thesis_status": template["thesis_statuses"][0],
        "position_status": template["position_statuses"][0],
        "investment_status": "",
        "sections": [
            {"id": uuid.uuid4().hex, "title": title, "body": ""}
            for title in template["sections"]
        ],
        "notes": [],
        "companies": [],
        "valuations": [],
        "view_state": {},
        "updated_at": None,
    }


def normalize_thesis(ticker: str, payload, template: dict) -> dict:
    ticker = clean_ticker(ticker)
    payload = payload if isinstance(payload, dict) else {}
    template = normalize_template(template)
    sections = []
    total_body = 0
    for raw in payload.get("sections", []) if isinstance(payload.get("sections"), list) else []:
        if not isinstance(raw, dict):
            continue
        title = _clean_text(raw.get("title"), 120)
        body = _clean_text(raw.get("body"), 200_000)
        section_id = _clean_text(raw.get("id"), 64) or uuid.uuid4().hex
        if not title:
            # A cleared heading used to drop the section AND its text, with "saved" shown.
            # Only a fully empty row is a deletion; otherwise keep the text under a heading.
            default = next((f["title"] for f in FRAMEWORK_SECTIONS if f["id"] == section_id), "")
            if not body and not default:
                continue
            title = default or "Untitled"
        if (_LEGACY_FRAMEWORK_DEFAULTS.get(section_id) == body
                or (section_id in _LEGACY_FRAMEWORK_DEFAULTS
                    and body in _EMPTY_FRAMEWORK_MARKERS)):
            body = ""
        total_body += len(body)
        if total_body > 1_000_000:
            raise ValueError("thesis is too large")
        sections.append({
            "id": section_id,
            "title": title,
            "body": body,
        })
        if len(sections) >= 102:
            break

    section_ids = {row["id"] for row in sections}
    for framework in FRAMEWORK_SECTIONS:
        if framework["id"] not in section_ids:
            sections.append(dict(framework))

    notes = []
    for raw in payload.get("notes", []) if isinstance(payload.get("notes"), list) else []:
        if not isinstance(raw, dict):
            continue
        title = _clean_text(raw.get("title"), 120)
        body = _clean_text(raw.get("body"), 200_000)
        if not title and not body:
            continue
        total_body += len(body)
        if total_body > 1_000_000:
            raise ValueError("thesis is too large")
        notes.append({
            "id": _clean_text(raw.get("id"), 64) or uuid.uuid4().hex,
            "title": title,
            "body": body,
        })
        if len(notes) >= 200:
            break

    allowed_view_keys = (THESIS_VIEW_KEYS
                         | {f"section:{row['id']}" for row in sections}
                         | {f"note:{row['id']}" for row in notes})
    raw_view_state = payload.get("view_state")
    view_state = {
        key: value for key, value in raw_view_state.items()
        if key in allowed_view_keys and isinstance(value, bool)
    } if isinstance(raw_view_state, dict) else {}

    companies = []
    company_tickers = set()
    for raw in payload.get("companies", []) if isinstance(payload.get("companies"), list) else []:
        if not isinstance(raw, dict):
            continue
        try:
            company_ticker = clean_ticker(raw.get("ticker"))
        except ValueError:
            continue
        if company_ticker in company_tickers:
            continue
        company_tickers.add(company_ticker)
        companies.append({
            "ticker": company_ticker,
            "name": _clean_text(raw.get("name"), 120) or company_ticker,
        })
        if len(companies) >= 200:
            break

    valuations = []
    for raw in payload.get("valuations", []) if isinstance(payload.get("valuations"), list) else []:
        if not isinstance(raw, dict):
            continue
        label = _clean_text(raw.get("label"), 80)
        value = _clean_text(raw.get("value"), 500)
        if label:
            valuations.append({
                "id": _clean_text(raw.get("id"), 64) or uuid.uuid4().hex,
                "label": label,
                "value": value,
            })
        if len(valuations) >= 50:
            break

    thesis_status = _clean_text(payload.get("thesis_status"), 80)
    position_status = _clean_text(payload.get("position_status"), 80)
    investment_status = _clean_text(payload.get("investment_status"), 20)
    valid_investment_statuses = {
        row["label"] for row in template.get(
            "investment_status_options", DEFAULT_INVESTMENT_STATUS_OPTIONS
        )
    }
    if investment_status not in valid_investment_statuses:
        investment_status = ""
    return {
        "ticker": ticker,
        "revision": int(payload.get("revision") or 0),
        "thesis_status": thesis_status or template["thesis_statuses"][0],
        "position_status": position_status or template["position_statuses"][0],
        "investment_status": investment_status,
        "sections": sections,
        "notes": notes,
        "companies": companies,
        "valuations": valuations,
        "view_state": view_state,
        "updated_at": payload.get("updated_at"),
    }


def _thesis_content(thesis: dict) -> dict:
    return {
        "ticker": thesis.get("ticker"),
        "thesis_status": thesis.get("thesis_status"),
        "position_status": thesis.get("position_status"),
        "investment_status": thesis.get("investment_status", ""),
        "sections": [
            {"title": row.get("title"), "body": row.get("body")}
            for row in thesis.get("sections", [])
        ],
        "notes": [
            {"title": row.get("title"), "body": row.get("body")}
            for row in thesis.get("notes", [])
        ],
        "companies": [
            {"ticker": row.get("ticker"), "name": row.get("name")}
            for row in thesis.get("companies", [])
        ],
        "valuations": [
            {"label": row.get("label"), "value": row.get("value")}
            for row in thesis.get("valuations", [])
        ],
    }


class ThesisStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.backup_path = self.path.with_suffix(self.path.suffix + ".bak")
        self._lock = threading.RLock()

    def _empty(self) -> dict:
        return {
            "schema_version": 1,
            "template": normalize_template(DEFAULT_TEMPLATE),
            "theses": {},
            "history": {},
        }

    def _load_unlocked(self) -> dict:
        found_file = False
        for path in (self.path, self.backup_path):
            found_file = found_file or path.exists()
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    continue
                raw.setdefault("theses", {})
                raw.setdefault("history", {})
                raw["template"] = normalize_template(raw.get("template"))
                return raw
            except Exception:
                continue
        if found_file:
            raise StoreCorruptionError("thesis store and backup are unreadable; refusing to overwrite them")
        return self._empty()

    def load(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._load_unlocked())

    def _write_unlocked(self, store: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(self.path.suffix + ".tmp")
        with temp.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(store, handle, indent=2, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        if self.path.exists():
            try:
                json.loads(self.path.read_text(encoding="utf-8"))
                shutil.copy2(self.path, self.backup_path)
            except Exception:
                pass
        os.replace(temp, self.path)

    def get_template(self) -> dict:
        return self.load()["template"]

    def save_template(self, payload, rename_status=None) -> dict:
        with self._lock:
            store = self._load_unlocked()
            new_template = normalize_template(payload)
            new_labels = {row["label"] for row in new_template["investment_status_options"]}
            rename_from = str((rename_status or {}).get("from") or "")
            rename_to = str((rename_status or {}).get("to") or "")
            for ticker, raw in store["theses"].items():
                assigned = str((raw or {}).get("investment_status") or "")
                rename_applies = (rename_from and assigned == rename_from
                                  and rename_from not in new_labels and rename_to in new_labels)
                replacement = rename_to if rename_applies else assigned
                if assigned and replacement != assigned and replacement not in new_labels:
                    replacement = ""
                elif assigned and assigned not in new_labels and replacement == assigned:
                    replacement = ""
                if replacement == assigned:
                    continue
                previous = copy.deepcopy(raw)
                history = store["history"].setdefault(ticker, [])
                history.append({"saved_at": raw.get("updated_at"), "thesis": previous})
                del history[:-20]
                thesis = normalize_thesis(ticker, raw, store["template"])
                thesis["investment_status"] = replacement
                thesis["revision"] = int((raw or {}).get("revision") or 0) + 1
                thesis["updated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
                store["theses"][ticker] = thesis
            store["template"] = new_template
            self._write_unlocked(store)
            return copy.deepcopy(store["template"])

    def get_thesis(self, ticker: str) -> tuple[dict, list[dict]]:
        ticker = clean_ticker(ticker)
        with self._lock:
            store = self._load_unlocked()
            raw = store["theses"].get(ticker)
            thesis = normalize_thesis(
                ticker, raw if raw is not None else new_thesis(ticker, store["template"]),
                store["template"],
            )
            history = copy.deepcopy(store["history"].get(ticker, []))
            return thesis, history

    def save_thesis(self, ticker: str, payload) -> tuple[dict, list[dict]]:
        ticker = clean_ticker(ticker)
        with self._lock:
            store = self._load_unlocked()
            current = store["theses"].get(ticker)
            source = dict(payload) if isinstance(payload, dict) else {}
            if "view_state" not in source:
                source["view_state"] = (current or {}).get("view_state", {})
            thesis = normalize_thesis(ticker, source, store["template"])
            history = store["history"].setdefault(ticker, [])
            expected_revision = thesis.get("revision", 0)
            current_revision = int((current or {}).get("revision") or 0)
            if current:
                if _thesis_content(thesis) == _thesis_content(current):
                    return copy.deepcopy(current), copy.deepcopy(history)
            if expected_revision != current_revision:
                raise RevisionConflict(
                    f"This thesis changed after you opened it (revision {current_revision}). Reload before saving."
                )
            if current:
                history.append({
                    "saved_at": current.get("updated_at"),
                    "thesis": current,
                })
                del history[:-20]
            thesis["revision"] = current_revision + 1
            thesis["updated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
            store["theses"][ticker] = thesis
            self._write_unlocked(store)
            return copy.deepcopy(thesis), copy.deepcopy(history)

    def set_view_state(self, ticker: str, key: str, expanded: bool) -> dict:
        ticker = clean_ticker(ticker)
        if not isinstance(key, str) or len(key) > 128:
            raise ValueError("unknown thesis view section")
        if not isinstance(expanded, bool):
            raise ValueError("expanded must be a boolean")
        with self._lock:
            store = self._load_unlocked()
            raw = store["theses"].get(ticker)
            thesis = normalize_thesis(
                ticker, raw if raw is not None else new_thesis(ticker, store["template"]),
                store["template"],
            )
            valid_keys = (THESIS_VIEW_KEYS
                          | {f"section:{row['id']}" for row in thesis["sections"]}
                          | {f"note:{row['id']}" for row in thesis["notes"]})
            if key not in valid_keys:
                raise ValueError("unknown thesis view section")
            thesis["view_state"][key] = expanded
            store["theses"][ticker] = thesis
            self._write_unlocked(store)
            return copy.deepcopy(thesis)

    def set_investment_status(self, ticker: str, status: str) -> dict:
        ticker = clean_ticker(ticker)
        status = _clean_text(status, 20)
        with self._lock:
            store = self._load_unlocked()
            valid_statuses = {
                row["label"] for row in store["template"].get(
                    "investment_status_options", DEFAULT_INVESTMENT_STATUS_OPTIONS
                )
            }
            if status not in valid_statuses:
                raise ValueError("status must be one of the configured investment statuses")
            raw = store["theses"].get(ticker)
            thesis = normalize_thesis(
                ticker, raw if raw is not None else new_thesis(ticker, store["template"]),
                store["template"],
            )
            if thesis["investment_status"] == status:
                return copy.deepcopy(thesis)
            if raw:
                history = store["history"].setdefault(ticker, [])
                history.append({"saved_at": raw.get("updated_at"), "thesis": raw})
                del history[:-20]
            thesis["investment_status"] = status
            thesis["revision"] = int((raw or {}).get("revision") or 0) + 1
            thesis["updated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
            store["theses"][ticker] = thesis
            self._write_unlocked(store)
            return copy.deepcopy(thesis)

    def list_investment_statuses(self) -> dict[str, str]:
        with self._lock:
            store = self._load_unlocked()
            return {
                ticker: normalize_thesis(ticker, raw, store["template"])["investment_status"]
                for ticker, raw in store["theses"].items()
            }

    def written(self) -> list[dict]:
        """Tickers with anything the user wrote (section text, a note, a valuation value),
        newest edit first. Empty template sections don't count."""
        def has_text(value) -> bool:
            return bool(re.sub(r"[\s*#•\-_]+", "", value or ""))

        with self._lock:
            store = self._load_unlocked()
        colors = {row["label"]: row["color"]
                  for row in store["template"].get("investment_status_options", [])}
        rows = []
        for ticker, raw in store["theses"].items():
            try:
                thesis = normalize_thesis(ticker, raw, store["template"])
            except ValueError:
                continue
            sections = [s["title"] for s in thesis["sections"] if has_text(s["body"])]
            notes = [n["title"] or "Untitled note" for n in thesis["notes"]
                     if has_text(n["title"]) or has_text(n["body"])]
            values = [v for v in thesis["valuations"] if has_text(v["value"])]
            if not (sections or notes or values):
                continue
            status = thesis["investment_status"]
            rows.append({"ticker": thesis["ticker"], "updated_at": thesis["updated_at"] or "",
                         "status": status, "status_color": colors.get(status, ""),
                         "sections": sections, "notes": notes, "valuations": len(values)})
        return sorted(rows, key=lambda r: r["updated_at"], reverse=True)

    def cache_thesis(self, ticker: str, payload, history=None) -> None:
        ticker = clean_ticker(ticker)
        with self._lock:
            store = self._load_unlocked()
            store["theses"][ticker] = normalize_thesis(ticker, payload, store["template"])
            if isinstance(history, list):
                store["history"][ticker] = copy.deepcopy(history[-20:])
            self._write_unlocked(store)

    def restore(self, ticker: str, history_index: int, expected_revision=None) -> tuple[dict, list[dict]]:
        ticker = clean_ticker(ticker)
        with self._lock:
            store = self._load_unlocked()
            history = store["history"].get(ticker, [])
            current = store["theses"].get(ticker)
            current_revision = int((current or {}).get("revision") or 0)
            if expected_revision is not None and int(expected_revision) != current_revision:
                raise RevisionConflict(
                    f"This thesis changed after you opened it (revision {current_revision}). Reload before restoring."
                )
            if history_index < 0 or history_index >= len(history):
                raise ValueError("saved version not found")
            restored = normalize_thesis(ticker, history[history_index].get("thesis"), store["template"])
            restored["view_state"] = copy.deepcopy((current or {}).get("view_state", {}))
            if current:
                history.append({"saved_at": current.get("updated_at"), "thesis": current})
            thesis = copy.deepcopy(restored)
            thesis["revision"] = current_revision + 1
            thesis["updated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
            store["theses"][ticker] = thesis
            del history[:-20]
            self._write_unlocked(store)
            return copy.deepcopy(thesis), copy.deepcopy(history)


def render_notes(value: str) -> str:
    def inline(text: str) -> str:
        safe = html.escape(text, quote=False)
        safe = _BOLD_RE.sub(r"<strong>\1</strong>", safe)
        safe = _ITALIC_RE.sub(r"<em>\1</em>", safe)
        safe = _UNDERLINE_RE.sub(r"<u>\1</u>", safe)
        safe = _HIGHLIGHT_RE.sub(r'<mark class="note-highlight">\1</mark>', safe)
        return _COLOR_RE.sub(
            lambda match: f'<span class="note-color-{match.group(1)}">{match.group(2)}</span>',
            safe,
        )

    output = []
    list_stack: list[dict] = []

    def labelled(text: str, words: int) -> str:
        m = _ITALIC_LABEL_RE.match(text) or _LABEL_RE.match(text)
        label = m.group(1).strip() if m else ""
        # a full stop inside means two sentences ("It fell. Reason:"), but "vs. Adjusted" is one label
        if not label or len(label.split()) > words or re.search(r"[a-z]{3,}\. ", label) or label.lower().startswith("http"):
            return inline(text)
        return f"<strong>{inline(label)}:</strong> {inline(text[m.end():])}"

    def table_row(text: str) -> list[str]:
        text = text.strip()
        if text.startswith("|"):
            text = text[1:]
        if text.endswith("|") and not text.endswith("\\|"):
            text = text[:-1]
        cells, cell, index = [], [], 0
        while index < len(text):
            if text[index] == "\\" and index + 1 < len(text) and text[index + 1] == "|":
                cell.append("|")
                index += 2
                continue
            if text[index] == "|":
                cells.append("".join(cell).strip())
                cell = []
            else:
                cell.append(text[index])
            index += 1
        cells.append("".join(cell).strip())
        return cells

    def table_alignment(text: str) -> list[str] | None:
        cells = table_row(text)
        if len(cells) < 2 or not all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells):
            return None
        return ["center" if cell.startswith(":") and cell.endswith(":")
                else "right" if cell.endswith(":")
                else "left" if cell.startswith(":") else "" for cell in cells]

    def table_cell(text: str, tag: str, alignment: str) -> str:
        align = f' style="text-align:{alignment}"' if alignment in {"left", "center", "right"} else ""
        return f"<{tag}{align}>{inline(text)}</{tag}>"

    def close_one() -> None:
        item = list_stack.pop()
        if item["item_open"]:
            output.append("</li>")
        output.append("</ol>" if item["kind"] == "ol" else "</ul>")

    def close_lists() -> None:
        while list_stack:
            close_one()

    lines = str(value or "").splitlines()
    index = 0
    while index < len(lines):
        raw_line = lines[index]
        alignments = table_alignment(lines[index + 1]) if index + 1 < len(lines) else None
        if raw_line.count("|") and alignments:
            headers = table_row(raw_line)
            if len(headers) == len(alignments):
                close_lists()
                rows = []
                row_index = index + 2
                while row_index < len(lines) and "|" in lines[row_index]:
                    row = table_row(lines[row_index])
                    if len(row) != len(headers):
                        break
                    rows.append(row)
                    row_index += 1
                output.append('<div class="note-table-wrap"><table class="note-table"><thead><tr>')
                output.extend(table_cell(cell, "th", alignments[i]) for i, cell in enumerate(headers))
                output.append("</tr></thead><tbody>")
                for row in rows:
                    output.append("<tr>")
                    output.extend(table_cell(row[i], "td", alignments[i]) for i in range(len(headers)))
                    output.append("</tr>")
                output.append("</tbody></table></div>")
                index = row_index
                continue
        heading = re.match(r"^\s{0,3}(#{1,6})\s+(.*)$", raw_line)
        if heading:
            close_lists()
            level = min(len(heading.group(1)), 4)
            output.append(f'<h4 class="note-heading note-h{level}">{inline(heading.group(2))}</h4>')
            index += 1
            continue

        check = re.match(r"^(\s*)- \[([ xX])\]\s+(.*)$", raw_line)
        bullet = re.match(r"^(\s*)[-*\u2022\u25e6\u25aa]\s+(.*)$", raw_line)      # -, *, and pasted \u2022 \u25e6 \u25aa
        numbered = re.match(r"^(\s*)\d+\.\s+(.*)$", raw_line)
        if check or bullet or numbered:
            is_check = check is not None
            kind = "ol" if numbered else ("check" if is_check else "ul")
            tag = "ol" if kind == "ol" else "ul"
            indent_text = (check or bullet or numbered).group(1).expandtabs(4)
            indent = len(indent_text)
            while list_stack and indent < list_stack[-1]["indent"]:
                close_one()
            if list_stack and indent == list_stack[-1]["indent"] and kind != list_stack[-1]["kind"]:
                close_one()
            current = list_stack[-1] if list_stack else None
            if current is None or indent > current["indent"]:
                if current is None:
                    output.append(f'<{tag} class="thesis-checklist">' if kind == "check" else f"<{tag}>")
                else:
                    output.append(f'<{tag} class="thesis-checklist">' if kind == "check" else f"<{tag}>")
                    current["item_open"] = True
                current = {"indent": indent, "kind": kind, "item_open": False}
                list_stack.append(current)
            elif current["item_open"]:
                output.append("</li>")
                current["item_open"] = False

            current["item_open"] = True
            if is_check:
                mark = " checked" if check.group(2).lower() == "x" else ""
                output.append(f'<li><span class="note-check{mark}" aria-hidden="true"></span>{inline(check.group(3))}')
            else:
                body = numbered.group(2) if numbered else bullet.group(2)
                output.append(f"<li>{labelled(body, 6)}")
            index += 1
            continue

        close_lists()
        line = raw_line.strip()
        if line and _LEAD_RE.match(line) and len(line.split()) <= 8:
            output.append(f'<p class="note-lead"><strong>{inline(line)}</strong></p>')
        elif line:
            output.append(f"<p>{labelled(line, 4)}</p>")
        else:
            output.append('<p class="note-spacer"><br></p>')
        index += 1
    close_lists()
    return "".join(output)
