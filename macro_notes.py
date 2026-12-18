"""Local macro notes."""
from __future__ import annotations

import copy
import json
import os
import shutil
import threading
import uuid
from datetime import datetime
from pathlib import Path

MAX_NOTES = 500
MAX_HEADING = 200
MAX_CONTENT = 1_000_000


class MacroNoteError(RuntimeError):
    pass


class MacroNoteStoreError(MacroNoteError):
    pass


def _clean_text(value, limit: int) -> str:
    return str(value or "").replace("\x00", "")[:limit].strip()


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _normalize(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    heading = _clean_text(raw.get("heading"), MAX_HEADING)
    content = _clean_text(raw.get("content"), MAX_CONTENT)
    if not heading and not content:
        return None
    now = _now()
    return {
        "id": _clean_text(raw.get("id"), 64) or uuid.uuid4().hex,
        "heading": heading or "Untitled note",
        "content": content,
        "expanded": raw.get("expanded") is not False,
        "created_at": _clean_text(raw.get("created_at"), 40) or now,
        "updated_at": _clean_text(raw.get("updated_at"), 40) or now,
    }


class MacroNoteStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.backup_path = self.path.with_suffix(self.path.suffix + ".bak")
        self._lock = threading.RLock()

    def _empty(self) -> dict:
        return {"schema_version": 2, "notes": []}

    def _load_unlocked(self) -> dict:
        found_file = False
        for path in (self.path, self.backup_path):
            found_file = found_file or path.exists()
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict) or not isinstance(raw.get("notes"), list):
                    continue
                notes = [item for item in (_normalize(row) for row in raw["notes"]) if item]
                if int(raw.get("schema_version") or 1) < 2:
                    for note in notes:
                        note["expanded"] = True
                    migrated = {"schema_version": 2, "notes": notes[:MAX_NOTES]}
                    self._write_unlocked(migrated)
                    return migrated
                return {"schema_version": 2, "notes": notes[:MAX_NOTES]}
            except Exception:
                continue
        if found_file:
            raise MacroNoteStoreError(
                "macro-note store and backup are unreadable; refusing to overwrite them")
        return self._empty()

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

    def list_notes(self) -> list[dict]:
        with self._lock:
            return copy.deepcopy(self._load_unlocked()["notes"])

    def create(self, heading, content) -> dict:
        with self._lock:
            store = self._load_unlocked()
            if len(store["notes"]) >= MAX_NOTES:
                raise MacroNoteError(f"note limit reached ({MAX_NOTES})")
            now = _now()
            note = {
                "id": uuid.uuid4().hex,
                "heading": _clean_text(heading, MAX_HEADING) or "Untitled note",
                "content": _clean_text(content, MAX_CONTENT),
                "expanded": True,
                "created_at": now,
                "updated_at": now,
            }
            store["notes"].insert(0, note)
            self._write_unlocked(store)
            return copy.deepcopy(note)

    def update(self, note_id: str, heading, content) -> dict:
        with self._lock:
            store = self._load_unlocked()
            note = next((row for row in store["notes"] if row["id"] == note_id), None)
            if note is None:
                raise KeyError("note not found")
            note["heading"] = _clean_text(heading, MAX_HEADING) or "Untitled note"
            note["content"] = _clean_text(content, MAX_CONTENT)
            note["updated_at"] = _now()
            self._write_unlocked(store)
            return copy.deepcopy(note)

    def set_expanded(self, note_id: str, expanded: bool) -> dict:
        with self._lock:
            store = self._load_unlocked()
            note = next((row for row in store["notes"] if row["id"] == note_id), None)
            if note is None:
                raise KeyError("note not found")
            note["expanded"] = bool(expanded)
            self._write_unlocked(store)
            return copy.deepcopy(note)

    def delete(self, note_id: str) -> bool:
        with self._lock:
            store = self._load_unlocked()
            before = len(store["notes"])
            store["notes"] = [row for row in store["notes"] if row["id"] != note_id]
            if len(store["notes"]) == before:
                return False
            self._write_unlocked(store)
            return True

    def replace_all(self, notes) -> None:
        """Replace the local list."""
        normalized = [item for item in (_normalize(row) for row in (notes or [])) if item]
        with self._lock:
            self._write_unlocked({"schema_version": 2, "notes": normalized[:MAX_NOTES]})
