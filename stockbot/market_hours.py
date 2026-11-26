"""Trading sessions taken from IBKR contract details.

IBKR publishes the coming sessions of every contract in ``ContractDetails.liquidHours`` (regular
hours) and ``tradingHours`` (including extended hours), in the exchange's own time zone, with
holidays and half days already applied, for example::

    20261126:CLOSED;20261127:0930-20261127:1300;20261130:0930-20261130:1600

So the bot needs no holiday calendar of its own: it asks IBKR, and refreshes the answer regularly.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from ib_async import ContractDetails
from ib_async.contract import TradingSession

REFRESH_AFTER = timedelta(hours=6)


@dataclass(frozen=True)
class MarketCalendar:
    time_zone: str
    sessions: tuple[TradingSession, ...]
    fetched_at: datetime

    @classmethod
    def from_details(cls, details: ContractDetails, fetched_at: datetime) -> "MarketCalendar":
        """Build the calendar of regular (liquid) hours from contract details."""
        sessions = tuple(sorted(details.liquidSessions(), key=lambda session: session.start))
        return cls(time_zone=details.timeZoneId, sessions=sessions, fetched_at=fetched_at)

    def session_at(self, now: datetime) -> Optional[TradingSession]:
        for session in self.sessions:
            if session.start <= now < session.end:
                return session
        return None

    def is_open(self, now: datetime) -> bool:
        return self.session_at(now) is not None

    def next_open(self, now: datetime) -> Optional[datetime]:
        for session in self.sessions:
            if session.start > now:
                return session.start
        return None

    def minutes_to_close(self, now: datetime) -> Optional[float]:
        session = self.session_at(now)
        if session is None:
            return None
        return (session.end - now).total_seconds() / 60.0

    def needs_refresh(self, now: datetime) -> bool:
        return now - self.fetched_at >= REFRESH_AFTER

    def describe(self, now: datetime) -> str:
        """Short human description, in exchange time: "open until 16:00" or "closed, opens Fri 09:30"."""
        session = self.session_at(now)
        if session is not None:
            return f"open until {session.end:%H:%M} ({self.time_zone})"
        upcoming = self.next_open(now)
        if upcoming is None:
            return "closed, next session unknown"
        return f"closed, opens {upcoming:%a %d %b %H:%M} ({self.time_zone})"
