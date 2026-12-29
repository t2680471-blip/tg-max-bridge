import asyncio

from bridge.core import Bridge
from bridge.storage import Seen
from bridge.transform import MediaItem, Post, build_text, chunks, should_skip, split_text


def test_split_respects_limit():
    text = ("абзац " * 300 + "\n\n") * 5
    parts = split_text(text, 1000)
    assert all(len(p) <= 1000 for p in parts)
    assert "".join(parts).replace(" ", "").replace("\n", "") == text.replace(" ", "").replace("\n", "")


def test_split_short():
    assert split_text("привет") == ["привет"]
    assert split_text("") == []


def test_signature():
    p = Post("Канал", "https://t.me/ch/5", "Текст")
    assert build_text(p, True) == "Текст\n\n📢 Канал\nhttps://t.me/ch/5"
    assert build_text(p, False) == "Текст"
    assert build_text(Post("Канал", None, ""), True) == "📢 Канал"


def test_skip():
    assert should_skip("Купи! #Реклама", ["#реклама"])
    assert not should_skip("новости", ["#реклама"])


def test_chunks():
    assert chunks([1, 2, 3], 2) == [[1, 2], [3]]
    assert chunks([], 10) == [[]]


def test_seen(tmp_path):
    s = Seen(str(tmp_path))
    assert s.check_and_add(1, 1)
    assert not s.check_and_add(1, 1)
    assert Seen(str(tmp_path)).check_and_add(1, 2)


class FakeMax:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text=None, attachments=None):
        self.sent.append((chat_id, text, attachments))


def _bridge(monkeypatch):
    import bridge.core as core
    monkeypatch.setattr(core, "SEND_DELAY", 0)
    b = Bridge.__new__(Bridge)
    b.cfg = type("C", (), {"max_chat_id": 42, "signature": False})()
    b.max = FakeMax()
    return b


def test_publish_album_and_long_text(monkeypatch):
    b = _bridge(monkeypatch)
    media = [MediaItem("photo", b"x", f"{i}.jpg") for i in range(12)]
    asyncio.run(b._publish(Post("К", None, "а" * 5000, media)))
    sent = b.max.sent
    assert len(sent) == 3                       # 10 фото + 2 фото + хвост текста
    assert len(sent[0][2]) == 10 and len(sent[0][1]) <= 4000
    assert len(sent[1][2]) == 2 and sent[1][1] is None
    assert sent[2][2] is None and sent[2][1]


def test_publish_text_only(monkeypatch):
    b = _bridge(monkeypatch)
    asyncio.run(b._publish(Post("К", None, "привет")))
    assert b.max.sent == [(42, "привет", None)]

def test_outbox_survives_restart_and_marks_only_after_success(tmp_path):
    s = Seen(str(tmp_path))
    payload = {"text": "hello", "media": []}
    assert s.enqueue(100, 200, payload)
    assert not s.enqueue(100, 200, payload)

    restored = Seen(str(tmp_path))
    rows = restored.pending()
    assert len(rows) == 1
    assert rows[0]["payload"] == payload
    assert rows[0]["attempts"] == 0

    assert restored.record_failure(100, 200, "temporary") == 1
    restored.mark_sent(100, 200)
    assert restored.pending() == []
    assert not restored.enqueue(100, 200, payload)
