# How it works

## Modules

| Module | Responsibility |
|---|---|
| `run_bot.py` | command line, config loading, logging set-up, stop signals, exit codes |
| `stockbot/bot.py` | `TradingBot`: per-symbol state, bar handling, decisions, housekeeping, status file |
| `stockbot/connection.py` | `ConnectionManager`: connect, heartbeat, reconnect forever, error codes 326 / 1100 / 1101 / 1102 / 10182 |
| `stockbot/market_hours.py` | `MarketCalendar`: sessions from IBKR contract details, open / close / next open |
| `stockbot/strategy.py` | `Strategy` interface, `SmaCrossStrategy` demo |
| `stockbot/risk.py` | `check_order`: the pre-trade checks |
| `stockbot/orders.py` | `OrderManager`: order building, tracking, timeouts, what-if, adoption after reconnect |
| `stockbot/control.py` | atomic JSON writes, the pause switch |
| `stockbot/config.py` | TOML loading, type checks, validation |
| `stockbot/log_setup.py` | timestamped log file per run, rotation, clean-up |
| `stockbot/paths.py` | `BASE_PATH`: one absolute base for every file the bot touches |

Everything runs on one asyncio event loop (ib_async is asyncio based), so there are no threads
and no locks.

## Connection lifecycle

```mermaid
stateDiagram-v2
    [*] --> connecting
    connecting --> connected: connectAsync + on_ready (contracts, bars, orders)
    connecting --> waiting: refused / timeout
    waiting --> connecting: after 2 s, 5 s, 10 s, 10 s ...
    connected --> waiting: socket closed or heartbeat missed
    connected --> connected: code 1101 (data lost) or 10182 (live bars stopped) -> on_ready again
    connected --> [*]: Ctrl+C / SIGTERM
    connecting --> [*]: FatalError (live account, ambiguous symbol)
```

- **Transient** problems (refused connection, timeouts, TWS not answering, no contract details
  yet) are retried forever with the backoff schedule.
- **Fatal** problems are the ones a reconnect cannot fix: a live account while
  `allow_live_account = false`, an account that is not in the login, an ambiguous symbol. The bot
  stops with exit code 1 and a clear message.
- After every connect `on_ready` runs again: account check, `reqMarketDataType(1)` (live data
  only), contract details, bar subscriptions, adoption of working orders. ib_async creates new
  objects after a reconnect, so the bot never keeps stale ones.

## From bars to orders

```mermaid
sequenceDiagram
    participant TWS
    participant Bot as TradingBot
    participant S as Strategy
    participant R as Risk checks
    participant O as OrderManager
    TWS->>Bot: bar update (keepUpToDate)
    Note over Bot: new bar started = previous bar complete
    Bot->>S: closes of completed bars
    S-->>Bot: target LONG or FLAT
    Bot->>Bot: target vs position at IBKR
    Bot->>R: intent (side, quantity, reference price)
    R-->>Bot: allowed / blocked + reason
    Bot->>O: submit
    O->>TWS: placeOrder (orderRef stockbot:SYMBOL)
    TWS-->>O: status, fills, commissions
    O->>TWS: cancelOrder after order_timeout_sec
```

Decision rules:

1. The strategy only sees **completed** bars. The bar being built is excluded, so a signal
   cannot appear and disappear within the same bar.
2. The desired position is `order_quantity` for LONG and 0 for FLAT. The order is the difference
   to the **position reported by IBKR**; the bot keeps no position counter of its own.
3. Until the first change of target after start-up the bot only watches
   (`act_on_startup_signal = false`). After that it re-checks the position at every bar, so a
   blocked or cancelled order is retried and a manual change is corrected.
4. Checks, in order: connected, no working order for the symbol, not paused, market open, entry
   cutoff before the close, then `check_order` (position limit, order value, daily order count).
5. Every blocked decision is logged once with its reason (repeated identical reasons are not
   logged again) and shown in the status file.

## Order references and restarts

Every order carries `orderRef = "stockbot:<SYMBOL>"`. After a restart or a reconnect the bot
lists the open orders of its client id and tracks the ones with this prefix again, including
their timeout. An order that filled while the bot was away no longer appears; the refreshed
position shows the result.

## Status and control files

`state/status.json` (schema 1), rewritten every `status_interval_sec` and at shutdown:

```json
{
  "schema": 1, "bot": "stockbot", "version": "1.0.0", "pid": 12345, "running": true,
  "started_at": "2026-11-26T17:36:17+00:00", "updated_at": "2026-11-26T17:36:42+00:00",
  "connection": "connected", "account": "DU****123", "paper": true,
  "dry_run": true, "paused": false, "strategy": "sma_cross(10, 30) on 5 mins bars",
  "orders_today": 0,
  "symbols": [{"symbol": "AAPL", "market": "closed, opens Fri 27 Nov 09:30 (US/Eastern)",
               "last_bar": "2026-11-25T20:55:00+00:00", "last_price": 355.57,
               "values": {"sma_fast": 354.711, "sma_slow": 354.9553}, "target": "FLAT",
               "armed": false, "position": 0.0, "working_order": null, "note": ""}],
  "events": [{"time": "2026-11-26T17:36:20+00:00", "text": "Ready: account DU****123 (paper), 0 working order(s) of this bot found"}]
}
```

`state/control.json`, written by you or by the dashboard:

```json
{"paused": true}
```

Both are written through a temporary file and a rename, so a reader never sees half a file.

## Memory

A process that runs for weeks must not grow. The bot trims each bar list to
`max(500, 3 x min_bars)` bars, keeps the last 50 events, forgets finished orders, and buffers no
log records in memory.
