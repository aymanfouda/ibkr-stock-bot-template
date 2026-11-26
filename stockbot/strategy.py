"""Strategies turn completed bars into a target position.

A strategy only answers one question: "given these closes, should the bot be LONG or FLAT?".
It never sees the broker, orders or positions, which keeps it easy to read, replace and backtest.
The included simple moving average (SMA) crossover is a demo of the interface, not a recommendation.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, Sequence


class Target(str, Enum):
    LONG = "LONG"
    FLAT = "FLAT"


@dataclass(frozen=True)
class StrategyView:
    """The strategy's answer plus the values behind it (shown in logs and in the status file)."""

    target: Optional[Target]
    values: dict[str, float] = field(default_factory=dict)


class Strategy(ABC):
    name: str = "strategy"

    @property
    @abstractmethod
    def min_bars(self) -> int:
        """Completed bars needed before the strategy can give an answer."""

    @abstractmethod
    def evaluate(self, closes: Sequence[float]) -> StrategyView:
        """Return the target position for the latest completed bar."""

    def describe(self) -> str:
        return self.name


def sma(values: Sequence[float], period: int) -> float:
    """Simple moving average of the last ``period`` values."""
    if period <= 0:
        raise ValueError("period must be positive")
    if len(values) < period:
        raise ValueError(f"need {period} values, got {len(values)}")
    return sum(values[-period:]) / period


class SmaCrossStrategy(Strategy):
    """LONG while the fast SMA is above the slow SMA, FLAT otherwise."""

    name = "sma_cross"

    def __init__(self, fast_period: int, slow_period: int) -> None:
        if not 0 < fast_period < slow_period:
            raise ValueError("need 0 < fast_period < slow_period")
        self._fast = fast_period
        self._slow = slow_period

    @property
    def min_bars(self) -> int:
        return self._slow

    def evaluate(self, closes: Sequence[float]) -> StrategyView:
        if len(closes) < self._slow:
            return StrategyView(target=None)
        fast = sma(closes, self._fast)
        slow = sma(closes, self._slow)
        target = Target.LONG if fast > slow else Target.FLAT
        return StrategyView(target=target, values={"sma_fast": fast, "sma_slow": slow})

    def describe(self) -> str:
        return f"{self.name}({self._fast}, {self._slow})"
