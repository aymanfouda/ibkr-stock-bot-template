"""Configuration: one TOML file, loaded into frozen dataclasses and checked before the bot starts.

Unknown keys are rejected (a typo such as ``max_postion_shares`` would otherwise be ignored
silently and the default would apply), and every value is checked for type and range.
"""

from __future__ import annotations

import re
import tomllib
import typing
from dataclasses import dataclass, field, fields
from typing import Any

from .connection import ConnectionSettings
from .log_setup import LogSettings
from .risk import RiskSettings

# Bar sizes accepted by IBKR for keepUpToDate requests, with their length in seconds.
BAR_SECONDS: dict[str, int] = {
    "1 min": 60, "2 mins": 120, "3 mins": 180, "5 mins": 300, "10 mins": 600,
    "15 mins": 900, "20 mins": 1200, "30 mins": 1800, "1 hour": 3600,
}
ORDER_TYPES = ("LMT", "MKT")
MAX_LIMIT_OFFSET_BPS = 500  # 5 %: anything further from the last price is almost certainly a typo
SYMBOL_PATTERN = re.compile(r"^[A-Z][A-Z0-9.]{0,9}$")
DURATION_PATTERN = re.compile(r"^\d+ [SDWMY]$")


class ConfigError(ValueError):
    """The configuration file is missing, unreadable or invalid."""


@dataclass(frozen=True)
class TradingSettings:
    symbols: tuple[str, ...] = ("AAPL",)
    exchange: str = "SMART"
    primary_exchange: str = ""
    currency: str = "USD"
    allow_live_account: bool = False
    dry_run: bool = True
    what_if_in_dry_run: bool = True
    order_type: str = "LMT"
    limit_offset_bps: float = 5.0
    order_timeout_sec: float = 120.0
    act_on_startup_signal: bool = False
    entry_cutoff_min_before_close: float = 15.0


@dataclass(frozen=True)
class StrategySettings:
    bar_size: str = "5 mins"
    history_duration: str = "5 D"
    fast_period: int = 10
    slow_period: int = 30


@dataclass(frozen=True)
class FileSettings:
    control_file: str = "state/control.json"
    status_file: str = "state/status.json"
    status_interval_sec: float = 5.0


@dataclass(frozen=True)
class AppConfig:
    connection: ConnectionSettings = field(default_factory=ConnectionSettings)
    trading: TradingSettings = field(default_factory=TradingSettings)
    risk: RiskSettings = field(default_factory=RiskSettings)
    strategy: StrategySettings = field(default_factory=StrategySettings)
    files: FileSettings = field(default_factory=FileSettings)
    logging: LogSettings = field(default_factory=LogSettings)


def load_config(path: str) -> AppConfig:
    """Read, type-check and validate the TOML file at ``path``."""
    try:
        with open(path, "rb") as handle:
            raw = tomllib.load(handle)
    except FileNotFoundError:
        raise ConfigError("file not found (copy config.example.toml to config.toml and edit it)") from None
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"not valid TOML: {exc}") from None

    sections = {f.name: f for f in fields(AppConfig)}
    unknown = sorted(set(raw) - set(sections))
    if unknown:
        raise ConfigError(f"unknown section(s): {', '.join(unknown)}")

    hints = typing.get_type_hints(AppConfig)
    built = {name: _build(hints[name], raw.get(name, {}), name) for name in sections}
    config = AppConfig(**built)
    _validate(config)
    return config


def _build(cls: type, raw: Any, section: str) -> Any:
    if not isinstance(raw, dict):
        raise ConfigError(f"[{section}] must be a table")
    hints = typing.get_type_hints(cls)
    unknown = sorted(set(raw) - set(hints))
    if unknown:
        raise ConfigError(f"[{section}] unknown key(s): {', '.join(unknown)}")
    values = {name: _coerce(value, hints[name], f"{section}.{name}") for name, value in raw.items()}
    return cls(**values)


