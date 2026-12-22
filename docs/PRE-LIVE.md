# Before any real money

> **Historical.** The project ended in December 2026 without going live. The
> checklist is kept as it stood; the server and demo bot it mentions are gone.

Everything that must be true before the bot trades a live account, and where
each item stands. Status as of 11 November 2026. `[x]` is done and checked,
`[ ]` is open.

**Today the answer is no.** The blockers are section 1 (no strategy has
passed) and section 2 (a small deposit does not fit the drawdown limit).
The software cannot trade live either, on purpose: see section 3.

Risk numbers in this file are the owner's. Where a number has to be chosen,
the checklist shows the arithmetic and leaves the choice open.

## 1. Evidence that a strategy works

- [ ] **A rule set passes all 8 research checks** (`bot/research/checklist.py`).
      17 candidates tested, none passed; see `research/log.csv`. Research
      was closed on 25 November 2026 (see `docs/RESEARCH.md`), so this item
      stays open and live trading stays blocked.
- [ ] **Spread and slippage are measured, not placeholders.** EURUSD spread
      measured from 13,519 quotes (11 to 25 November): 0.19 pips on average,
      over 4 pips in the hour after 5 pm New York. Rounded up to 0.2, it is
      used in the research since 25 November. Slippage is not measured yet:
      it needs about 30 of the bot's own fills, and there are 3. The other
      pairs are not measured.
- [ ] **The passing rule set is re-tested with the measured costs.**
- [ ] **Demo run of at least 6 weeks and 50 trades** with that rule set.
- [ ] **The demo run looks like the backtest.** Decide beforehand what counts
      as "too different" (win rate, average trade, worst losing run).
- [ ] **Demo fills are not flattering the result.** Demo spreads and fills can
      be better than live ones; compare the first live trades (section 6).

## 2. Money

- [ ] **The deposit fits inside the drawdown halt at the smallest trade size.**
      0.01 lot is the smallest order the broker accepts, and one pip on it is
      about 0.10 USD whatever the balance. The halt is at 10% below the
      equity peak (`config/risk.yaml`).

      | Account | 10% is | In pips at 0.01 lot |
      | --- | --- | --- |
      | 100 USD | 10 USD | 100 |
      | 200 USD (the demo) | 20 USD | 200 |
      | 500 USD | 50 USD | 500 |
      | 1,000 USD | 100 USD | 1,000 |

      The smallest worst-case drawdown among the 17 tested candidates was about
      60 USD, which needs roughly 600 USD to stay inside 10%. The ways out
      are a larger deposit, a different limit, or a strategy with a much
      smaller drawdown. That choice is the owner's.

      Decided 11 November 2026: the live deposit and limit stay undecided
      until a strategy exists. Research judges drawdown against a 200 USD
      reference account and reports the smallest account each result fits
      in. Over a few hundred trades a run of 7 to 10 losses is normal even
      for a working strategy, about 30 to 40 USD at a 40-pip stop, so this
      item cannot be ticked with a small deposit at a 10% limit.
- [ ] **The money is money that can be lost in full.**
- [ ] **Deposit and withdrawal costs are known** (currency conversion, the
      payment method's fees, the broker's minimum deposit).
- [ ] **`config/risk.yaml` has been re-read and re-decided for live**, not
      carried over from demo by default: lot size, position limits, daily
      losing trades, drawdown percentage.

## 3. Software

Live trading is blocked in four separate places. The first is the mode guard
and stays as it is. The other three are deliberate "not yet" switches that
have to be removed in code, reviewed and tested before live.

- [x] **Mode guard** (`bot/guard.py`): live needs `MODE=live`,
      `CONFIRM_LIVE=yes` and an account listed in `config/live.yaml` that the
      broker reports as live. Sandbox refuses a live account. Not to be
      weakened.
- [ ] **The cTrader adapter refuses to open orders on a live account**
      (`_refuse_live` in `bot/brokers/ctrader.py`).
