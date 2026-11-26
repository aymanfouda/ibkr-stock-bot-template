# Troubleshooting

Messages from TWS appear in the log as `ib_async.wrapper: Error <code>` or `Warning <code>`.
IBKR's full list: https://www.interactivebrokers.com/campus/ibkr-api-page/tws-api-error-codes/

## The bot cannot connect

| Log | Cause | Fix |
|---|---|---|
| `ConnectionRefusedError` ... `next try in 10 s` | TWS / IB Gateway not running, API not enabled, or wrong port | start TWS, tick "Enable ActiveX and Socket Clients", check `connection.port` |
| `TimeoutError` during connect | TWS shows an "Accept incoming connection?" dialog, or another app uses the same client id | accept once and add `127.0.0.1` to Trusted IPs; change `client_id` |
| `Client id 101 is already used by another API application` (code 326) | two applications with one client id | give every application its own `client_id` |
| `account DU****... is not part of this TWS login` | `connection.account` does not match the login | fix `account` or leave it empty |
| `this login has several accounts` | advisor or linked accounts | set `connection.account` |

The bot keeps retrying in all of these cases; fix the cause and it connects by itself.

## The bot connects but does not trade

| Log / status note | Meaning |
|---|---|
| `waiting for the next crossover before trading` | normal after start-up with `act_on_startup_signal = false` |
| `market closed, opens ...` | outside regular hours, or a holiday (IBKR's own calendar) |
| `no new entries in the last 15 minutes of the session` | `entry_cutoff_min_before_close` |
| `paused by the control file` | `state/control.json` has `"paused": true` |
| `waiting for working order 1234` | an order is still open; it is cancelled after `order_timeout_sec` |
| `blocked by risk check: ...` | one of the `[risk]` limits; the reason names it |
| `DRY RUN, not sent: ...` | `dry_run = true` or `--dry-run` |
| `N completed bars, M needed for a signal` | `history_duration` is too short for `slow_period` |

## Market data errors

| Code | Message (short) | Fix |
|---|---|---|
| 162 | Historical Market Data Service error | usually no data permission for the symbol, or a request outside IBKR's limits |
| 354 / 10167 | Requested market data is not subscribed | subscribe to the exchange's data in Client Portal. The bot asks for live data only and never falls back to delayed data |
| 200 | No security definition has been found | wrong symbol, or set `primary_exchange` |

When a symbol has no data, the bot logs `not ready: no historical bars ...`, keeps trading the
other symbols and retries that symbol every 60 s.

## Orders

| Message | Meaning |
|---|---|
| Warning 399 (order will not be placed until the market opens / price adjusted) | informational |
| Error 201 (order rejected) | the reason follows, for example insufficient buying power |
| a message about the API being in Read-Only mode | untick Read-Only API in TWS for the bot |
| Error 110 (price does not conform to the minimum variation) | should not happen: prices are rounded to the contract's tick; report it with the log |

## Harmless messages

`Warning 2104 / 2106 / 2158: ... data farm connection is OK` are status messages that TWS sends
on every connect.

## Getting help

Open an issue with the log lines around the problem. The bot masks account ids in its own
messages (`DU****422`); check the lines before posting anyway.
