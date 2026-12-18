"""Editable tickers used by the morning prompt's unowned watchlist."""
from __future__ import annotations

import json
import os
import re
import shutil
import threading
from pathlib import Path

DEFAULT_TICKERS = []
MAX_TICKERS = 250


class PromptWatchlistError(RuntimeError):
    pass


def _normalize(tickers) -> list[str]:
    if not isinstance(tickers, list):
        raise PromptWatchlistError("watchlist must be a list of ticker symbols")
    if len(tickers) > MAX_TICKERS:
        raise PromptWatchlistError(f"watchlist limit reached ({MAX_TICKERS})")
    result = []
    for raw in tickers:
        ticker = str(raw or "").strip().upper()
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9._+=^-]{0,31}", ticker) or ticker.startswith(".") or ticker.endswith(".") or ticker.count(".") > 1:
            raise PromptWatchlistError(f"invalid ticker: {ticker or '(blank)'}")
        if ticker not in result:
            result.append(ticker)
    return result


class PromptWatchlistStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.backup_path = self.path.with_suffix(self.path.suffix + ".bak")
        self._lock = threading.RLock()

    def _load_unlocked(self) -> list[str]:
        found = False
        for path in (self.path, self.backup_path):
            found = found or path.exists()
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and "tickers" in data:
                    return _normalize(data["tickers"])
            except Exception:
                continue
        if found:
            raise PromptWatchlistError(
                "watchlist and backup are unreadable; refusing to replace them")
        return list(DEFAULT_TICKERS)

    def _write_unlocked(self, tickers: list[str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(self.path.suffix + ".tmp")
        with temp.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump({"schema_version": 1, "tickers": tickers}, handle, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        if self.path.exists():
            try:
                current = json.loads(self.path.read_text(encoding="utf-8"))
                _normalize(current["tickers"])
                shutil.copy2(self.path, self.backup_path)
            except Exception:
                pass
        os.replace(temp, self.path)

    def list_tickers(self) -> list[str]:
        with self._lock:
            return self._load_unlocked()

    def add(self, ticker) -> list[str]:
        ticker = _normalize([ticker])[0]
        with self._lock:
            tickers = self._load_unlocked()
            if ticker not in tickers:
                if len(tickers) >= MAX_TICKERS:
                    raise PromptWatchlistError(f"watchlist limit reached ({MAX_TICKERS})")
                tickers.append(ticker)
                self._write_unlocked(tickers)
            return tickers

    def delete(self, ticker) -> tuple[bool, list[str]]:
        ticker = _normalize([ticker])[0]
        with self._lock:
            tickers = self._load_unlocked()
            if ticker not in tickers:
                return False, tickers
            tickers.remove(ticker)
            self._write_unlocked(tickers)
            return True, tickers

    def replace_all(self, tickers) -> None:
        normalized = _normalize(tickers)
        with self._lock:
            self._write_unlocked(normalized)
