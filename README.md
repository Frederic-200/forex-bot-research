# p-forex

Personal forex automation bot with two modes: **sandbox** (default) and **live**.
It runs locally in Docker.

> Trading forex with leverage can lose all the money deposited. This project is
> a personal tool, not financial advice. Check the legal position where you
> live before trading live.

## Status

**The project has ended, and reviews are welcome.** 17 trading rules were
tested and none passed the checklist, so the research closed on 25 November
2026. The bot ran on a demo account only, on a small server that was shut down
in December 2026. It has never traded real money.

### Feedback wanted

- **Research method:** are the walk-forward setup and the eight checks sound?
  Is anything too strict, too loose, or leaking future data?
- **Cost model:** are spread, slippage, commission and swap charged
  realistically (`bot/backtest/costs.py`, `bot/research/candidates.py`)?
- **Risk gate:** is there a way for an order to get past the limits, or for
  the journal and the broker to disagree (`bot/risk/`, `bot/execution.py`)?
- **Code structure:** what would you simplify?

Please open an issue. Start with [docs/RESEARCH.md](docs/RESEARCH.md) for what
was tried and why it failed.

The tests need no account and no price data. Price data is not included, so
running the research again needs your own cTrader demo account to download it
(see "Connecting to cTrader" and "Strategy research" below).

### What is built

The bot connects to a broker, backtests strategies on
historical bars, and can place orders on a **demo account only**, every one of
them through the risk gate. Orders on a live account are refused in code.

The cTrader adapter has been run against a real IC Markets demo account:
login, account details, quotes, history download, position listing, a
15-minute heartbeat run, and two 0.01-lot round trips (open with a
broker-held stop, close, and a close forced by the kill switch). The strategy
loop has placed an order by itself on the demo account and picked the position
up again after a restart.

| Piece | State |
| --- | --- |
| Config loader, sandbox/live switch | Done |
| Mode guard (blocks accidental live trading) | Done |
| Broker interface and paper simulator | Done |
| cTrader adapter: account, quotes, history, positions | Done, checked on a real demo account |
| cTrader login tool and history download | Done, checked on a real demo account |
| Bar data (CSV), backtester with costs, walk-forward | Done |
| Risk gate, halts, kill switch, order journal and reconciliation | Done |
| cTrader order placement (demo only) | Done, checked on a real demo account |
| Strategy loop on closed bars | Done, runs the `sma_cross` example in sandbox |
| Strategy research harness and pass checklist | Done |
| Strategies | 17 candidates tested, none passed the checklist; research closed 25 November 2026 (docs/RESEARCH.md) |
| Phone alerts (Telegram) and read-only status page | Done, checked with a real Telegram bot (test, start message, /status) |
| Sandbox run of 6+ weeks | Not started; it needed a strategy that passes research |

What must be true before any real money is traded, and where each item
stands: [docs/PRE-LIVE.md](docs/PRE-LIVE.md).
What the strategy research has found so far, in plain language:
[docs/RESEARCH.md](docs/RESEARCH.md).

## Run it

With Docker:

```bash
docker compose up --build        # runs in sandbox, Ctrl+C to stop
docker compose run --rm bot pytest
```

Without Docker (Python 3.12 or newer):

```bash
pip install -e ".[dev]"
pytest
python -m bot.main --once
```

## Connecting to cTrader (demo)

One-time setup, after your Open API app is approved at openapi.ctrader.com:

1. On the app's page, add this redirect URL: `http://localhost:8765/callback`
2. Copy `.env.example` to `.env` and fill in `CTRADER_CLIENT_ID` and
   `CTRADER_CLIENT_SECRET`.
3. Log in and get tokens (open the printed link in a browser on this machine):

   ```bash
   docker compose run --rm -p 8765:8765 bot python -m bot.tools.ctrader_auth login
   ```

4. Paste the two printed token lines into `.env`.
5. If you have more than one demo account, list them and set `CTRADER_ACCOUNT_ID`:

   ```bash
   docker compose run --rm bot python -m bot.tools.ctrader_auth accounts
   ```

6. Check that `config/sandbox.yaml` says `broker: ctrader` (the default), then:

   ```bash
   docker compose run --rm bot python -m bot.main --once
   ```

   It should print your demo account and balance with `live=False`.

Download history for backtesting (saved under `data/`):

```bash
docker compose run --rm bot python -m bot.tools.download --symbol EURUSD --timeframe H1 --days 730
```

The access token lasts about 30 days. Renew it with
`python -m bot.tools.ctrader_auth refresh` and update `.env`.

## Backtesting

```bash
# Plumbing check on synthetic data (a random walk, not market data)
python -m bot.backtest.run --synthetic --walk-forward

# Real history from a CSV: time,open,high,low,close,volume (UTC, mid prices)
python -m bot.backtest.run --csv data/EURUSD_H1.csv --walk-forward
python -m bot.backtest.run --csv data/EURUSD_H1.csv --resample-hours 4
```

How the engine keeps results honest:

