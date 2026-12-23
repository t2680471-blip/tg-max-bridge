"""Мост Telegram → MAX: Telethon читает каналы, PyMax публикует в MAX."""
from __future__ import annotations

import asyncio
import logging
import os

from pymax import Client as MaxClient
from pymax import ExtraConfig, File, Photo, Video
from telethon import TelegramClient, events
from telethon.tl.types import Message as TgMessage

from .config import Config
from .storage import Seen
from .transform import MediaItem, Post, build_text, chunks, should_skip, split_text

log = logging.getLogger("bridge")

MAX_ATTACHMENTS = 10  # сколько медиа в одном сообщении MAX
SEND_DELAY = 1.0      # пауза между сообщениями (антиспам)


class Bridge:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        os.makedirs(cfg.data_dir, exist_ok=True)
        self.tg = TelegramClient(os.path.join(cfg.data_dir, "telegram"), cfg.tg_api_id, cfg.tg_api_hash)
        self.max = MaxClient(
            phone=cfg.max_phone,
            work_dir=cfg.data_dir,
            session_name="max.db",
            extra_config=ExtraConfig(proxy=cfg.proxy) if cfg.proxy else None,
        )
        self.seen = Seen(cfg.data_dir)
        self.queue: asyncio.Queue[Post] = asyncio.Queue()
        self.max_ready = asyncio.Event()

    # ---------------- Telegram ----------------
    async def _media(self, m: TgMessage) -> MediaItem | None:
        if not m.media:
            return None
        if m.file and m.file.size and m.file.size > self.cfg.max_media_mb * 1024 * 1024:
            log.warning("Пропуск медиа %s МБ (> MAX_MEDIA_MB)", m.file.size // 2**20)
            return None
        if m.photo:
            kind, name = "photo", f"{m.id}.jpg"
        elif m.video or m.gif:
            kind, name = "video", (m.file.name or f"{m.id}{m.file.ext or '.mp4'}")
        elif m.document:
            kind, name = "file", (m.file.name or f"{m.id}{m.file.ext or ''}")
        else:
            return None  # опросы, геолокации, веб-превью и т.п.
        data = await m.download_media(file=bytes)
        return MediaItem(kind, data, name) if data else None

    async def _make_post(self, messages: list[TgMessage]) -> Post | None:
        first = messages[0]
        chat = await first.get_chat()
        if not self.seen.check_and_add(first.chat_id, first.id):
            return None
        text = next((m.message for m in messages if m.message), "")
        if should_skip(text, self.cfg.skip_words):
            log.info("Пост %s/%s пропущен фильтром", first.chat_id, first.id)
            return None
        media = [x for x in [await self._media(m) for m in messages] if x]
        username = getattr(chat, "username", None)
        link = f"https://t.me/{username}/{first.id}" if username else None
        return Post(getattr(chat, "title", "Telegram"), link, text, media)

    def _register_handlers(self) -> None:
        sources = self.cfg.sources

        @self.tg.on(events.NewMessage(chats=sources))
        async def on_message(event: events.NewMessage.Event) -> None:
            if event.message.grouped_id:  # альбомы обрабатывает on_album
                return
            post = await self._make_post([event.message])
            if post:
                await self.queue.put(post)

        @self.tg.on(events.Album(chats=sources))
        async def on_album(event: events.Album.Event) -> None:
            post = await self._make_post(list(event.messages))
            if post:
                await self.queue.put(post)

    # ---------------- MAX ----------------
    @staticmethod
    def _attach(item: MediaItem):
        cls = {"photo": Photo, "video": Video}.get(item.kind, File)
        return cls(item.data, name=item.name)

    async def _publish(self, post: Post) -> None:
        chat_id = self.cfg.max_chat_id
        text_parts = split_text(build_text(post, self.cfg.signature))
        groups = chunks(post.media, MAX_ATTACHMENTS)
        # Первое сообщение: первая пачка медиа + начало текста
        for i, group in enumerate(groups):
            caption = text_parts.pop(0) if (i == 0 and text_parts) else None
            if not group and not caption:
                continue
            await self.max.send_message(chat_id, caption, attachments=[self._attach(x) for x in group] or None)
            await asyncio.sleep(SEND_DELAY)
        for part in text_parts:
            await self.max.send_message(chat_id, part)
            await asyncio.sleep(SEND_DELAY)

    async def _worker(self) -> None:
        await self.max_ready.wait()
        while True:
            post = await self.queue.get()
            for attempt in range(1, 4):
                try:
                    await self._publish(post)
                    log.info("✅ Переслано: %s", post.source_link or post.source_title)
                    break
                except Exception:  # noqa: BLE001
                    log.exception("Ошибка отправки в MAX (попытка %s/3)", attempt)
                    await asyncio.sleep(5 * attempt)

    # ---------------- запуск ----------------
    async def run(self) -> None:
        if not self.cfg.sources:
            raise SystemExit("Укажите TG_SOURCES — каналы-источники через запятую")
        if not self.cfg.max_chat_id:
            raise SystemExit("Укажите MAX_CHAT_ID (узнать: python -m bridge --list-max-chats)")

        await self.tg.start(phone=self.cfg.tg_phone)
        self._register_handlers()
        log.info("Telegram подключён, источники: %s", ", ".join(self.cfg.sources))

        @self.max.on_start()
        async def _ready(_: MaxClient) -> None:
            log.info("MAX подключён, публикую в чат %s", self.cfg.max_chat_id)
            self.max_ready.set()

        await asyncio.gather(self.max.start(), self.tg.run_until_disconnected(), self._worker())

    async def list_max_chats(self) -> None:
        @self.max.on_start()
        async def _show(client: MaxClient) -> None:
            chats = client.chats or await client.fetch_chats()
            print(f"\n{'ID':>20}  {'ТИП':8}  НАЗВАНИЕ")
            for c in chats:
                kind = str(getattr(c.type, "value", c.type))
                print(f"{c.id:>20}  {kind:8}  {c.title or '(диалог)'}")
            print("\nСкопируйте ID нужного канала в MAX_CHAT_ID")
            await client.close()

        await self.max.start()
