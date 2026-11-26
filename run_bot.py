"""Start the bot.

    python run_bot.py                      uses config.toml next to this file
    python run_bot.py --config my.toml     another config (relative paths start at this folder)
    python run_bot.py --dry-run            never send orders, whatever the config says

Stop it with Ctrl+C (or SIGTERM / Ctrl+Break from a service manager); it disconnects cleanly and
writes a final status file. Exit codes: 0 stopped normally, 1 stopped by a safety check, 2 config error.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import sys
from typing import Optional, Sequence

from stockbot import APP_NAME, __version__
from stockbot.bot import TradingBot
from stockbot.config import ConfigError, load_config
from stockbot.connection import FatalError
from stockbot.log_setup import setup_logging
from stockbot.paths import resolve
from stockbot.strategy import SmaCrossStrategy

log = logging.getLogger(APP_NAME)

DISCLAIMER = ("For education only, not financial advice. Trading involves risk of loss; use a paper "
              "account first. Full text: DISCLAIMER.md")


def parse_args(argv: Optional[Sequence[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="IBKR stock bot template. Paper trading first.", epilog=DISCLAIMER)
    parser.add_argument("--config", default="config.toml", help="TOML config file (default: config.toml)")
    parser.add_argument("--dry-run", action="store_true", help="log orders instead of sending them")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser.parse_args(argv)


def install_stop_signals() -> None:
    """Treat SIGTERM (Linux service stop) and SIGBREAK (Windows Ctrl+Break) like Ctrl+C."""
    def stop(signum: int, frame: object) -> None:
        raise KeyboardInterrupt

    for name in ("SIGTERM", "SIGBREAK"):
        sig = getattr(signal, name, None)
        if sig is not None:
            signal.signal(sig, stop)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    config_path = resolve(args.config)
    try:
        config = load_config(config_path)
    except ConfigError as exc:
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
        log.error("Config %s: %s", config_path, exc)
        return 2

    setup_logging(config.logging, APP_NAME)
    log.info("Config: %s", config_path)
    strategy = SmaCrossStrategy(config.strategy.fast_period, config.strategy.slow_period)
    bot = TradingBot(config, strategy, dry_run=args.dry_run or config.trading.dry_run)
    install_stop_signals()
    try:
        asyncio.run(bot.run())
    except KeyboardInterrupt:
        log.info("Stop requested")
    except FatalError as exc:
        log.critical("Stopped by a safety check: %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
