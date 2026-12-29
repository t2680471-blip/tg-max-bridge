"""Мост Telegram → MAX: Telethon читает каналы, PyMax публикует в MAX."""
from __future__ import annotations

import asyncio
import base64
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

MAX_ATTACHMENTS = 10
SEND_DELAY = 1.0


def _encode_post(post: Post) -> dict:
    return {
        "source_title": post.source_title,
        "source_link": post.source_link,
        "text": post.text,
        "media": [
            {"kind": item.kind, "name": item.name, "data": base64.b64encode(item.data).decode("ascii")}
            for item in post.media
        ],
    }


def _decode_post(payload: dict) -> Post:
    return Post(
        source_title=payload["source_title"],
        source_link=payload.get("source_link"),
        text=payload.get("text", ""),
        media=[
            MediaItem(item["kind"], base64.b64decode(item["data"]), item["name"])
            for item in payload.get("media", [])
        ],
    )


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
        self.queue: asyncio.Queue[tuple[int, int, Post]] = asyncio.Queue()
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
            return None
        data = await m.download_media(file=bytes)
        return MediaItem(kind, data, name) if data else None

    async def _make_post(self, messages: list[TgMessage]) -> tuple[int, int, Post] | None:
        first = messages[0]
        chat = await first.get_chat()
        text = next((m.message for m in messages if m.message), "")
        if should_skip(text, self.cfg.skip_words):
            log.info("Пост %s/%s пропущен фильтром", first.chat_id, first.id)
            return None
        media = [x for x in [await self._media(m) for m in messages] if x]
        username = getattr(chat, "username", None)
        link = f"https://t.me/{username}/{first.id}" if username else None
        post = Post(getattr(chat, "title", "Telegram"), link, text, media)

        # Сохраняем содержимое до помещения в оперативную очередь.
        # Так пост переживёт перезапуск процесса или временную недоступность MAX.
        if not self.seen.enqueue(first.chat_id, first.id, _encode_post(post)):
            return None
        return first.chat_id, first.id, post

    def _register_handlers(self) -> None:
        sources = self.cfg.sources

        @self.tg.on(events.NewMessage(chats=sources))
        async def on_message(event: events.NewMessage.Event) -> None:
            if event.message.grouped_id:
                return
            item = await self._make_post([event.message])
            if item:
                await self.queue.put(item)

        @self.tg.on(events.Album(chats=sources))
        async def on_album(event: events.Album.Event) -> None:
            item = await self._make_post(list(event.messages))
            if item:
                await self.queue.put(item)

    # ---------------- MAX ----------------
    @staticmethod
    def _attach(item: MediaItem):
        cls = {"photo": Photo, "video": Video}.get(item.kind, File)
        return cls(raw=item.data, name=item.name)

    async def _publish(self, post: Post) -> None:
        chat_id = self.cfg.max_chat_id
        text_parts = split_text(build_text(post, self.cfg.signature))
        groups = chunks(post.media, MAX_ATTACHMENTS)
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

        # Восстановить outbox после рестарта.
        for row in self.seen.pending():
            await self.queue.put((row["chat_id"], row["msg_id"], _decode_post(row["payload"])))
        log.info("В очереди на отправку: %s", self.queue.qsize())

        while True:
            chat_id, msg_id, post = await self.queue.get()
            try:
                attempt = 0
                while True:
                    try:
                        await self._publish(post)
                        self.seen.mark_sent(chat_id, msg_id)
                        log.info("✅ Переслано: %s", post.source_link or post.source_title)
                        break
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:  # noqa: BLE001
                        attempt = self.seen.record_failure(chat_id, msg_id, repr(exc))
                        delay = min(5 * (2 ** min(attempt - 1, 6)), 300)
                        log.exception("Ошибка отправки в MAX; повтор через %s сек. (попытка %s)", delay, attempt)
                        await asyncio.sleep(delay)
            finally:
                self.queue.task_done()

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
