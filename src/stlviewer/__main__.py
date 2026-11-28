"""Entry point: ``python -m stlviewer``."""

from __future__ import annotations

import logging
import sys

import discord

from .bot import StlViewer
from .config import ConfigError, Settings

log = logging.getLogger("stlviewer")


def main() -> None:
    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc

    logging.basicConfig(
        level=getattr(logging, settings.log_level, logging.INFO),
        format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
    )
    logging.getLogger("discord").setLevel(logging.WARNING)
    logging.getLogger("discord.http").setLevel(logging.WARNING)

    log.info(
        "starting STLVIEWER (size=%dpx, frames=%d, workers=%d)",
        settings.render.size,
        settings.render.frames,
        settings.max_concurrent,
    )

    bot = StlViewer(settings)
    try:
        bot.run(settings.token, log_handler=None)
    except discord.PrivilegedIntentsRequired as exc:
        print(
            "The MESSAGE CONTENT intent is not enabled for this bot.\n"
            "Open https://discord.com/developers/applications, pick your app,\n"
            "Bot -> Privileged Gateway Intents -> enable 'Message Content Intent'.",
            file=sys.stderr,
        )
        raise SystemExit(3) from exc
    except discord.LoginFailure as exc:
        print("Discord rejected the token. Check DISCORD_TOKEN in .env.", file=sys.stderr)
        raise SystemExit(4) from exc


if __name__ == "__main__":
    main()
