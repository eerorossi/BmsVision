"""Entry point: ``python -m bmsvision`` (or the ``bmsvision`` command)."""

from __future__ import annotations

import asyncio
import logging
import sys

from . import __version__
from .app import App
from .config import Config, ConfigError


def main() -> int:
    if "--version" in sys.argv[1:]:
        print(f"bmsvision {__version__}")
        return 0
    try:
        cfg = Config.from_env()
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    logging.basicConfig(
        level=getattr(logging, cfg.log_level),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if cfg.log_level != "DEBUG":
        for noisy in ("bleak", "bleak_retry_connector", "aiomqtt", "dbus_fast"):
            logging.getLogger(noisy).setLevel(logging.WARNING)

    try:
        asyncio.run(App(cfg).run())
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
