"""Local custom prompts."""
from __future__ import annotations

import copy
import json
import os
import shutil
import threading
import uuid
from datetime import datetime
from pathlib import Path

MAX_PROMPTS = 200
MAX_NAME = 200
MAX_BODY = 2_000_000


def framework_prompt_bodies(prompts) -> dict[str, str]:
    """Return the current saved Tom Nash / Everything Money prompt text.

    The page embeds these at render time so its one-click copy stays synchronous
    on mobile browsers; every page load reads the local prompt store.
    """
    result = {"tom_nash": "", "everything_money": ""}
    for prompt in prompts if isinstance(prompts, list) else []:
        if not isinstance(prompt, dict):
            continue
        name = str(prompt.get("name") or "").casefold().replace("&", "and")
        body = str(prompt.get("body") or "")
        if "tom nash" in name and ("five gates" in name or "5 gates" in name):
            result["tom_nash"] = body
        elif "everything money" in name and ("eight pillars" in name or "8 pillars" in name):
            result["everything_money"] = body
    return result


class CustomPromptError(RuntimeError):
    pass


class CustomPromptStoreError(CustomPromptError):
    pass


def _clean_text(value, limit: int) -> str:
    return str(value or "").replace("\x00", "")[:limit].strip()


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _normalize(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    name = _clean_text(raw.get("name"), MAX_NAME)
    body = _clean_text(raw.get("body"), MAX_BODY)
    if not name and not body:
        return None
    now = _now()
    return {
        "id": _clean_text(raw.get("id"), 64) or uuid.uuid4().hex,
        "name": name or "Untitled prompt",
        "body": body,
        "created_at": _clean_text(raw.get("created_at"), 40) or now,
        "updated_at": _clean_text(raw.get("updated_at"), 40) or now,
    }


class CustomPromptStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.backup_path = self.path.with_suffix(self.path.suffix + ".bak")
        self._lock = threading.RLock()

    def _empty(self) -> dict:
        return {"schema_version": 1, "prompts": []}

    def _load_unlocked(self) -> dict:
        found_file = False
        for path in (self.path, self.backup_path):
            found_file = found_file or path.exists()
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict) or not isinstance(raw.get("prompts"), list):
                    continue
                prompts = [item for item in (_normalize(row) for row in raw["prompts"]) if item]
                return {"schema_version": 1, "prompts": prompts[:MAX_PROMPTS]}
            except Exception:
                continue
        if found_file:
            raise CustomPromptStoreError(
                "prompt store and backup are unreadable; refusing to overwrite them")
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

    def list_prompts(self) -> list[dict]:
        with self._lock:
            return copy.deepcopy(self._load_unlocked()["prompts"])

    def create(self, name, body) -> dict:
        with self._lock:
            store = self._load_unlocked()
            if len(store["prompts"]) >= MAX_PROMPTS:
                raise CustomPromptError(f"prompt limit reached ({MAX_PROMPTS})")
            now = _now()
            prompt = {
                "id": uuid.uuid4().hex,
                "name": _clean_text(name, MAX_NAME) or "Untitled prompt",
                "body": _clean_text(body, MAX_BODY),
                "created_at": now,
                "updated_at": now,
            }
            store["prompts"].insert(0, prompt)
            self._write_unlocked(store)
            return copy.deepcopy(prompt)

    def update(self, prompt_id: str, name, body) -> dict:
        with self._lock:
            store = self._load_unlocked()
            prompt = next((row for row in store["prompts"] if row["id"] == prompt_id), None)
            if prompt is None:
                raise KeyError("prompt not found")
            prompt["name"] = _clean_text(name, MAX_NAME) or "Untitled prompt"
            prompt["body"] = _clean_text(body, MAX_BODY)
            prompt["updated_at"] = _now()
            self._write_unlocked(store)
            return copy.deepcopy(prompt)

    def delete(self, prompt_id: str) -> bool:
        with self._lock:
            store = self._load_unlocked()
            before = len(store["prompts"])
            store["prompts"] = [row for row in store["prompts"] if row["id"] != prompt_id]
            if len(store["prompts"]) == before:
                return False
            self._write_unlocked(store)
            return True

    def reorder(self, prompt_ids) -> list[dict]:
        with self._lock:
            store = self._load_unlocked()
            rows = store["prompts"]
            if not isinstance(prompt_ids, list):
                raise CustomPromptError("order must be a list of prompt IDs")
            ids = [str(value) for value in prompt_ids]
            current = {row["id"]: row for row in rows}
            if len(ids) != len(current) or set(ids) != set(current):
                raise CustomPromptError("order must include every saved prompt exactly once")
            store["prompts"] = [current[prompt_id] for prompt_id in ids]
            self._write_unlocked(store)
            return copy.deepcopy(store["prompts"])

    def replace_all(self, prompts) -> None:
        """Replace the local list."""
        normalized = [item for item in (_normalize(row) for row in (prompts or [])) if item]
        with self._lock:
            self._write_unlocked({"schema_version": 1, "prompts": normalized[:MAX_PROMPTS]})