- [ ] **The adapter also refuses to CLOSE positions on a live account.** Until
      that changes, the kill switch could not close a live position.
- [ ] **The strategy loop does not run in live mode** (`bot/main.py` logs
      "this version places no orders on live accounts").
- [ ] **The manual order tool is demo only** (`bot/tools/order.py`). Decide
      whether a live version is wanted for the first trade and for
      emergencies.
- [ ] **`config/live.yaml` names a strategy** and it is in the strategy
      registry (`bot/strategies/__init__.py`, `bot/config.py`). The research
      candidates are not in the registry.
- [ ] **All tests pass on the exact code that will run live**, and that code
      is merged to `main`.
- [x] Every order goes through the risk gate; the stop is held at the broker
      and confirmed after the fill, or the position is closed.
- [x] Restart with a position open reconciles correctly (checked on demo).
- [x] A network outage of a few minutes recovers by itself (checked on demo,
      11 November). A flaky, half-working connection is not tested.

## 4. Things only the owner does, by hand

- [ ] Set `MODE=live` and `CONFIRM_LIVE=yes` in `.env`.
- [ ] Add the live account ID to `allowed_account_ids` in `config/live.yaml`.
- [ ] Place or approve the first live trade.

One access token can cover both a demo and a live account. That is why the
checks in section 3 matter: the credentials alone do not keep the bot off a
live account.

## 5. Operations

- [x] **Phone alerts work with a real Telegram bot** (checked 11 November: test,
      start message and /status). Test: `python -m bot.tools.alert test`.
- [x] **A halt alert has been seen on the phone at least once** on demo, for
      example by turning the kill switch on with no position open. Seen 14
      November: the kill switch "on" and "off" alerts both arrived.
- [x] **Something outside the machine notices if the bot goes silent.**
      `WATCHDOG_URL` points at a healthchecks.io check (period 1 minute, grace
      10 minutes). Tested 11 November: the bot was stopped for 12 minutes, the
      "down" email arrived after about 11, and the "up" email after restart.
- [x] **The bot runs somewhere that stays on** (laptop on mains with sleep
      off, or the server in `deploy/LIGHTSAIL.md`), and only one copy runs.
- [x] **Token renewal has been done once for real** (`ctrader_auth refresh`)
      so the first renewal is not during a live trade. The reminder is built.
      Done by the owner on the server on 14 November; the bot reconnected and
      shows the next renewal as due by 14 December.
- [x] **The state file is backed up** (server snapshots, or a copy of
      `data/state.sqlite`). A checked copy was taken to the laptop on 14
      November (`data/backups/`). It is a one-off.
- [ ] **Automatic server snapshots are turned on** (Lightsail console >
      instance > Snapshots). The owner left them off on 14 November to be
      turned on at the switch to live. Take a fresh copy of the state file
      then as well.
- [x] **Kill switch drill:** the owner has turned it on and off personally
      and knows the command from memory or has it saved on the phone. Done 14
      November on the server: orders were blocked within a minute and allowed
      again after the file was removed.

## 6. The live account itself

Check on the live account, not the demo; they can differ.

- [ ] Account type, currency and leverage.
- [ ] Minimum order size and step (0.01 lot assumed).
- [ ] Commission and swap (`python -m bot.tools.costs` reads them from the
      broker; it has only been run on demo).
- [ ] Margin needed for one 0.01-lot position against the deposit.
- [ ] One manual round trip at minimum size, with the recorded result
      matching the balance change, before any strategy runs.

## 7. Rules for the first weeks, decided before the first trade

Write the numbers down first, so they are not chosen in the middle of a
losing run.

- [ ] Minimum size only, and for how long.
- [ ] What result or behaviour stops the experiment.
- [ ] What would justify changing size, and who decides (the owner).
- [ ] How often results are reviewed against the demo run and the backtest.

## 8. Outside the code

- [ ] The legal and tax position of leveraged forex trading where the owner
      lives has been checked. This project is not advice on either.