- Decisions made at a bar's close execute at the next bar's open.
- Spread, slippage, commission and overnight swap are charged on every trade.
- A gap through the stop fills at the worse price.
- If one bar touches both stop and target, the stop is assumed hit first.
- In walk-forward runs only the test column counts as evidence.

- Swap is charged at each weekday 5 pm New York rollover, three nights on
  Wednesday.

Commission and swap in `bot/backtest/costs.py` are the broker's stated values
for the demo account. Its default spread (1.0 pip) and slippage (0.2 pip) are
placeholders. The research uses a measured EURUSD spread of 0.2 pip instead
(`SYMBOL_COSTS` in `bot/research/candidates.py`); slippage and the spreads of
the other pairs were never measured (see "Measuring real costs"). `sma_cross` is an example for
exercising the framework, not a recommended strategy.

Downloaded bars are bid prices; the research harness treats them as such
(`--bid-bars` for `bot.backtest.run`). Research drawdown counts how far a
trade was under water while open, not only where it closed.

Known approximations: one fixed spread is used at every hour, and today's
commission and swap rates are applied to the whole history.

## Strategy research

```bash
docker compose run --rm bot python -m bot.tools.download --symbol EURUSD --timeframe H1 --days 2200
docker compose run --rm bot python -m bot.research.run
```

`bot.research.run` tests each candidate rule set in `bot/research/candidates.py`
by rolling walk-forward (two years of training, then six months of testing,
repeated) on EURUSD at H1 and H4, and scores the test periods against a
checklist fixed in advance (`bot/research/checklist.py`):

1. At least 100 out-of-sample trades; fewer is inconclusive.
2. Gross wins at least 1.2 times gross losses after costs.
3. Still profitable with spread and slippage doubled.
4. Profitable in at least 60% of the test windows.
5. Neighbouring parameter values are profitable too.
6. At least break-even with the best 5% of trades removed.
7. Not a clear loser with the same rules on GBPUSD, AUDUSD and USDJPY.
8. Worst drawdown within 10% of a reference account (200 USD, the demo
   balance; `--reference-account`). The live deposit is undecided, so
   each report also states the smallest account the result would fit in.
   `--live-account` adds a second check against a chosen deposit.

`python -m bot.research.sensitivity` reruns the candidates at a ladder of
spread and slippage levels, to show whether cheaper costs could change a
verdict. It is not a way to choose a cost level.

Every variant tried is appended to `research/log.csv`, including the ones
that fail. A pass is a reason to run a candidate on the demo account, not
proof that it works. The candidates are not in the trading loop's strategy
registry; adding one is a separate, deliberate step.

## Measuring real costs

While the bot runs against cTrader it saves the bid and ask of each symbol
once per heartbeat to `data/spread_SYMBOL.csv`, and it records the quoted
price of every order it sends. This read-only report puts the measurements
next to the backtester's current numbers:

```bash
docker compose run --rm bot python -m bot.tools.costs
docker compose run --rm bot python -m bot.tools.costs --offline   # no broker needed
```

It shows the spread overall and by hour of day, the commission and overnight
swap the broker states (checked against what real fills were charged), and
slippage. It flags results that rest on too few samples. It never edits
`bot/backtest/costs.py`; change that by hand once about a week of samples
covers every session. Demo spreads and fills can be better than live ones.

## Sandbox and live

Sandbox is the default. It uses the cTrader demo account, so it needs the
credentials from "Connecting to cTrader (demo)" in `.env`. To run with no
account at all, set `broker: paper` in `config/sandbox.yaml`. Live trading only
starts when all three of these agree:

1. `MODE=live`
2. `CONFIRM_LIVE=yes`
3. The broker reports a live account whose ID is listed under
   `allowed_account_ids` in `config/live.yaml`

In sandbox, the bot refuses to run if the broker reports a live account.

## Secrets

- Copy `.env.example` to `.env` and fill it in. `.env` is ignored by git.
- Never commit credentials, account numbers or tokens, in any file.
- Keep demo and live credentials separate.

## Layout

```
config/        sandbox.yaml, live.yaml, risk.yaml (no secrets)
bot/
  config.py    settings from env vars and config/
  guard.py     sandbox/live mode guard
  main.py      entry point and heartbeat loop
  state.py     order journal, closed trades and halts (SQLite)
  execution.py the only path to the broker's order methods; reconciliation
  runner.py    feeds closed bars to a strategy
  alerts.py    Telegram messages; off unless configured
  watchdog.py  tells an outside service the bot is alive
  monitor.py   decides what is worth a message; daily summary; /status
  dashboard.py read-only status page (its own container)
  risk/        gate.py (the limits), calendar.py (trading day)
  brokers/     base.py (interface), paper.py, ctrader.py, ctrader_transport.py
  tools/       ctrader_auth.py (login), download.py (history),
               order.py (manual demo orders), risk.py (halts), costs.py (report),
               alert.py (set up and test phone alerts)
  data/        bars.py (CSV, resampling), synthetic.py, spreads.py (recorded quotes)
  strategies/  base.py (interface), sma_cross.py (example), indicators.py,
               ma_trend.py, donchian.py, pullback.py (research candidates)
  backtest/    engine.py, costs.py, metrics.py, walkforward.py, run.py
  research/    candidates.py (rule sets, grids, pair costs), walk.py
               (rolling walk-forward), checklist.py, run.py
research/      log.csv: every variant tried
tests/
```

