"""Pre-trade checks. Every order passes through ``check_order`` before it reaches IBKR."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RiskSettings:
    order_quantity: int = 10
    max_position_shares: int = 100
    max_order_value: float = 5000.0
    max_orders_per_day: int = 20


@dataclass(frozen=True)
class OrderIntent:
    symbol: str
    action: str  # "BUY" or "SELL"
    quantity: int
    reference_price: float
    reason: str

    @property
    def signed_quantity(self) -> int:
        return self.quantity if self.action == "BUY" else -self.quantity


@dataclass(frozen=True)
class RiskDecision:
    allowed: bool
    reason: str = ""


def check_order(intent: OrderIntent, position: float, orders_today: int, limits: RiskSettings) -> RiskDecision:
    """Return whether ``intent`` may be sent, given the current position and today's order count."""
    if intent.action not in ("BUY", "SELL"):
        return RiskDecision(False, f"unknown action {intent.action!r}")
    if intent.quantity <= 0:
        return RiskDecision(False, "quantity must be positive")
    if intent.reference_price <= 0:
        return RiskDecision(False, "no valid reference price")
    position_after = position + intent.signed_quantity
    if abs(position_after) > limits.max_position_shares:
        return RiskDecision(False, f"position would be {position_after:g} shares, limit "
                                   f"{limits.max_position_shares}")
    value = intent.quantity * intent.reference_price
    if value > limits.max_order_value:
        return RiskDecision(False, f"order value {value:,.2f} above limit {limits.max_order_value:,.2f}")
    if orders_today >= limits.max_orders_per_day:
        return RiskDecision(False, f"daily order limit reached ({limits.max_orders_per_day})")
    return RiskDecision(True)
