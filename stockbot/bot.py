"""The trading loop: completed bars -> strategy target -> pre-trade checks -> orders.

Flow for every symbol:

1. After each (re)connect: contract details (conId, tick size, trading sessions), then a
   historical bar request with ``keepUpToDate=True``, which streams the bar being built.
2. When a new bar starts, the previous one is complete. The strategy sees the closes of completed
   bars only and answers LONG or FLAT.
3. The bot compares the target with the real position at IBKR (never with a local counter) and,
   when they differ, sends one order through the checks: connection, pause switch, market open,
   no new entries just before the close, position and order value limits, daily order limit.

Until the first crossover after start-up the bot only watches (unless ``act_on_startup_signal``),
so starting it in the middle of a trend does not buy at a random point.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections import deque
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional, Sequence

from ib_async import IB, BarData, BarDataList, ContractDetails, Stock

from . import APP_NAME, __version__
from .config import BAR_SECONDS, AppConfig
from .connection import ConnectionManager, FatalError, RetryableError, is_paper_account, mask_account
from .control import ControlFile, write_json_atomic
from .market_hours import MarketCalendar
from .orders import OrderManager, describe_order
from .paths import resolve
from .risk import OrderIntent, check_order
from .strategy import Strategy, StrategyView, Target

log = logging.getLogger(__name__)

LIVE_MARKET_DATA = 1  # reqMarketDataType: 1 = live. The bot never asks for delayed data.
HOUSEKEEPING_SEC = 1.0
RETRY_SYMBOL_SEC = 60.0
EVENTS_KEPT = 50
MIN_BARS_KEPT = 500


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(moment: Optional[datetime]) -> Optional[str]:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds") if moment else None


@dataclass
class SymbolState:
    symbol: str
    contract: Stock
    armed: bool
    details: Optional[ContractDetails] = None
    calendar: Optional[MarketCalendar] = None
    bars: Optional[BarDataList] = None
    view: Optional[StrategyView] = None
    target: Optional[Target] = None
    simulated_target: Optional[Target] = None
    last_bar_time: Optional[datetime] = None
    last_price: Optional[float] = None
    note: str = ""
    busy: bool = False

    @property
    def min_tick(self) -> float:
        return self.details.minTick if self.details else 0.01


class TradingBot:
    def __init__(self, config: AppConfig, strategy: Strategy, dry_run: bool) -> None:
        self._cfg = config
        self._strategy = strategy
        self._ib = IB()
        trading = config.trading
        self._symbols = {
            symbol: SymbolState(
                symbol=symbol,
                contract=Stock(symbol, trading.exchange, trading.currency, primaryExchange=trading.primary_exchange),
                armed=trading.act_on_startup_signal,
            )
            for symbol in trading.symbols
        }
        self._events: deque[dict[str, Any]] = deque(maxlen=EVENTS_KEPT)
        self._orders = OrderManager(self._ib, trading, dry_run, self._record)
        self._control = ControlFile(resolve(config.files.control_file))
        self._status_path = resolve(config.files.status_file)
        self._connection = ConnectionManager(self._ib, config.connection, self._on_ready)
        self._bar_seconds = BAR_SECONDS[config.strategy.bar_size]
        self._max_bars = max(MIN_BARS_KEPT, 3 * strategy.min_bars)
        self._account = ""
        self._ready = False
        self._started_at = utc_now()
        self._tasks: set[asyncio.Task[None]] = set()
        self._status_warned = False
        self._ib.disconnectedEvent += self._on_disconnected

    # ----------------------------------------------------------------- lifecycle

    async def run(self) -> None:
        """Run until cancelled (Ctrl+C) or until a FatalError stops the bot."""
        cfg = self._cfg
        log.info("%s %s | symbols %s | %s on %s bars | %s", APP_NAME, __version__, ", ".join(self._symbols),
                 self._strategy.describe(), cfg.strategy.bar_size,
                 "DRY RUN (no orders are sent)" if self._orders.dry_run else "ORDERS ENABLED")
        log.info("For education only, not financial advice. Trading involves risk of loss; test on a paper "
                 "account first (see DISCLAIMER.md).")
        self._control.refresh()
        stop = asyncio.Event()
        connection = asyncio.create_task(self._connection.run(stop), name="connection")
        housekeeping = asyncio.create_task(self._housekeeping(stop), name="housekeeping")
        try:
            done, _ = await asyncio.wait({connection, housekeeping}, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            stop.set()
            pending = [connection, housekeeping, *self._tasks]
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            self._ready = False
            self._write_status(running=False)
            log.info("Bot stopped")

    async def _on_ready(self) -> None:
        """Called by the connection manager after every connect (and after a 1101 data loss)."""
        self._ready = False
        self._account = self._resolve_account()
        paper = is_paper_account(self._account)
        if not paper and not self._cfg.trading.allow_live_account:
            raise FatalError(f"account {mask_account(self._account)} is a LIVE account; this bot trades paper "
                             "accounts only unless trading.allow_live_account = true")
        self._ib.reqMarketDataType(LIVE_MARKET_DATA)

        for state in self._symbols.values():
            try:
                await self._prepare_symbol(state)
            except RetryableError as exc:
                self._set_note(state, f"not ready: {exc}; retrying every {RETRY_SYMBOL_SEC:.0f} s")

        adopted = self._orders.adopt_open_orders(self._symbols)
        self._ready = True
        self._record(f"Ready: account {mask_account(self._account)} ({'paper' if paper else 'LIVE'}), "
                     f"{adopted} working order(s) of this bot found")
        for state in self._symbols.values():
            if state.bars:
                self._evaluate(state)

    def _on_disconnected(self) -> None:
        self._ready = False
        for state in self._symbols.values():
            state.bars = None  # the subscription died with the connection

    def _resolve_account(self) -> str:
        accounts = self._ib.managedAccounts()
        configured = self._cfg.connection.account
        if configured:
            if configured not in accounts:
                raise FatalError(f"account {mask_account(configured)} is not part of this TWS login")
            return configured
        if len(accounts) == 1:
            return accounts[0]
        if not accounts:
            raise RetryableError("TWS reported no accounts yet")
        raise FatalError("this login has several accounts; set connection.account in the config")

    # ------------------------------------------------------------------ market data

    async def _prepare_symbol(self, state: SymbolState) -> None:
        details_list = await self._ib.reqContractDetailsAsync(state.contract)
        if not details_list:
            raise RetryableError("no contract details (unknown symbol or no answer)")
        if len(details_list) > 1:
            raise FatalError(f"{state.symbol} is ambiguous ({len(details_list)} contracts); set trading.primary_exchange")
        details = details_list[0]
        state.contract.conId = details.contract.conId
        state.details = details
        state.calendar = MarketCalendar.from_details(details, utc_now())
        log.info("%s: conId %d, %s, min tick %g, market %s", state.symbol, details.contract.conId,
                 details.longName, details.minTick, state.calendar.describe(utc_now()))
        await self._subscribe_bars(state)
        self._set_note(state, "")

    async def _subscribe_bars(self, state: SymbolState) -> None:
        if state.bars is not None and self._ib.isConnected():
            self._ib.cancelHistoricalData(state.bars)  # same connection, re-requesting after data loss
        state.bars = None
        settings = self._cfg.strategy
        bars = await self._ib.reqHistoricalDataAsync(
            state.contract,
            endDateTime="",
            durationStr=settings.history_duration,
            barSizeSetting=settings.bar_size,
            whatToShow="TRADES",
            useRTH=True,
            formatDate=2,
            keepUpToDate=True,
        )
        if not bars:
            raise RetryableError("no historical bars (market data permissions for this symbol?)")
        self._trim(bars)
        bars.updateEvent += self._on_bar_update
        state.bars = bars
        state.last_price = bars[-1].close
        log.info("%s: %d bars loaded, last %s close %g", state.symbol, len(bars), iso(bars[-1].date),
                 bars[-1].close)

    def _on_bar_update(self, bars: BarDataList, has_new_bar: bool) -> None:
        state = self._symbols.get(bars.contract.symbol)
        if state is None or state.bars is not bars:
            return
        self._trim(bars)
        state.last_price = bars[-1].close
        if has_new_bar:
            self._evaluate(state)

    def _trim(self, bars: BarDataList) -> None:
        """Keep memory bounded: a keepUpToDate list would otherwise grow for as long as the bot runs."""
        excess = len(bars) - self._max_bars
        if excess > 0:
            del bars[:excess]

    def _completed_bars(self, bars: BarDataList, now: datetime) -> Sequence[BarData]:
        last_start = bars[-1].date
        if isinstance(last_start, datetime) and last_start + timedelta(seconds=self._bar_seconds) > now:
            return bars[:-1]  # the last bar is still being built
        return bars

    # ------------------------------------------------------------------ decisions

    def _evaluate(self, state: SymbolState) -> None:
        if not state.bars:
            return
        completed = self._completed_bars(state.bars, utc_now())
        view = self._strategy.evaluate([bar.close for bar in completed])
        state.view = view
        state.last_bar_time = completed[-1].date if completed else None
        if view.target is None:
            log.info("%s: %d completed bars, %d needed for a signal", state.symbol, len(completed),
                     self._strategy.min_bars)
            return

        values = ", ".join(f"{name} {value:.4f}" for name, value in view.values.items())
        previous, state.target = state.target, view.target
        if previous is None:
            log.info("%s: target %s at bar %s (%s)%s", state.symbol, view.target.value, iso(state.last_bar_time),
                     values, "" if state.armed else "; waiting for the next crossover before trading")
        elif previous != view.target:
            state.armed = True
            self._record(f"{state.symbol}: signal {previous.value} -> {view.target.value} at bar "
                         f"{iso(state.last_bar_time)} ({values})")
        if state.armed:
            self._schedule_reconcile(state)

    def _schedule_reconcile(self, state: SymbolState) -> None:
        if state.busy:
            return
        task = asyncio.create_task(self._reconcile(state), name=f"reconcile-{state.symbol}")
        self._tasks.add(task)
        task.add_done_callback(self._task_done)

    def _task_done(self, task: asyncio.Task[None]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            log.error("Task %s failed", task.get_name(), exc_info=task.exception())

    async def _reconcile(self, state: SymbolState) -> None:
        """Bring the IBKR position in line with the strategy target, if every check allows it."""
        state.busy = True
        try:
            if not self._ready or state.target is None or state.calendar is None:
                return
            now = utc_now()
            desired = self._cfg.risk.order_quantity if state.target == Target.LONG else 0
            position = self._position(state)
            delta = desired - position
            if delta == 0 or (self._orders.dry_run and state.simulated_target == state.target):
                self._set_note(state, "")
                return
            working = self._orders.working_trade(state.symbol)
            if working is not None:
                self._set_note(state, f"waiting for working order {working.order.orderId}")
                return
            if self._control.paused:
                self._set_note(state, "paused by the control file")
                return
            session = state.calendar.session_at(now)
            if session is None:
                self._set_note(state, f"market {state.calendar.describe(now)}")
                return
            minutes_left = (session.end - now).total_seconds() / 60.0
            cutoff = self._cfg.trading.entry_cutoff_min_before_close
            if abs(desired) > abs(position) and minutes_left < cutoff:
                self._set_note(state, f"no new entries in the last {cutoff:g} minutes of the session")
                return

            intent = OrderIntent(
                symbol=state.symbol,
                action="BUY" if delta > 0 else "SELL",
                quantity=int(abs(delta)),
                reference_price=state.last_price or 0.0,
                reason=f"target {state.target.value}, position {position:g}",
            )
            today = session.start.date()
            decision = check_order(intent, position, self._orders.orders_today(today), self._cfg.risk)
            if not decision.allowed:
                self._set_note(state, f"blocked by risk check: {decision.reason}")
                return
            self._set_note(state, "")
            await self._orders.submit(state.contract, intent, self._account, state.min_tick, today)
            if self._orders.dry_run:
                state.simulated_target = state.target
        finally:
            state.busy = False

    def _exchange_date(self, now: datetime) -> date:
        """Today's date in the exchange's time zone (the trading day the daily order limit counts)."""
        for state in self._symbols.values():
            if state.calendar is not None and state.calendar.sessions:
                return now.astimezone(state.calendar.sessions[0].start.tzinfo).date()
        return now.date()

    def _position(self, state: SymbolState) -> float:
        for position in self._ib.positions(self._account):
            if position.contract.conId == state.contract.conId:
                return position.position
        return 0.0

    # ------------------------------------------------------------------ housekeeping

    async def _housekeeping(self, stop: asyncio.Event) -> None:
        next_status = 0.0
        next_retry = time.monotonic() + RETRY_SYMBOL_SEC
        while not stop.is_set():
            try:
                if self._control.refresh() and not self._control.paused:
                    for state in self._symbols.values():
                        if state.armed:
                            self._schedule_reconcile(state)
                if self._ready:
                    self._orders.cancel_stale()
                    await self._refresh_calendars()
                    if time.monotonic() >= next_retry:
                        next_retry = time.monotonic() + RETRY_SYMBOL_SEC
                        await self._retry_unprepared()
                if time.monotonic() >= next_status:
                    next_status = time.monotonic() + self._cfg.files.status_interval_sec
                    self._write_status(running=True)
            except Exception:
                log.exception("Housekeeping step failed; continuing")
            try:
                await asyncio.wait_for(stop.wait(), HOUSEKEEPING_SEC)
            except asyncio.TimeoutError:
                pass

    async def _refresh_calendars(self) -> None:
        now = utc_now()
        for state in self._symbols.values():
            if state.calendar is not None and state.calendar.needs_refresh(now):
                details_list = await self._ib.reqContractDetailsAsync(state.contract)
                if len(details_list) == 1:
                    state.details = details_list[0]
                    state.calendar = MarketCalendar.from_details(details_list[0], now)
                    log.info("%s: trading sessions refreshed, market %s", state.symbol, state.calendar.describe(now))

    async def _retry_unprepared(self) -> None:
        for state in self._symbols.values():
            if state.bars is None:
                try:
                    await self._prepare_symbol(state)
                    self._evaluate(state)
                except RetryableError as exc:
                    self._set_note(state, f"not ready: {exc}; retrying every {RETRY_SYMBOL_SEC:.0f} s")

    # ------------------------------------------------------------------ reporting

    def _record(self, text: str) -> None:
        """Log an important event and keep it for the status file."""
        log.info(text)
        self._events.append({"time": iso(utc_now()), "text": text})

    def _set_note(self, state: SymbolState, note: str) -> None:
        if note != state.note:
            state.note = note
            if note:
                log.info("%s: %s", state.symbol, note)

    def _write_status(self, running: bool) -> None:
        try:
            write_json_atomic(self._status_path, self._status(running))
            self._status_warned = False
        except OSError as exc:
            if not self._status_warned:
                log.warning("Cannot write status file %s: %s", self._status_path, exc)
                self._status_warned = True

    def _status(self, running: bool) -> dict[str, Any]:
        now = utc_now()
        symbols = []
        for state in self._symbols.values():
            working = self._orders.working_trade(state.symbol)
            symbols.append({
                "symbol": state.symbol,
                "market": state.calendar.describe(now) if state.calendar else "unknown",
                "last_bar": iso(state.last_bar_time),
                "last_price": state.last_price,
                "values": state.view.values if state.view else {},
                "target": state.target.value if state.target else None,
                "armed": state.armed,
                "position": self._position(state) if self._account else None,
                "working_order": (f"{describe_order(state.symbol, working.order)} "
                                  f"({working.orderStatus.status})") if working else None,
                "note": state.note,
            })
        today = self._exchange_date(now)
        return {
            "schema": 1,
            "bot": APP_NAME,
            "version": __version__,
            "pid": os.getpid(),
            "running": running,
            "started_at": iso(self._started_at),
            "updated_at": iso(now),
            "connection": self._connection.state,
            "account": mask_account(self._account) if self._account else "",
            "paper": is_paper_account(self._account) if self._account else None,
            "dry_run": self._orders.dry_run,
            "paused": self._control.paused,
            "strategy": f"{self._strategy.describe()} on {self._cfg.strategy.bar_size} bars",
            "orders_today": self._orders.orders_today(today),
            "symbols": symbols,
            "events": list(self._events),
        }