## Alerts and status page

Phone alerts go through a Telegram bot and are off until both values are in
`.env`:

1. In Telegram, talk to @BotFather, send `/newbot`, and put the token it
   gives you in `.env` as `TELEGRAM_BOT_TOKEN`. The token is a secret.
2. Open your new bot's chat and send it any message.
3. `docker compose run --rm bot python -m bot.tools.alert chat-id` prints the
   line to put in `.env` as `TELEGRAM_CHAT_ID`.
4. `docker compose run --rm bot python -m bot.tools.alert test` sends a test
   message. Restart the bot to turn alerts on.

What is sent: a halt switching on (daily or drawdown), the kill switch going
on or off, an order the broker refused or whose outcome is unknown, a
position the bot did not open, the bot starting, the bot stopping on an
error, the bot being stopped on request (`docker compose stop`, a server
reboot), and a daily reminder in the last 7 days before the broker access
token expires (estimated as 30 days after the bot first saw the token, or
set `CTRADER_TOKEN_EXPIRES` in `.env`). One summary is sent at the end of each trading day (5pm New York),
which also shows the bot is alive. Individual trades are not sent. Sending
`/status` to the bot returns the current status within one heartbeat; it
answers only the configured chat and cannot change anything.

The same message is not repeated within 30 minutes. Account and position
numbers are removed from messages. If Telegram cannot be reached, the
failure is logged and trading carries on.

A machine that is switched off cannot send anything. For that there is an
outside watchdog: set `WATCHDOG_URL` in `.env` to a ping URL from a service
such as healthchecks.io (period 1 minute, grace 10 minutes). The bot fetches
it after every heartbeat in which the broker answered, and the service
alerts you when the fetches stop. Without it, silence past the daily
summary means go and look.

The status page runs as its own container and is reachable only from the
machine itself, at <http://localhost:8080>:

```bash
docker compose up -d dashboard
```

It shows the last heartbeat, open positions, halts, recent trades and
orders, and the recorded spread. It gets the data folder read-only and no
credentials, so it cannot trade.

## Running on a server

To move the bot off the laptop onto a small always-on machine, follow
[deploy/LIGHTSAIL.md](deploy/LIGHTSAIL.md) (AWS Lightsail, Ubuntu 24.04). Only one bot may run
on an account at a time. The demo bot ran there from 11 November to 22 December
2026; that server no longer exists.

## Risk gate, halts and kill switch

`config/risk.yaml` holds the limits. They are the owner's starting defaults,
not advice. Every order, from the strategy loop or typed by hand, must pass
the gate before it can reach the broker:

- Lot size is exactly `fixed_lot` (0.01).
- At most 2 open positions, and 1 per symbol. Positions opened by hand in
  cTrader count too.
- A stop-loss is required and is held at the broker.
- **Daily halt:** after 3 losing trades (net of commission and swap) in a
  trading day, no new orders until the next 5pm New York rollover.
- **Drawdown halt:** when equity falls 10% below its recorded peak, no new
  orders until you clear it by hand. It survives restarts.
- **Kill switch:** create a file named `KILL` in `data/`. While it exists the
  bot opens nothing and closes every open position on the account, including
  ones it did not open. Delete the file to resume.

The two halts block new orders only; open positions stay, protected by their
stops. Closing a position is always allowed.

```bash
# What the bot thinks is going on (needs no broker connection)
docker compose run --rm bot python -m bot.tools.risk status

# Clear a drawdown halt; the equity peak restarts from the current equity
docker compose run --rm bot python -m bot.tools.risk resume
```

State (order journal, closed trades, equity peak, halts) is kept in
`data/state.sqlite`, which is git-ignored. Deleting it forgets a drawdown halt.

## Orders on the demo account

```bash
docker compose run --rm bot python -m bot.tools.order status
docker compose run --rm bot python -m bot.tools.order open --side buy --stop-pips 20
docker compose run --rm bot python -m bot.tools.order close --position-id 12345
docker compose run --rm bot python -m bot.tools.order close --all
```

`docker compose up` also runs the strategy named in `config/sandbox.yaml`
(`strategy: sma_cross`) on each closed H1 bar. Remove that line to stop the bot
trading by itself. Each order gets an ID made from the strategy, symbol and
bar time, so a retry or a restart cannot open the same trade twice. A bar that
closed while the bot was off is skipped, not traded late.

If the connection to cTrader drops, the bot exits and Docker restarts it; on
start it reconciles its journal with what the broker reports.

When it is asked to stop, the bot stops at once if it is waiting between
heartbeats. In the middle of a heartbeat or an order it finishes that step
first; Docker allows it 30 seconds. Open positions stay, with their stops at
the broker.

## License

MIT, see [LICENSE](LICENSE).
