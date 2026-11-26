# Setup

This guide takes you from nothing to a bot running in dry-run mode on a paper account.
Read the [disclaimer](../DISCLAIMER.md) first.

## 1. Interactive Brokers account

- Any IBKR account works; a **paper trading account** is enough and is where you should start.
  In Client Portal: Settings > Paper Trading Account. Paper account ids start with `DU`.
- The paper account shares the market data subscriptions of your live account. For US stocks
  you need a US equity data subscription; without it IBKR refuses the bar request and the bot
  says so in the log (see [troubleshooting](troubleshooting.md)).

## 2. TWS or IB Gateway

Install [TWS](https://www.interactivebrokers.com/en/trading/tws.php) or
[IB Gateway](https://www.interactivebrokers.com/en/trading/ibgateway-stable.php) and log in with
the paper account. IB Gateway uses less memory and suits a server; TWS shows you the orders.

API settings (TWS: File > Global Configuration > API > Settings; IB Gateway: Configure >
Settings > API > Settings):

| Setting | Value |
|---|---|
| Enable ActiveX and Socket Clients | ticked |
| Read-Only API | **unticked** for the bot (it places orders) |
| Socket port | 7497 (TWS paper), 7496 (TWS live), 4002 (Gateway paper), 4001 (Gateway live) |
| Allow connections from localhost only | ticked |
| Trusted IPs | add `127.0.0.1` so TWS does not ask to accept each connection |

Optional but useful for unattended use: TWS > Global Configuration > Lock and Exit > set the
daily **auto restart** time, so TWS restarts itself instead of logging off. The bot reconnects
after the restart on its own.

## 3. Python

Python 3.11 or newer (the config uses the standard `tomllib` module).

```bash
git clone https://github.com/aymanfouda/ibkr-stock-bot-template.git
cd ibkr-stock-bot-template
python -m venv .venv
# Windows: .venv\Scripts\activate      macOS / Linux: source .venv/bin/activate
pip install -r requirements.txt
```

`requirements.txt` pins exact versions (ib_async 1.0.3 and its dependencies), so the bot runs
with the same libraries it was tested with.

## 4. Configuration

```bash
cp config.example.toml config.toml        # Windows: copy config.example.toml config.toml
```

Edit `config.toml`: at least `trading.symbols`. Leave `trading.dry_run = true` for now.
Every key is described in [configuration.md](configuration.md).

## 5. First run (dry run)

```bash
python run_bot.py --dry-run
```

A healthy start looks like this:

```
INFO  stockbot.bot: stockbot 1.0.0 | symbols AAPL, MSFT | sma_cross(10, 30) on 5 mins bars | DRY RUN (no orders are sent)
INFO  stockbot.connection: Connected to 127.0.0.1:7497 (client id 101), server version 178
INFO  stockbot.bot: AAPL: conId 265598, APPLE INC, min tick 0.01, market open until 16:00 (US/Eastern)
INFO  stockbot.bot: AAPL: 390 bars loaded, last 2026-11-25T20:55:00+00:00 close 355.57
INFO  stockbot.bot: Ready: account DU****123 (paper), 0 working order(s) of this bot found
INFO  stockbot.bot: AAPL: target FLAT at bar ... waiting for the next crossover before trading
```

In dry-run mode the bot logs `DRY RUN, not sent: BUY 10 AAPL LMT ...` when it would trade, and
(with `what_if_in_dry_run = true`) IBKR's estimate of the margin change and commission.

## 6. Paper orders

When the dry run behaves as you expect, set `trading.dry_run = false` and start the bot again
without `--dry-run`. Watch the orders in TWS. The bot only trades paper accounts unless you set
`trading.allow_live_account = true`.

## 7. Stop

Press Ctrl+C. The bot disconnects, writes a final `state/status.json` (`"running": false`) and
exits with code 0. Working orders stay at IBKR (DAY orders expire at the close); the next start
finds them again by their order reference.
