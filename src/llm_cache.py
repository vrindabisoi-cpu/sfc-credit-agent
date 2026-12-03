"""A tiny on-disk cache for LLM answers, so a re-run never re-asks the model.

The key is a hash of everything that could change the answer (document hashes,
prompt version, model). Same key -> same stored answer -> same result every time.
"""

import hashlib
import json
import os

CONFIG = {
    "cache_dir": os.path.join(os.path.dirname(os.path.dirname(__file__)), ".cache", "llm"),
}


def make_key(parts):
    """Hash any JSON-friendly description of the request into a short file-safe key."""
    text = json.dumps(parts, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def _path(kind, key):
    return os.path.join(CONFIG["cache_dir"], kind, key + ".json")


def load(kind, key):
    """Return the stored answer, or None if this request was never made."""
    path = _path(kind, key)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save(kind, key, answer):
    """Store an answer (any JSON-friendly value)."""
    path = _path(kind, key)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(answer, f, indent=1, sort_keys=True)
