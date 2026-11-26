# Configuration reference

The bot reads one TOML file, `config.toml` by default (`--config` picks another). Relative paths
in the file start at the project folder, not at the current directory.

The file is checked before the bot connects:

- an unknown section or key is an error (a typo never falls back to a default silently);
- every value must have the right type (`port = "7497"` is refused, `port = 7497` is fine);
- ranges and relations are checked (for example `fast_period < slow_period`).

All problems are listed at once and the bot exits with code 2. Keys you leave out use the
defaults below.

## [connection]

| Key | Type | Default | Meaning |
|---|---|---|---|
| `host` | string | `"127.0.0.1"` | computer running TWS / IB Gateway |
| `port` | integer | `7497` | API port: 7497 TWS paper, 7496 TWS live, 4002 Gateway paper, 4001 Gateway live |
| `client_id` | integer | `101` | unique among the API applications connected to the same TWS |
| `account` | string | `""` | account to trade; empty uses the only account of the login (required when the login has several) |
| `readonly` | bool | `false` | connect read-only; only allowed together with `trading.dry_run = true` |
| `connect_timeout_sec` | number | `10` | how long one connection attempt may take |
| `reconnect_backoff_sec` | list of numbers | `[2, 5, 10]` | waits between attempts; the last value repeats forever, there is no attempt limit |
| `heartbeat_sec` | number | `30` | TWS must answer a time request this often, otherwise the bot reconnects (minimum 5) |

## [trading]

| Key | Type | Default | Meaning |
|---|---|---|---|
| `symbols` | list of strings | `["AAPL"]` | US stock symbols, upper case, no duplicates |
| `exchange` | string | `"SMART"` | routing; SMART lets IBKR pick the venue |
| `primary_exchange` | string | `""` | set it (for example `"NASDAQ"`) when a symbol is ambiguous |
| `currency` | string | `"USD"` | contract currency |
| `allow_live_account` | bool | `false` | while false the bot stops if the account is not a paper account (`D...`) |
| `dry_run` | bool | `true` | log orders instead of sending them (`--dry-run` forces it on) |
| `what_if_in_dry_run` | bool | `true` | in dry run, ask IBKR for each order's margin impact and commission |
| `order_type` | string | `"LMT"` | `"LMT"` or `"MKT"` |
| `limit_offset_bps` | number | `5` | LMT price = last price +/- this many basis points (buys up, sells down). Negative values place passive orders that wait below (buys) or above (sells) the market. Range -500 to 500 |
| `order_timeout_sec` | number | `120` | cancel an order that is still working after this many seconds (minimum 5) |
| `act_on_startup_signal` | bool | `false` | false: wait for the first crossover after start-up; true: align the position with the current target at once |
| `entry_cutoff_min_before_close` | number | `15` | no orders that increase a position in the last N minutes of the session; exits stay allowed |

## [risk]

Every order must pass all of these checks. A blocked order is logged with the reason and the
check runs again at the next bar.

| Key | Type | Default | Meaning |
|---|---|---|---|
| `order_quantity` | integer | `10` | shares held while the target is LONG |
| `max_position_shares` | integer | `100` | the position after the order may not exceed this (must be >= `order_quantity`) |
| `max_order_value` | number | `5000` | quantity x reference price, in the stock's currency |
| `max_orders_per_day` | integer | `20` | per trading day in the exchange's time zone; resets on restart |

## [strategy]

Settings of the included SMA crossover demo.

| Key | Type | Default | Meaning |
|---|---|---|---|
| `bar_size` | string | `"5 mins"` | one of `1 min`, `2 mins`, `3 mins`, `5 mins`, `10 mins`, `15 mins`, `20 mins`, `30 mins`, `1 hour` |
| `history_duration` | string | `"5 D"` | bars loaded at start-up, IBKR format `<number> <S, D, W, M or Y>`; must cover `slow_period` bars |
| `fast_period` | integer | `10` | bars in the fast average |
| `slow_period` | integer | `30` | bars in the slow average (greater than `fast_period`) |

Only regular trading hours bars are used (`useRTH=True`).

## [files]

| Key | Type | Default | Meaning |
|---|---|---|---|
| `control_file` | string | `"state/control.json"` | `{"paused": true}` stops new orders; delete the file or set false to resume |
| `status_file` | string | `"state/status.json"` | written by the bot for dashboards and monitoring |
| `status_interval_sec` | number | `5` | how often the status file is rewritten (minimum 1) |

## [logging]

| Key | Type | Default | Meaning |
|---|---|---|---|
| `level` | string | `"INFO"` | `DEBUG`, `INFO`, `WARNING` or `ERROR` |
| `folder` | string | `"logs"` | where log files go |
| `max_file_mb` | number | `10` | a run's log file is rotated at this size |
| `backup_count` | integer | `5` | rotated files kept per run |
| `keep_days` | integer | `14` | at start-up, delete log files older than this |
| `max_total_mb` | number | `200` | then delete the oldest files until the folder is below this size |

Disk use is bounded in two ways. Within one run, a log never takes more than
`max_file_mb x (backup_count + 1)` (60 MB with the defaults), however long the bot runs. Across
runs, the clean-up at start-up removes old files by age and by total size. The defaults suit both
a desktop and a server; on a small server lower `max_total_mb`. Nothing is buffered in memory, so
logging does not grow the bot's RAM use. See [operations.md](operations.md).
