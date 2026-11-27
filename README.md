# IBKR Stock Bot Template

A small, readable trading bot for **US stocks on Interactive Brokers**, written in Python with
[ib_async](https://github.com/ib-api-reloaded/ib_async). It is meant as a solid starting point:
the parts every bot needs (a connection that survives TWS restarts, exchange hours, order
tracking, pre-trade checks, logs) are done carefully, and the strategy is one small class you
replace with your own.

By [Ayman Fouda](https://aymanfouda.com).

![Bot log: start-up while TWS is unreachable, connection, loss and automatic reconnect](docs/screenshots/bot_reconnect_log.png)

*A real run against TWS paper through a local proxy on port 7600: the proxy is down at start-up,
comes up, is stopped (connection lost) and comes back. The bot waits 2, 5 and 10 s each time and
requests all data again after reconnecting.*

> **Disclaimer.** This project is for education. It is not financial advice and not a
> recommendation to buy or sell any security. Trading involves risk of loss. Run it on a
> **paper account** first and read the code before you trust it with money. There is no
> guarantee of any result, and you use it at your own risk. Full text: [DISCLAIMER.md](DISCLAIMER.md).

## What it does

- Connects to TWS or IB Gateway and **never gives up**: if TWS is closed, restarts or logs off at
  night, the bot waits 2 s, 5 s, 10 s and then every 10 s until it is back (also at start-up).
  A heartbeat catches a silent connection, and IBKR's "connectivity restored, data lost" message
  (code 1101) or a dropped live bar feed (code 10182) makes it request all data again.
- Reads **trading hours from IBKR** (contract details), including holidays and half days, so it
  needs no holiday calendar of its own. It only sends orders while the market is open and takes
  no new entries in the last minutes of the session.
- Streams bars with `keepUpToDate=True` and evaluates the strategy on **completed bars only**.
- Compares the strategy's target with the **real position at IBKR**, never with a local counter.
- Sends orders through **pre-trade checks**: one working order per symbol, maximum position,
  maximum order value, maximum orders per day, pause switch, paper account check.
- **Tracks every order**: status changes, fills and commissions are logged; unfilled orders are
  cancelled after a timeout; after a restart the bot finds its own working orders again by their
  order reference.
- **Dry-run mode** logs the orders it would send. IBKR can also check each one ("what-if"):
  margin impact and commission, without placing anything.
- **Refuses live accounts** unless you allow them in the config.
- Writes a small `status.json` and reads a `control.json` pause switch, so a dashboard can show
  the bot and pause it (see [ibkr-stock-dashboard](https://github.com/aymanfouda/ibkr-stock-dashboard)).
- Logs to the console and to a new timestamped file per run, with rotation and automatic
  clean-up of old logs. Memory use stays flat on long runs.

The included strategy is a simple moving average crossover. It is a demo of the interface, not a
strategy to trade.

## How it works

```mermaid
flowchart LR
    TWS[TWS / IB Gateway] -- bars, positions, order status --> Bot
    subgraph Bot[stockbot]
        C[ConnectionManager<br/>reconnect 2, 5, 10 s] --> D[Bars<br/>keepUpToDate]
        D --> S[Strategy<br/>LONG or FLAT]
        S --> R[Pre-trade checks<br/>hours, limits, pause]
        R --> O[OrderManager<br/>place, track, cancel]
    end
    O -- orders --> TWS
    Bot -- status.json --> Dash[Dashboard]
    Dash -- control.json pause --> Bot
```

For every symbol, after each (re)connect:

1. Contract details: conId, tick size and the trading sessions of the coming days.
2. Historical bars with `keepUpToDate=True`; IBKR then streams the bar being built.
3. When a new bar starts, the previous one is complete and the strategy sees its close.
4. If the target (LONG / FLAT) differs from the position at IBKR, one order goes through the checks.

Until the first crossover after start-up the bot only watches (unless `act_on_startup_signal`),
so starting it in the middle of a trend does not buy at a random point.

## Requirements

- Python 3.11 or newer
- An Interactive Brokers account (a free paper trading account is enough)
- TWS or IB Gateway running on the same computer
- Market data permissions for the symbols you trade. The bot asks for live data only
  (`reqMarketDataType(1)`) and never requests snapshots, so it adds no snapshot fees.

```bash
pip install -r requirements.txt
```

## TWS / IB Gateway setup (once)

1. In TWS: **File > Global Configuration > API > Settings** (IB Gateway: **Configure > Settings > API > Settings**).
2. Tick **Enable ActiveX and Socket Clients**.
3. Leave **Read-Only API** unticked for the bot (it places orders). Keep it ticked for read-only tools.
4. Note the **socket port**:

   | Application | Account | Port |
   |---|---|---|
   | TWS | Paper | 7497 |
   | TWS | Live | 7496 |
   | IB Gateway | Paper | 4002 |
   | IB Gateway | Live | 4001 |

5. Keep **Allow connections from localhost only** ticked, and optionally add `127.0.0.1` to
   **Trusted IPs** so TWS does not ask to accept every connection.

## Quick start

```bash
git clone https://github.com/aymanfouda/ibkr-stock-bot-template.git
cd ibkr-stock-bot-template
pip install -r requirements.txt
cp config.example.toml config.toml        # Windows: copy config.example.toml config.toml
```

Log in to TWS with your **paper** account, then:

```bash
python run_bot.py --dry-run      # watch the signals; nothing is sent
```

When the dry run looks right, set `dry_run = false` in `config.toml` to send paper orders.
Stop the bot with Ctrl+C; it disconnects cleanly and writes a final status file.

## Configuration

Everything lives in `config.toml` (see [config.example.toml](config.example.toml) for all keys
with comments). Unknown keys are rejected, so a typo cannot silently fall back to a default, and
every value is checked before the bot connects:

![A config with mistakes is refused with one clear line per problem](docs/screenshots/bot_config_check.png)

| Setting | Default | Meaning |
|---|---|---|
| `connection.port` | 7497 | TWS paper port |
| `connection.client_id` | 101 | unique per API application |
| `connection.reconnect_backoff_sec` | [2, 5, 10] | waits between attempts; the last one repeats forever |
| `trading.symbols` | ["AAPL", "MSFT"] | US stocks to trade |
| `trading.dry_run` | true | log orders instead of sending them |
| `trading.allow_live_account` | false | the bot stops if it sees a live account |
| `trading.order_type` | "LMT" | "LMT" (last price +/- `limit_offset_bps`; a negative offset waits passively) or "MKT" |
| `trading.order_timeout_sec` | 120 | cancel orders that are not filled by then |
| `trading.entry_cutoff_min_before_close` | 15 | no new entries this close to the bell |
| `risk.order_quantity` | 10 | shares held while the target is LONG |
| `risk.max_position_shares` | 100 | hard cap per symbol |
| `risk.max_order_value` | 5000 | hard cap per order |
| `risk.max_orders_per_day` | 20 | hard cap per trading day |
| `strategy.bar_size` | "5 mins" | bar size of the strategy |
| `logging.keep_days` / `max_total_mb` | 14 / 200 | clean-up of old log files at start-up |

## Write your own strategy

A strategy only answers "LONG or FLAT?" from the closes of completed bars. It never sees orders
or positions, so it stays easy to test and to replace:

```python
from typing import Sequence

from stockbot.strategy import Strategy, StrategyView, Target, sma


class PriceAboveAverage(Strategy):
    name = "price_above_sma"

    def __init__(self, period: int) -> None:
        self._period = period

    @property
    def min_bars(self) -> int:
        return self._period

    def evaluate(self, closes: Sequence[float]) -> StrategyView:
        if len(closes) < self._period:
            return StrategyView(target=None)
        average = sma(closes, self._period)
        target = Target.LONG if closes[-1] > average else Target.FLAT
        return StrategyView(target=target, values={"close": closes[-1], "sma": average})
```

Then create it in `run_bot.py` in place of `SmaCrossStrategy`. Everything else (connection,
hours, checks, orders, logs, status file) keeps working unchanged.

## Safety features

| Risk | What the bot does |
|---|---|
| Running on the wrong account | Stops if the account is live and `allow_live_account` is false |
| TWS closed, restarted or logged off | Waits and reconnects forever; working orders are picked up again |
| Duplicate orders | One working order per symbol; positions read from IBKR, not counted locally |
| Order never fills | Cancelled after `order_timeout_sec` |
| Runaway loop | `max_orders_per_day`, `max_position_shares`, `max_order_value` |
| Trading outside hours | Orders only inside IBKR's regular session for that day |
| Late entries | No new entries in the last `entry_cutoff_min_before_close` minutes |
| Need to stop quickly | `control.json` with `{"paused": true}` (or the dashboard's Pause button) |
| Bad config | Every value is type and range checked before the bot connects |

## Files and logs

```
logs/stockbot_20261126_193617.log   one file per run, rotated at max_file_mb, old files cleaned up
state/status.json                   written every few seconds: connection, positions, signals, events
state/control.json                  optional: {"paused": true} stops new orders
```

The status file shows the account masked (`DU****123`), never the full id.

## Project layout

```
run_bot.py              entry point and command line
stockbot/
  bot.py                the trading loop: bars -> strategy -> checks -> orders
  connection.py         connect, heartbeat, reconnect forever
  market_hours.py       trading sessions from IBKR contract details
  strategy.py           Strategy interface and the SMA crossover demo
  risk.py               pre-trade checks
  orders.py             order building, tracking, timeouts, what-if
  control.py            status.json / control.json, written atomically
  config.py             TOML loading and validation
  log_setup.py          timestamped, rotating log files with clean-up
  paths.py              one absolute base path for every file
```

## How it was tested

End to end against a TWS **paper** account (no mock broker):

- Start-up with TWS unreachable: retries after 2 s, 5 s, 10 s, then connects (screenshot above).
- Connection cut while running (through a local TCP proxy that was stopped and restarted): the
  bot logs the loss, retries 2 s, 5 s, 10 s, reconnects and requests all data again.
- A US market holiday: IBKR's sessions show the day as closed and the bot reports the next open.
- Pause and resume through `control.json`, from a file edit and from the dashboard button.
- Graceful stop (Ctrl+C and Ctrl+Break): clean disconnect and a final status file.
- Invalid configs: clear messages and exit code 2.
- Orders during US market hours (AAPL, 1 minute bars, passive limit 2% below the price): each order was
  placed, cancelled by the bot after 60 s with nothing filled, and a 4th signal on the same day was
  blocked by the daily order limit.
- A live bar feed dropped by IBKR's data farm (code 10182) during a long run: found in this test; the
  bot now requests its data again when it sees that code.

![Order test on a paper account: three passive limit orders, each cancelled after 60 s, then the daily limit](docs/screenshots/bot_order_lifecycle.png)

## Documentation

| Guide | Contents |
|---|---|
| [Setup](docs/setup.md) | IBKR account, TWS / IB Gateway API settings, install, first dry run, paper orders |
| [Configuration](docs/configuration.md) | every setting with type, default and meaning |
| [How it works](docs/architecture.md) | modules, connection lifecycle, decision rules, status and control files |
| [Running unattended](docs/operations.md) | systemd and Task Scheduler, exit codes, monitoring, pausing |
| [Troubleshooting](docs/troubleshooting.md) | connection problems, IBKR message codes, why the bot is not trading |
| [Disclaimer](DISCLAIMER.md) | full disclaimer |

## Related projects

- [ibkr-stock-dashboard](https://github.com/aymanfouda/ibkr-stock-dashboard): read-only web dashboard for the account and this bot
- [ibkr-trade-journal](https://github.com/aymanfouda/ibkr-trade-journal): executions into SQLite, round trips and an HTML performance report
- [ib-data-downloader](https://github.com/aymanfouda/ib-data-downloader): historical bars from IBKR into CSV
- [dukascopy-data-downloader](https://github.com/aymanfouda/dukascopy-data-downloader): free historical data without an account

## Disclaimer

This software is provided for educational purposes only. It is not investment, financial,
legal or tax advice, and nothing in it is a recommendation to buy or sell any security.
Trading stocks involves substantial risk of loss. Automated trading adds its own risks:
software bugs, connection problems, data errors and broker rejections. Always test on a paper
account first. Past or simulated results do not guarantee future results. The software is
provided "as is", without warranty of any kind, and the author accepts no liability for any
loss or damage arising from its use.

Interactive Brokers, IBKR, TWS and IB Gateway are trademarks of Interactive Brokers LLC. This
project is not affiliated with, endorsed by or sponsored by Interactive Brokers.

The full disclaimer is in [DISCLAIMER.md](DISCLAIMER.md).

## License

[MIT](LICENSE)

## About

Built by **Ayman Fouda**, trading automation developer: Python trading bots, dashboards and
backtests for Interactive Brokers and other brokers.

- Website: [aymanfouda.com](https://aymanfouda.com)
- Fiverr: [fiverr.com/ayman_fouda](https://www.fiverr.com/ayman_fouda)
