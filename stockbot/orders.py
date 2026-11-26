"""Order placement and tracking.

* At most one working order per symbol; the bot waits for it to finish before it sends another.
* Every order carries ``orderRef = "stockbot:<SYMBOL>"``, so after a restart or a reconnect the bot
  recognises its own working orders at IBKR and keeps tracking them.
* Unfilled orders are cancelled after ``order_timeout_sec``.
* Status changes, fills and commissions are logged as IBKR reports them.
* In dry-run mode nothing is sent. Optionally IBKR checks the order with a "what-if" request,
  which returns the margin impact and commission without placing anything.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from datetime import date
from typing import Callable, Iterable, Optional

from ib_async import IB, CommissionReport, Contract, Fill, LimitOrder, MarketOrder, Order, Trade
from ib_async.util import UNSET_DOUBLE

from .config import TradingSettings
from .risk import OrderIntent

log = logging.getLogger(__name__)

ORDER_REF_PREFIX = "stockbot"
WHAT_IF_TIMEOUT_SEC = 10.0


def limit_price(intent: OrderIntent, offset_bps: float, min_tick: float) -> float:
    """Reference price moved by ``offset_bps`` (up for buys, down for sells), rounded to the tick.

    A positive offset makes the order marketable (it crosses the spread); a negative one places a
    passive order that waits for the price to come to it. Buys round down and sells round up, so
    the price never goes past the configured offset.
    """
    tick = min_tick if min_tick > 0 else 0.01
    if intent.action == "BUY":
        ticks = math.floor(intent.reference_price * (1 + offset_bps / 10000.0) / tick + 1e-9)
    else:
        ticks = math.ceil(intent.reference_price * (1 - offset_bps / 10000.0) / tick - 1e-9)
    decimals = max(0, -math.floor(math.log10(tick)))
    return round(ticks * tick, decimals)


def describe_order(symbol: str, order: Order) -> str:
    text = f"{order.action} {order.totalQuantity:g} {symbol} {order.orderType}"
    if order.orderType == "LMT":
        text += f" {order.lmtPrice:g}"
    return text


class OrderManager:
    def __init__(self, ib: IB, settings: TradingSettings, dry_run: bool, record: Callable[[str], None]) -> None:
        self._ib = ib
        self._settings = settings
        self._dry_run = dry_run
        self._record = record
        self._working: dict[str, Trade] = {}
        self._placed_at: dict[int, float] = {}
        self._cancel_sent: set[int] = set()
        self._day: Optional[date] = None
        self._count_today = 0

    @property
    def dry_run(self) -> bool:
        return self._dry_run

    def orders_today(self, today: date) -> int:
        if today != self._day:
            self._day = today
            self._count_today = 0
        return self._count_today

    def working_trade(self, symbol: str) -> Optional[Trade]:
        """The symbol's working order, or None when nothing is working."""
        trade = self._working.get(symbol)
        if trade is not None and trade.isDone():
            del self._working[symbol]
            self._placed_at.pop(trade.order.orderId, None)  # keep the bookkeeping bounded
            self._cancel_sent.discard(trade.order.orderId)
            return None
        return trade

    def build_order(self, intent: OrderIntent, account: str, min_tick: float) -> Order:
        if self._settings.order_type == "MKT":
            order: Order = MarketOrder(intent.action, intent.quantity)
        else:
            price = limit_price(intent, self._settings.limit_offset_bps, min_tick)
            order = LimitOrder(intent.action, intent.quantity, price)
        order.account = account
        order.tif = "DAY"
        order.outsideRth = False
        order.orderRef = f"{ORDER_REF_PREFIX}:{intent.symbol}"
        return order

    async def submit(self, contract: Contract, intent: OrderIntent, account: str, min_tick: float,
                     today: date) -> Optional[Trade]:
        """Send the order (or, in dry-run mode, only log and optionally what-if it)."""
        order = self.build_order(intent, account, min_tick)
        text = describe_order(intent.symbol, order)
        if self._dry_run:
            self._record(f"DRY RUN, not sent: {text} ({intent.reason})")
            if self._settings.what_if_in_dry_run:
                await self._what_if(contract, order, text)
            return None

        trade = self._ib.placeOrder(contract, order)
        self._attach(trade)
        self._working[intent.symbol] = trade
        self._placed_at[order.orderId] = time.monotonic()
        self.orders_today(today)
        self._count_today += 1
        self._record(f"Placed order {order.orderId}: {text} ({intent.reason})")
        return trade

    def adopt_open_orders(self, symbols: Iterable[str]) -> int:
        """After a (re)connect, track this bot's orders that are still working at IBKR.

        ib_async creates new Trade objects after a reconnect, so the old ones are dropped first;
        an order that filled while the connection was down simply no longer appears here, and the
        refreshed position tells the bot what happened.
        """
        wanted = set(symbols)
        self._working.clear()
        adopted = 0
        for trade in self._ib.openTrades():
            symbol = trade.contract.symbol
            if not (trade.order.orderRef or "").startswith(ORDER_REF_PREFIX + ":") or symbol not in wanted:
                continue
            self._attach(trade)
            self._working[symbol] = trade
            self._placed_at.setdefault(trade.order.orderId, time.monotonic())
            adopted += 1
            log.info("Tracking working order %d: %s, status %s", trade.order.orderId,
                     describe_order(symbol, trade.order), trade.orderStatus.status)
        return adopted

    def cancel_stale(self) -> None:
        """Cancel working orders that are older than ``order_timeout_sec``."""
        now = time.monotonic()
        for symbol in list(self._working):
            trade = self.working_trade(symbol)
            if trade is None:
                continue
            order_id = trade.order.orderId
            age = now - self._placed_at.get(order_id, now)
            if age >= self._settings.order_timeout_sec and order_id not in self._cancel_sent:
                self._cancel_sent.add(order_id)
                self._record(f"Cancelling order {order_id} ({symbol}): not filled after {age:.0f} s")
                self._ib.cancelOrder(trade.order)

    def _attach(self, trade: Trade) -> None:
        if self._on_status not in trade.statusEvent:
            trade.statusEvent += self._on_status
            trade.fillEvent += self._on_fill
            trade.commissionReportEvent += self._on_commission

    def _on_status(self, trade: Trade) -> None:
        status = trade.orderStatus
        message = f"Order {trade.order.orderId} {trade.contract.symbol}: {status.status}"
        if status.filled:
            message += f", filled {status.filled:g}/{trade.order.totalQuantity:g} avg {status.avgFillPrice:g}"
        last = trade.log[-1] if trade.log else None
        if last is not None and last.message and last.errorCode:
            message += f" (IBKR {last.errorCode}: {last.message})"
        if trade.isDone():
            self._record(message)
        else:
            log.info(message)

    def _on_fill(self, trade: Trade, fill: Fill) -> None:
        execution = fill.execution
        self._record(f"Fill {trade.contract.symbol}: {execution.side} {execution.shares:g} @ "
                     f"{execution.price:g} on {execution.exchange} (exec {execution.execId})")

    def _on_commission(self, trade: Trade, fill: Fill, report: CommissionReport) -> None:
        realized = report.realizedPNL
        realized_text = f", realized P&L {realized:,.2f}" if realized != UNSET_DOUBLE else ""
        log.info("Commission %s exec %s: %.2f %s%s", trade.contract.symbol, report.execId,
                 report.commission, report.currency, realized_text)

    async def _what_if(self, contract: Contract, order: Order, text: str) -> None:
        try:
            state = await asyncio.wait_for(self._ib.whatIfOrderAsync(contract, order), WHAT_IF_TIMEOUT_SEC)
        except asyncio.TimeoutError:
            log.warning("What-if check for %s timed out", text)
            return
        if not state:
            log.warning("What-if check for %s was rejected by IBKR (see the error above)", text)
            return
        commission = state.commission if state.commission != UNSET_DOUBLE else float("nan")
        log.info("What-if %s: initial margin change %s, maintenance margin change %s, commission %.2f %s%s",
                 text, state.initMarginChange or "n/a", state.maintMarginChange or "n/a", commission,
                 state.commissionCurrency, f", warning: {state.warningText}" if state.warningText else "")
