"""Преобразование поста Telegram в сообщение MAX (чистая логика, без сети)."""
from __future__ import annotations

from dataclasses import dataclass, field

MAX_TEXT = 4000  # лимит длины сообщения в MAX


@dataclass
class MediaItem:
    kind: str  # photo | video | file
    data: bytes
    name: str


@dataclass
class Post:
    source_title: str
    source_link: str | None
    text: str
    media: list[MediaItem] = field(default_factory=list)


def should_skip(text: str, skip_words: list[str]) -> bool:
    low = (text or "").lower()
    return any(w in low for w in skip_words)


def build_text(post: Post, signature: bool) -> str:
    text = (post.text or "").strip()
    if signature:
        sig = f"📢 {post.source_title}"
        if post.source_link:
            sig += f"\n{post.source_link}"
        text = f"{text}\n\n{sig}" if text else sig
    return text


def split_text(text: str, limit: int = MAX_TEXT) -> list[str]:
    """Режет длинный текст по абзацам/строкам/пробелам, не превышая limit."""
    parts: list[str] = []
    rest = text
    while len(rest) > limit:
        cut = -1
        for sep in ("\n\n", "\n", " "):
            cut = rest.rfind(sep, 0, limit)
            if cut > limit // 2:
                break
        if cut <= 0:
            cut = limit
        parts.append(rest[:cut].rstrip())
        rest = rest[cut:].lstrip()
    if rest:
        parts.append(rest)
    return parts


def chunks(items: list, size: int) -> list[list]:
    return [items[i:i + size] for i in range(0, len(items), size)] or [[]]