def _coerce(value: Any, hint: Any, where: str) -> Any:
    if hint is bool:
        if isinstance(value, bool):
            return value
    elif hint is int:
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    elif hint is float:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
    elif hint is str:
        if isinstance(value, str):
            return value
    elif typing.get_origin(hint) is tuple:
        item_type = typing.get_args(hint)[0]
        if isinstance(value, list):
            return tuple(_coerce(item, item_type, f"{where}[{i}]") for i, item in enumerate(value))
    else:
        raise ConfigError(f"{where}: unsupported setting type {hint}")
    expected = getattr(hint, "__name__", str(hint))
    raise ConfigError(f"{where}: expected {expected}, got {type(value).__name__} ({value!r})")


def _validate(config: AppConfig) -> None:
    problems: list[str] = []

    def need(condition: bool, message: str) -> None:
        if not condition:
            problems.append(message)

    c = config.connection
    need(0 < c.port < 65536, "connection.port must be 1..65535")
    need(c.client_id >= 0, "connection.client_id must be 0 or more")
    need(c.connect_timeout_sec > 0, "connection.connect_timeout_sec must be positive")
    need(len(c.reconnect_backoff_sec) > 0 and all(s > 0 for s in c.reconnect_backoff_sec),
         "connection.reconnect_backoff_sec needs at least one positive value")
    need(c.heartbeat_sec >= 5, "connection.heartbeat_sec must be 5 or more")

    t = config.trading
    need(len(t.symbols) > 0, "trading.symbols must list at least one symbol")
    for symbol in t.symbols:
        need(bool(SYMBOL_PATTERN.match(symbol)), f"trading.symbols: {symbol!r} is not an upper-case stock symbol")
    need(len(set(t.symbols)) == len(t.symbols), "trading.symbols contains duplicates")
    need(t.order_type in ORDER_TYPES, f"trading.order_type must be one of {', '.join(ORDER_TYPES)}")
    need(abs(t.limit_offset_bps) <= MAX_LIMIT_OFFSET_BPS,
         f"trading.limit_offset_bps must be between -{MAX_LIMIT_OFFSET_BPS} and {MAX_LIMIT_OFFSET_BPS}")
    need(t.order_timeout_sec >= 5, "trading.order_timeout_sec must be 5 or more")
    need(t.entry_cutoff_min_before_close >= 0, "trading.entry_cutoff_min_before_close must be 0 or more")
    need(t.dry_run or not c.readonly, "connection.readonly = true can only be used with trading.dry_run = true")

    r = config.risk
    need(r.order_quantity > 0, "risk.order_quantity must be positive")
    need(r.max_position_shares >= r.order_quantity, "risk.max_position_shares must be >= risk.order_quantity")
    need(r.max_order_value > 0, "risk.max_order_value must be positive")
    need(r.max_orders_per_day > 0, "risk.max_orders_per_day must be positive")

    s = config.strategy
    need(s.bar_size in BAR_SECONDS, f"strategy.bar_size must be one of: {', '.join(BAR_SECONDS)}")
    need(bool(DURATION_PATTERN.match(s.history_duration)), "strategy.history_duration looks like '5 D' or '2 W'")
    need(0 < s.fast_period < s.slow_period, "strategy needs 0 < fast_period < slow_period")

    f = config.files
    need(f.status_interval_sec >= 1, "files.status_interval_sec must be 1 or more")

    lg = config.logging
    need(lg.level.upper() in ("DEBUG", "INFO", "WARNING", "ERROR"), "logging.level must be DEBUG, INFO, WARNING or ERROR")
    need(lg.max_file_mb > 0 and lg.backup_count >= 0, "logging.max_file_mb must be positive, backup_count 0 or more")
    need(lg.keep_days > 0 and lg.max_total_mb > 0, "logging.keep_days and logging.max_total_mb must be positive")

    if problems:
        raise ConfigError("invalid configuration:\n  - " + "\n  - ".join(problems))
