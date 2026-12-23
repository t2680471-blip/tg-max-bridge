"""Настройки моста из .env / переменных окружения."""
from __future__ import annotations

import os
from dataclasses import dataclass, field


def _load_dotenv(path: str = ".env") -> None:
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def _list(name: str) -> list[str]:
    return [x.strip() for x in os.getenv(name, "").split(",") if x.strip()]


@dataclass
class Config:
    tg_api_id: int
    tg_api_hash: str
    tg_phone: str
    max_phone: str
    sources: list[str]
    max_chat_id: int | None
    data_dir: str = "data"
    signature: bool = True
    skip_words: list[str] = field(default_factory=list)
    max_media_mb: int = 50
    proxy: str | None = None

    @classmethod
    def load(cls) -> "Config":
        _load_dotenv()
        missing = [k for k in ("TG_API_ID", "TG_API_HASH", "TG_PHONE", "MAX_PHONE") if not os.getenv(k)]
        if missing:
            raise SystemExit(f"Не заданы переменные: {', '.join(missing)} (см. .env.example)")
        chat = os.getenv("MAX_CHAT_ID")
        return cls(
            tg_api_id=int(os.environ["TG_API_ID"]),
            tg_api_hash=os.environ["TG_API_HASH"],
            tg_phone=os.environ["TG_PHONE"],
            max_phone=os.environ["MAX_PHONE"],
            sources=_list("TG_SOURCES"),
            max_chat_id=int(chat) if chat else None,
            data_dir=os.getenv("DATA_DIR", "data"),
            signature=os.getenv("SIGNATURE", "1") not in ("0", "false", "no"),
            skip_words=[w.lower() for w in _list("SKIP_WORDS")],
            max_media_mb=int(os.getenv("MAX_MEDIA_MB", "50")),
            proxy=os.getenv("MAX_PROXY") or None,
        )
