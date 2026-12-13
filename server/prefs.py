"""Tiny JSON-file key/value store for client state (watchlists, alerts, ...).

One file, server/data/prefs.json. Values are arbitrary JSON. Thread-safe.
Keys and value sizes are capped: the store is client-writable, and an
unbounded remote writer must not be able to fill the disk.
"""

import json
import os
import threading
from pathlib import Path

_PATH = Path(__file__).resolve().parent / "data" / "prefs.json"
_LOCK = threading.Lock()
_CACHE = None

MAX_KEYS = 500                # distinct keys retained
MAX_VALUE_BYTES = 262_144     # 256 KB serialized per value


def _load():
    global _CACHE
    if _CACHE is None:
        try:
            _CACHE = json.loads(_PATH.read_text())
            if not isinstance(_CACHE, dict):
                _CACHE = {}
        except Exception:
            _CACHE = {}
    return _CACHE


def _save():
    try:
        _PATH.parent.mkdir(parents=True, exist_ok=True)
        # pid-unique temp name: two processes must never swap each other's
        # half-written file into place (os.replace is atomic per file)
        tmp = _PATH.with_name(f"{_PATH.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(_CACHE, indent=1))
        tmp.replace(_PATH)
    except Exception:
        pass  # persistence is best-effort; the terminal keeps working


def get(key, default=None):
    with _LOCK:
        return _load().get(key, default)


def set(key, value):
    with _LOCK:
        if len(key) > 40:
            raise ValueError("key too long (40 chars max)")
        try:
            size = len(json.dumps(value or "").encode())
        except (TypeError, ValueError):
            raise ValueError("value is not JSON-serializable") from None
        if size > MAX_VALUE_BYTES:
            raise ValueError("value too large (256 KB max)")
        store = _load()
        if key not in store and len(store) >= MAX_KEYS:
            raise ValueError("too many stored keys")
        store[key] = value
        _save()
