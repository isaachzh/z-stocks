"""Local brief history."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

WINDOW_DAYS = 30
_EPOCH = "1970-01-01T00:00:00Z"
_STAMP = "%Y-%m-%dT%H:%M:%SZ"


def valid_date(value: str) -> bool:
    try:
        datetime.strptime(value, "%Y-%m-%d")
        return True
    except (TypeError, ValueError):
        return False


def now_stamp() -> str:
    return datetime.now(timezone.utc).strftime(_STAMP)


def _norm_stamp(value) -> str:
    try:
        return datetime.strptime(str(value), _STAMP).strftime(_STAMP)
    except (TypeError, ValueError):
        return _EPOCH


def _entry(read, at) -> dict:
    return {"read": bool(read), "at": _norm_stamp(at)}


def normalise(raw) -> dict:
    """Validate an entries mapping (from a file or a sync payload)."""
    out = {}
    if not isinstance(raw, dict):
        return out
    for date, entry in raw.items():
        date = str(date)[:10]
        if not valid_date(date) or not isinstance(entry, dict):
            continue
        out[date] = _entry(entry.get("read"), entry.get("at"))
    return out


def load(path: Path) -> dict:
    """Entries for one device's file; {} when missing/corrupt. Never raises."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    if isinstance(data.get("entries"), dict):
        return normalise(data["entries"])
    # v1: a bare list of read dates — the file's mtime is the only stamp we have.
    stamp = _EPOCH
    try:
        stamp = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).strftime(_STAMP)
    except OSError:
        pass
    out = {}
    for value in data.get("read", []):
        date = str(value)[:10]
        if valid_date(date):
            out[date] = _entry(True, stamp)
    return out


def merge(local: dict, remote: dict) -> dict:
    """Per-date newest-wins. A tie keeps the read tick — never lose one silently."""
    out = dict(local)
    for date, entry in normalise(remote).items():
        current = out.get(date)
        if current is None or entry["at"] > current["at"]:
            out[date] = entry
        elif entry["at"] == current["at"] and entry["read"] and not current["read"]:
            out[date] = entry
    return out


def save(path: Path, entries: dict) -> dict:
    """Write v2 atomically, pruning outside [today-30, today]."""
    today = datetime.now().date()
    cutoff = (today - timedelta(days=WINDOW_DAYS)).isoformat()
    ceiling = today.isoformat()
    clean = {date: _entry(entry.get("read"), entry.get("at"))
             for date, entry in entries.items()
             if valid_date(date) and cutoff <= date <= ceiling}
    ordered = {date: clean[date] for date in sorted(clean)}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(path.suffix + ".tmp")
        temp.write_bytes(json.dumps({"version": 2, "entries": ordered},
                                    indent=1).encode("utf-8"))
        temp.replace(path)
    except OSError:
        return entries
    return ordered


def read_set(entries: dict) -> set:
    return {date for date, entry in entries.items() if entry["read"]}
