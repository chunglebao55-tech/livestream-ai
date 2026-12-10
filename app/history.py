"""Local comment history (one JSONL file per day) used to find frequently asked questions."""
from __future__ import annotations

import json
import time
from datetime import date, timedelta
from pathlib import Path

from .config import config_dir


def _dir() -> Path:
    d = config_dir() / "history"
    d.mkdir(exist_ok=True)
    return d


def log_comment(platform: str, name: str, text: str, is_question: bool) -> None:
    rec = {"t": int(time.time()), "p": platform, "n": name, "c": text, "q": is_question}
    try:
        with open(_dir() / f"{date.today():%Y-%m-%d}.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        pass


def recent_questions(days: int = 7, limit: int = 400) -> tuple[list[str], int]:
    """Most recent question-like comments (deduplicated), plus how many were found in total."""
    found: list[str] = []
    for i in range(days):
        path = _dir() / f"{date.today() - timedelta(days=i):%Y-%m-%d}.jsonl"
        if not path.exists():
            continue
        for line in reversed(path.read_text(encoding="utf-8").splitlines()):
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if rec.get("q") and rec.get("p") != "test":
                found.append(rec["c"].strip())
    total = len(found)
    seen, unique = set(), []
    for q in found:
        k = q.lower()
        if k not in seen:
            seen.add(k)
            unique.append(q)
    return unique[:limit], total
