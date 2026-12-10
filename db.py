"""SQLite: крауд-метки (spam_notes), счётчики расшифровок (transcribe_counters), token bucket (ratelimit).

Храним только нормализованный номер + категорию метки + текст, присланный самим юзером.
Никаких ФИО и персональных данных третьих лиц.
"""
from __future__ import annotations

import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS spam_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    phone_norm TEXT NOT NULL,
    category TEXT NOT NULL,
    ts TEXT NOT NULL,
    added_by INTEGER NOT NULL,
    note TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_notes_phone ON spam_notes(phone_norm);
CREATE INDEX IF NOT EXISTS idx_notes_user ON spam_notes(added_by);

CREATE TABLE IF NOT EXISTS transcribe_counters (
    user_id INTEGER NOT NULL,
    ym TEXT NOT NULL,
    used INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, ym)
);

CREATE TABLE IF NOT EXISTS ratelimit (
    user_id INTEGER PRIMARY KEY,
    tokens REAL NOT NULL,
    ts REAL NOT NULL
);
"""

CATEGORIES = [
    "банк",
    "госуслуги",
    "полиция/следователь",
    "родственник в беде",
    "курьер/доставка",
    "реклама/спам",
    "мошенничество",
    "другой",
]


class DB:
    def __init__(self, path: Path):
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ---------- метки ----------
    def add_note(self, phone: str, category: str, user_id: int, note: str = "") -> int:
        ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO spam_notes(phone_norm, category, ts, added_by, note) VALUES (?,?,?,?,?)",
                (phone, category, ts, user_id, note),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def notes_for_phone(self, phone: str, limit: int = 10) -> list[sqlite3.Row]:
        with self._lock:
            cur = self._conn.execute(
                "SELECT id, category, ts, added_by, note FROM spam_notes "
                "WHERE phone_norm=? ORDER BY ts DESC LIMIT ?",
                (phone, limit),
            )
            return cur.fetchall()

    def stats_for_phone(self, phone: str) -> list[tuple[str, int]]:
        with self._lock:
            cur = self._conn.execute(
                "SELECT category, COUNT(*) FROM spam_notes WHERE phone_norm=? "
                "GROUP BY category ORDER BY COUNT(*) DESC",
                (phone,),
            )
            return cur.fetchall()

    def notes_by_user(self, user_id: int, limit: int = 50) -> list[sqlite3.Row]:
        with self._lock:
            cur = self._conn.execute(
                "SELECT id, phone_norm, category, ts, note FROM spam_notes "
                "WHERE added_by=? ORDER BY ts DESC LIMIT ?",
                (user_id, limit),
            )
            return cur.fetchall()

    def delete_note(self, note_id: int, user_id: int, admin_id: int = 0) -> int:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM spam_notes WHERE id=? AND (added_by=? OR ?=0)",
                (note_id, user_id, admin_id or -1),
            )
            self._conn.commit()
            return cur.rowcount

    # ---------- счётчики расшифровок ----------
    def bump_transcribe(self, user_id: int, limit: int) -> tuple[bool, int, int]:
        """Атомарно занимает 1 слот, если лимит месяца не исчерпан.

        Возвращает (разрешено, used, limit).
        """
        ym = datetime.now(timezone.utc).strftime("%Y-%m")
        with self._lock:
            cur = self._conn.execute(
                "SELECT used FROM transcribe_counters WHERE user_id=? AND ym=?", (user_id, ym)
            )
            row = cur.fetchone()
            used = row[0] if row else 0
            if used >= limit:
                return False, used, limit
            if row:
                self._conn.execute(
                    "UPDATE transcribe_counters SET used=used+1 WHERE user_id=? AND ym=?",
                    (user_id, ym),
                )
            else:
                self._conn.execute(
                    "INSERT INTO transcribe_counters(user_id, ym, used) VALUES (?,?,1)",
                    (user_id, ym),
                )
            self._conn.commit()
            return True, used + 1, limit

    def refund_transcribe(self, user_id: int) -> None:
        """Откатывает слот, если расшифровка не удалась (лимит честный)."""
        ym = datetime.now(timezone.utc).strftime("%Y-%m")
        with self._lock:
            self._conn.execute(
                "UPDATE transcribe_counters SET used=MAX(0, used-1) WHERE user_id=? AND ym=?",
                (user_id, ym),
            )
            self._conn.commit()

    # ---------- token bucket ----------
    def allow(self, user_id: int, rate_per_minute: int) -> bool:
        """Простой token bucket: ёмкость = rate_per_minute, восстановление rate/сек."""
        now = time.time()
        with self._lock:
            cur = self._conn.execute(
                "SELECT tokens, ts FROM ratelimit WHERE user_id=?", (user_id,)
            )
            row = cur.fetchone()
            if row:
                tokens = min(float(rate_per_minute), row[0] + (now - row[1]) * rate_per_minute / 60.0)
            else:
                tokens = float(rate_per_minute)
            if tokens < 1.0:
                self._conn.execute(
                    "INSERT INTO ratelimit(user_id, tokens, ts) VALUES (?,?,?) "
                    "ON CONFLICT(user_id) DO UPDATE SET tokens=?, ts=?",
                    (user_id, tokens, now, tokens, now),
                )
                self._conn.commit()
                return False
            tokens -= 1.0
            self._conn.execute(
                "INSERT INTO ratelimit(user_id, tokens, ts) VALUES (?,?,?) "
                "ON CONFLICT(user_id) DO UPDATE SET tokens=?, ts=?",
                (user_id, tokens, now, tokens, now),
            )
            self._conn.commit()
            return True
