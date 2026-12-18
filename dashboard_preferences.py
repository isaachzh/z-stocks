"""Small local dashboard preferences."""
from __future__ import annotations

import json
import os
import shutil
import threading
from pathlib import Path


class DashboardPreferenceError(ValueError):
    pass


class DashboardPreferenceStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.backup_path = self.path.with_suffix(self.path.suffix + ".bak")
        self._lock = threading.RLock()

    def _load_unlocked(self) -> dict:
        found = False
        for path in (self.path, self.backup_path):
            found = found or path.exists()
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    return {"morning_brief_expanded": raw.get("morning_brief_expanded") is not False}
            except Exception:
                continue
        if found:
            raise DashboardPreferenceError("dashboard preferences and backup are unreadable")
        return {"morning_brief_expanded": True}

    def _write_unlocked(self, prefs: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(self.path.suffix + ".tmp")
        with temp.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(prefs, handle, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        if self.path.exists():
            try:
                json.loads(self.path.read_text(encoding="utf-8"))
                shutil.copy2(self.path, self.backup_path)
            except Exception:
                pass
        os.replace(temp, self.path)

    def get(self) -> dict:
        with self._lock:
            return self._load_unlocked()

    def set_morning_brief_expanded(self, expanded: bool) -> dict:
        if not isinstance(expanded, bool):
            raise DashboardPreferenceError("morning_brief_expanded must be a boolean")
        with self._lock:
            prefs = self._load_unlocked()
            prefs["morning_brief_expanded"] = expanded
            self._write_unlocked(prefs)
            return dict(prefs)
