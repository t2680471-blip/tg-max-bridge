"""python -m bridge [--list-max-chats]"""
import argparse
import asyncio
import logging

from .config import Config
from .core import Bridge


def main() -> None:
    parser = argparse.ArgumentParser(description="Мост Telegram → MAX")
    parser.add_argument("--list-max-chats", action="store_true", help="показать ID чатов и каналов MAX")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("telethon").setLevel(logging.WARNING)

    bridge = Bridge(Config.load())
    try:
        asyncio.run(bridge.list_max_chats() if args.list_max_chats else bridge.run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
