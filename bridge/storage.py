"""Запоминаем уже пересланные посты, чтобы не дублировать после перезапуска."""
from __future__ import annotations

import os
import sqlite3


class Seen:
    def __init__(self, data_dir: str):
        os.makedirs(data_dir, exist_ok=True)
        self.db = sqlite3.connect(os.path.join(data_dir, "bridge.db"))
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS seen (chat_id INTEGER, msg_id INTEGER, PRIMARY KEY (chat_id, msg_id))"
        )

    def check_and_add(self, chat_id: int, msg_id: int) -> bool:
        """True, если пост новый (и помечает его отправленным)."""
        cur = self.db.execute("INSERT OR IGNORE INTO seen VALUES (?, ?)", (chat_id, msg_id))
        self.db.commit()
        return cur.rowcount > 0
