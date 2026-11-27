"""Keep one TWS / IB Gateway API session alive for as long as the process runs.

Reconnect policy (also at start-up, when TWS is not running yet): wait 2 s, then 5 s, then 10 s,
then 10 s before every further attempt, with no limit on the number of attempts. A trading process
should wait for the broker, not exit.

Three kinds of trouble are handled:

* the socket to TWS closes (TWS restart, nightly log-off, crash): reconnect with the schedule;
* the socket stays open but TWS stops answering: a heartbeat (``reqCurrentTime``) notices it and
  forces a reconnect;
* TWS loses its own link to IBKR and reports code 1101 when it is back ("data lost"): the
  ``on_ready`` callback runs again so every subscription is requested again;
* a live bar subscription is dropped by the historical data farm (code 10182, "Failed to request
  live updates"): TWS stays connected but sends no more bars, so ``on_ready`` runs again as well.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Awaitable, Callable, Optional, Sequence

from ib_async import IB, Contract

log = logging.getLogger(__name__)

# TWS / IB Gateway message codes, see
# https://www.interactivebrokers.com/campus/ibkr-api-page/tws-api-error-codes/
CODE_CLIENT_ID_IN_USE = 326
CODE_CONNECTIVITY_LOST = 1100
CODE_RESTORED_DATA_LOST = 1101
CODE_RESTORED_DATA_KEPT = 1102
CODE_LIVE_UPDATES_FAILED = 10182

HEARTBEAT_TIMEOUT_SEC = 10.0


class FatalError(Exception):
    """A problem that reconnecting cannot fix, for example a live account when only paper is allowed."""


class RetryableError(Exception):
    """A set-up step failed in a way that a later attempt may fix (for example no answer yet)."""


TRANSIENT_ERRORS = (OSError, ConnectionError, asyncio.TimeoutError, TimeoutError, RetryableError)


@dataclass(frozen=True)
class ConnectionSettings:
    host: str = "127.0.0.1"
    port: int = 7497
    client_id: int = 101
    account: str = ""
    readonly: bool = False
    connect_timeout_sec: float = 10.0
    reconnect_backoff_sec: tuple[float, ...] = (2.0, 5.0, 10.0)
    heartbeat_sec: float = 30.0


def backoff_delay(schedule: Sequence[float], attempt: int) -> float:
    """Seconds to wait before retry number ``attempt`` (0-based); the last value repeats forever."""
    return float(schedule[min(attempt, len(schedule) - 1)])


def is_paper_account(account: str) -> bool:
    """IBKR paper trading accounts start with "D" (DU... for individual paper accounts)."""
    return account.upper().startswith("D")


def mask_account(account: str) -> str:
    """Show only enough of an account id to recognise it: DU1234567 -> DU****567."""
    if len(account) <= 5:
        return "*" * len(account)
    return account[:2] + "*" * (len(account) - 5) + account[-3:]


OnReady = Callable[[], Awaitable[None]]


class ConnectionManager:
    """Connects, supervises and reconnects an ``IB`` instance; ``on_ready`` runs after each connect."""

    def __init__(self, ib: IB, settings: ConnectionSettings, on_ready: OnReady) -> None:
        self._ib = ib
        self._settings = settings
        self._on_ready = on_ready
        self._resubscribe = asyncio.Event()
        self._resubscribe_reason = ""
        self.state = "starting"
        self.connected_since: Optional[float] = None
        self.last_error = ""
        ib.errorEvent += self._on_error

    @property
    def endpoint(self) -> str:
        s = self._settings
        return f"{s.host}:{s.port} (client id {s.client_id})"

    async def run(self, stop: asyncio.Event) -> None:
        """Run until ``stop`` is set. Only ``FatalError`` (and cancellation) ends it early."""
        step = 0  # position in the backoff schedule
        failures = 0  # failed attempts since the last good connection
        try:
            while not stop.is_set():
                self.state = "connecting"
                try:
                    await self._connect()
                    await self._on_ready()
                    step = failures = 0
                    await self._supervise(stop)
                except FatalError:
                    raise
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # anything else is retried; a trading process must not exit
                    self._ib.disconnect()
                    self.state = "waiting"
                    self.last_error = _describe(exc)
                    failures += 1
                    delay = backoff_delay(self._settings.reconnect_backoff_sec, step)
                    step += 1
                    if isinstance(exc, TRANSIENT_ERRORS):
                        log.warning("Cannot connect to %s: %s (%d failed in a row); next try in %.0f s",
                                    self.endpoint, self.last_error, failures, delay)
                    else:
                        log.exception("Unexpected error during connect or set-up; next try in %.0f s", delay)
                    await _sleep_unless_stopped(stop, delay)
                    continue

                if not stop.is_set():
                    delay = backoff_delay(self._settings.reconnect_backoff_sec, 0)
                    step = 1
                    self.state = "waiting"
                    log.warning("Connection to %s lost; reconnecting in %.0f s", self.endpoint, delay)
                    await _sleep_unless_stopped(stop, delay)
        finally:
            self.state = "stopped"
            self.connected_since = None
            self._ib.disconnect()

    async def _connect(self) -> None:
        s = self._settings
        log.info("Connecting to %s%s", self.endpoint, " read-only" if s.readonly else "")
        await self._ib.connectAsync(
            s.host,
            s.port,
            clientId=s.client_id,
            timeout=s.connect_timeout_sec,
            readonly=s.readonly,
            account=s.account,
        )
        self._resubscribe.clear()
        log.info("Connected to %s, server version %d", self.endpoint, self._ib.client.serverVersion())

    async def _supervise(self, stop: asyncio.Event) -> None:
        """Return when the connection is gone (or ``stop`` is set)."""
        lost = asyncio.Event()

        def on_disconnected() -> None:
            lost.set()

        self._ib.disconnectedEvent += on_disconnected
        self.state = "connected"
        self.connected_since = time.time()
        self.last_error = ""
        try:
            while not stop.is_set() and not lost.is_set() and self._ib.isConnected():
                await _wait_any((stop, lost, self._resubscribe), self._settings.heartbeat_sec)
                if stop.is_set() or lost.is_set():
                    break
                if self._resubscribe.is_set():
                    self._resubscribe.clear()
                    log.warning("%s; requesting all data again", self._resubscribe_reason)
                    await self._on_ready()
                    continue
                if not await self._heartbeat_ok():
                    log.warning("TWS did not answer the heartbeat within %.0f s; reconnecting",
                                HEARTBEAT_TIMEOUT_SEC)
                    break
        finally:
            self._ib.disconnectedEvent -= on_disconnected
            self.connected_since = None
            self._ib.disconnect()

    async def _heartbeat_ok(self) -> bool:
        try:
            await asyncio.wait_for(self._ib.reqCurrentTimeAsync(), HEARTBEAT_TIMEOUT_SEC)
            return True
        except asyncio.TimeoutError:
            return False

    def _on_error(self, req_id: int, code: int, message: str, contract: Optional[Contract]) -> None:
        if code == CODE_CLIENT_ID_IN_USE:
            log.error("Client id %d is already used by another API application. Choose another "
                      "client_id in the config.", self._settings.client_id)
        elif code == CODE_CONNECTIVITY_LOST:
            log.warning("TWS lost its connection to IBKR servers (code %d); waiting for it to recover", code)
        elif code == CODE_RESTORED_DATA_LOST:
            self._resubscribe_reason = "TWS reconnected to IBKR with data loss (code %d)" % code
            self._resubscribe.set()
        elif code == CODE_LIVE_UPDATES_FAILED:
            self._resubscribe_reason = "Live bar updates stopped (code %d, request %d)" % (code, req_id)
            self._resubscribe.set()
        elif code == CODE_RESTORED_DATA_KEPT:
            log.info("TWS connection to IBKR restored, data kept (code %d)", code)


async def _sleep_unless_stopped(stop: asyncio.Event, seconds: float) -> None:
    try:
        await asyncio.wait_for(stop.wait(), seconds)
    except asyncio.TimeoutError:
        pass


async def _wait_any(events: Sequence[asyncio.Event], timeout: float) -> None:
    """Wait until one of ``events`` is set or ``timeout`` seconds have passed."""
    waiters = [asyncio.ensure_future(event.wait()) for event in events]
    try:
        await asyncio.wait(waiters, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for waiter in waiters:
            waiter.cancel()


def _describe(exc: BaseException) -> str:
    text = str(exc).strip()
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__
