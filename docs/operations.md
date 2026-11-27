# Running the bot unattended

## What the bot already handles

- **TWS not started yet / restarted / logged off at night**: the bot waits and reconnects
  (2 s, 5 s, 10 s, then every 10 s, forever), then requests its data again and picks up its
  working orders.
- **TWS frozen with the socket still open**: the heartbeat (`heartbeat_sec`) notices and forces a
  reconnect.
- **IBKR servers unreachable from TWS** (codes 1100 / 1101 / 1102): logged; after 1101
  ("data lost") all subscriptions are requested again.
- **Live bar feed dropped by the data farm** (code 10182, "Failed to request live updates"): TWS
  stays connected but sends no more bars; the bot requests all data again.
- **Holidays and half days**: taken from IBKR's trading sessions, refreshed every 6 hours.
- **Disk and memory**: logs rotate and are cleaned up; in-memory data is trimmed.

What it does not handle: logging in to TWS. TWS needs a person (or a tool such as IBC) to log
in after a full restart and for two-factor authentication. Use TWS's daily **auto restart**
(Global Configuration > Lock and Exit), which restarts without a new login for up to a week.

## Exit codes

| Code | Meaning | Restart automatically? |
|---|---|---|
| 0 | stopped on request (Ctrl+C, SIGTERM, Ctrl+Break) | no |
| 1 | stopped by a safety check (live account not allowed, account not found, ambiguous symbol) | **no**, fix the config first |
| 2 | config error | **no**, fix the config first |

## Linux (systemd)

`/etc/systemd/system/stockbot.service`:

```ini
[Unit]
Description=IBKR stock bot
After=network-online.target

[Service]
User=trader
WorkingDirectory=/opt/ibkr-stock-bot-template
ExecStart=/opt/ibkr-stock-bot-template/.venv/bin/python run_bot.py
Restart=on-failure
RestartSec=10
RestartPreventExitStatus=1 2
KillSignal=SIGTERM
TimeoutStopSec=30

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now stockbot
journalctl -u stockbot -f          # console output; the full log is in logs/
```

`RestartPreventExitStatus=1 2` keeps systemd from restarting the bot in a loop after a safety
stop or a config error. SIGTERM makes the bot disconnect cleanly and write its final status.

## Windows (Task Scheduler)

1. Task Scheduler > Create Task.
2. Triggers: "At log on" of the user who runs TWS.
3. Actions: Program `C:\path\to\ibkr-stock-bot-template\.venv\Scripts\python.exe`, arguments
   `run_bot.py`, "Start in" `C:\path\to\ibkr-stock-bot-template`.
4. Settings: untick "Stop the task if it runs longer than".

The bot can start before TWS: it simply waits for it.

## Monitoring

- `state/status.json` changes every few seconds. If `updated_at` is older than a minute, the bot
  is not running. The [dashboard](https://github.com/aymanfouda/ibkr-stock-dashboard) shows this
  as "No updates".
- Warnings and errors in the log: `grep -E "WARNING|ERROR|CRITICAL" logs/stockbot_*.log`.
- Orders, fills, cancels and signal changes are logged at INFO level and appear in the
  `events` list of the status file.

## Pausing

Write `{"paused": true}` to `state/control.json` (or press Pause in the dashboard). The bot reads
the file every second, logs `Trading PAUSED`, and sends no new orders. Working orders and
positions are left as they are; cancel or close them in TWS if needed. `{"paused": false}` or
deleting the file resumes.

## Several bots on one TWS

Give each one its own folder, its own `client_id` and its own symbols. Orders are recognised by
`orderRef = "stockbot:<SYMBOL>"`, and positions are read per symbol, so two bots must not trade
the same symbol in the same account.
