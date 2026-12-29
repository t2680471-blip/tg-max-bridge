"""SQLite-хранилище обработанных постов и устойчивой очереди доставки."""
from __future__ import annotations

import json
import os
import sqlite3


class Seen:
    def __init__(self, data_dir: str):
        os.makedirs(data_dir, exist_ok=True)
        self.db = sqlite3.connect(os.path.join(data_dir, "bridge.db"))
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS seen (chat_id INTEGER, msg_id INTEGER, PRIMARY KEY (chat_id, msg_id))"
        )
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS pending (
                chat_id INTEGER NOT NULL,
                msg_id INTEGER NOT NULL,
                payload TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                last_error TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (chat_id, msg_id)
            )"""
        )
        self.db.commit()

    def check_and_add(self, chat_id: int, msg_id: int) -> bool:
        """Совместимость со старым API: атомарно пометить запись обработанной."""
        cur = self.db.execute("INSERT OR IGNORE INTO seen VALUES (?, ?)", (chat_id, msg_id))
        self.db.commit()
        return cur.rowcount > 0

    def enqueue(self, chat_id: int, msg_id: int, payload: dict) -> bool:
        """Сохранить пост до отправки. Повторный Telegram event не создаст дубль."""
        encoded = json.dumps(payload, ensure_ascii=False)
        self.db.execute("BEGIN IMMEDIATE")
        try:
            sent = self.db.execute(
                "SELECT 1 FROM seen WHERE chat_id=? AND msg_id=?", (chat_id, msg_id)
            ).fetchone()
            if sent:
                self.db.rollback()
                return False
            cur = self.db.execute(
                "INSERT OR IGNORE INTO pending (chat_id, msg_id, payload) VALUES (?, ?, ?)",
                (chat_id, msg_id, encoded),
            )
            self.db.commit()
            return cur.rowcount > 0
        except Exception:
            self.db.rollback()
            raise

    def pending(self) -> list[dict]:
        rows = self.db.execute(
            "SELECT chat_id, msg_id, payload, attempts, last_error FROM pending ORDER BY created_at, rowid"
        ).fetchall()
        return [
            {"chat_id": row[0], "msg_id": row[1], "payload": json.loads(row[2]),
             "attempts": row[3], "last_error": row[4]}
            for row in rows
        ]

    def mark_sent(self, chat_id: int, msg_id: int) -> None:
        """Перенести пост из outbox в историю только после успешной публикации."""
        self.db.execute("BEGIN IMMEDIATE")
        try:
            self.db.execute(
                "INSERT OR IGNORE INTO seen (chat_id, msg_id) VALUES (?, ?)", (chat_id, msg_id)
            )
            self.db.execute(
                "DELETE FROM pending WHERE chat_id=? AND msg_id=?", (chat_id, msg_id)
            )
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

    def record_failure(self, chat_id: int, msg_id: int, error: str) -> int:
        self.db.execute(
            "UPDATE pending SET attempts=attempts+1, last_error=? WHERE chat_id=? AND msg_id=?",
            (error[:2000], chat_id, msg_id),
        )
        self.db.commit()
        row = self.db.execute(
            "SELECT attempts FROM pending WHERE chat_id=? AND msg_id=?", (chat_id, msg_id)
        ).fetchone()
        return row[0] if row else 0
