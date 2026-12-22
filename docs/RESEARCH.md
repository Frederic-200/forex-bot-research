# Strategy research so far, in plain language

Status as of 25 November 2026.

**Short version: seventeen trading rules were tested and none is good enough to
trade. Nothing was lost finding that out. The research is closed; see
[Research closed](#research-closed-25-november-2026).**

The first twelve are described below. The next two, a combined rule, are
under [Third round](#third-round-a-combined-rule-14-november-2026). The
fifteenth, a rule taken from published research, is under
[Fourth round](#fourth-round-a-rule-from-published-research-14-november-2026).
The sixteenth, on daily bars, is under
[Fifth round](#fifth-round-daily-bars-14-november-2026). All sixteen were
run again with the measured spread on 25 November; see
[Measured spread](#measured-spread-25-november-2026).

It was agreed on 14 November that at most one more rule would be tested
after the sixteenth, and that if it failed too, the research would stop
without loosening the checks. The seventeenth, a daily breakout on four
pairs, is under
[Sixth round](#sixth-round-daily-breakout-on-four-pairs-25-november-2026).
It failed.

## What was tested

Two families of simple, textbook rules, three rules each, on two bar sizes
(1-hour and 4-hour), which makes twelve candidates.

**Trend following** bets that a move which has started will continue.

- **Moving-average crossover:** buy when the recent average price rises above
  the longer-term average; sell on the opposite.
- **Breakout:** buy when price closes above its highest level of recent bars;
  sell below its lowest.
- **Trend plus pullback:** trade only with the long-term direction, entering
  after a small dip against it.

**Mean reversion** bets the opposite: that a price which has stretched
unusually far will come back.

- **Band reversion:** buy when price is unusually far below its recent
  average, sell when unusually far above, leave at the average.
- **RSI reversion:** the same idea using a standard "overbought or oversold"
  gauge.
- **Timed reversion:** band reversion that gives up after a set number of
  bars.

Every rule places a stop-loss sized to how much the market has been moving.

## How they were tested

- **On real history:** six years of EURUSD prices from the broker, with three
  other pairs (GBPUSD, AUDUSD, USDJPY) as a cross-check.
- **With costs:** commission and overnight fees as the broker charges them,
  and a deliberately pessimistic spread until the real one is measured.
- **Without hindsight:** each rule's settings were chosen on two years of
  data and then judged only on the following six months, which the rule had
  never seen. This was repeated eight times, covering November 2022 to
  October 2026. Only those unseen periods count.
- **At the smallest trade size:** 0.01 lot, where one pip is about 0.10 USD.

## What "good enough" means

A rule must pass all eight checks, which were fixed before any result was
seen:

1. Enough trades to judge: at least 100.
2. Wins at least 1.2 times losses, after costs.
3. Still in profit if spread and slippage are doubled.
4. In profit in at least 60% of the six-month periods.
5. Nearby settings also work, so it is not one lucky setting.
6. Still at break-even without its best 5% of trades, so it does not depend
   on a few lucky ones.
7. Not a clear loser on the other three pairs with the same rules.
8. Worst losing run within 10% of a 200 USD reference account.

## Results

Result and worst losing run are in USD at 0.01 lot over the four tested
years.

| Rule | Bars | Trades | Result | Worst losing run | Periods in profit |
| --- | --- | --- | --- | --- | --- |
| Moving-average crossover | 1-hour | 167 | -42.50 | 93 | 5 of 8 |
| Breakout | 1-hour | 510 | -470.64 | 478 | 0 of 8 |
| Trend plus pullback | 1-hour | 706 | -248.26 | 274 | 2 of 8 |
| Band reversion | 1-hour | 834 | -231.79 | 281 | 1 of 8 |
| RSI reversion | 1-hour | 580 | -83.87 | 102 | 2 of 8 |
| Timed reversion | 1-hour | 537 | -105.68 | 206 | 3 of 8 |
| Moving-average crossover | 4-hour | 40 | -36.00 | 73 | 3 of 8 |
| Breakout | 4-hour | 106 | -112.57 | 147 | 3 of 8 |
| Trend plus pullback | 4-hour | 154 | +96.37 | 60 | 4 of 8 |
| Band reversion | 4-hour | 227 | -48.72 | 126 | 3 of 8 |
| RSI reversion | 4-hour | 393 | -56.11 | 96 | 2 of 8 |
| Timed reversion | 4-hour | 220 | +28.21 | 96 | 3 of 8 |

**All twelve fail.** Ten lost money outright. The two in profit fail too:

- **Trend plus pullback, 4-hour (+96.37):** the closest miss. Its profit
  depends on a few big winners (without its best 8 trades it is about 115
  USD down), it was in profit in only half the periods, and the same rules
  lost on GBPUSD and AUDUSD.
- **Timed reversion, 4-hour (+28.21):** a tiny profit over four years that
  turns into a loss when costs are doubled.

## Would cheaper costs change it?

No. The twelve were rerun at five cost levels, down to a best case of a
0.1-pip spread and no slippage. At every level, every candidate still fails
checks 2, 6 and 8. The best wins-to-losses ratio anywhere was 1.19, against
the 1.2 required. On 25 November the measured EURUSD spread (0.2 pips) was
put in place of the guess, and the answer is still no.

Cheaper costs sometimes made a result worse, because they change which
settings look best in training. Results that jump around under small changes
are a sign of noise, not of a real edge.

## Third round: a combined rule (14 November 2026)

The first twelve each used one idea. This round combined two: **band
reversion that only trades in a range.** Entry and exit are the band
reversion rule's. The addition is a filter that blocks a new trade while
the recent bars have moved in a fairly straight line, because a stretched
price in a trend tends to keep stretching. "Straight" is measured by the
efficiency ratio: the net move over the last 50 or 100 bars divided by the
sum of the single moves, allowed up to 0.2 or 0.3. The stop is three average
true ranges. The 16 settings were fixed before any result was seen, and the
test was the same as before.

| Rule | Bars | Trades | Result | Worst losing run | Periods in profit |
| --- | --- | --- | --- | --- | --- |
| Range-only band reversion | 1-hour | 627 | -146.33 | 177 | 1 of 8 |
| Range-only band reversion | 4-hour | 179 | -40.89 | 121 | 3 of 8 |

**Both fail**, on the same six checks: 2, 3, 4, 5, 6 and 8. They pass only
the trade count and the other-pairs check.

- **The filter helped a little, not enough.** Against plain band reversion,
  the 1-hour loss shrank from 231.79 to 146.33 and the worst losing run from
  281 to 177. The 4-hour version barely changed (-48.72 to -40.89). Wins
  were 0.85 and 0.93 times losses, against the 1.2 required.
- **Cheaper costs do not rescue it.** At all five cost levels both still fail
  the same six checks. The best case (0.1-pip spread, no slippage) brings the
  4-hour version to about break-even (-2.92), which is not a pass.
- **The 4-hour version made money on the other three pairs** (GBPUSD +250.86,
  AUDUSD +123.67, USDJPY +37.85). As said below for the earlier rounds, this
  is not a lead: choosing the traded pair after seeing which one looked good
  is how lucky results get mistaken for real ones. Testing another pair as
  the main market would be a new experiment with its own rules fixed first.

## Fourth round: a rule from published research (14 November 2026)

To widen the pool of ideas, this round took its rule from two academic
papers instead of from textbook indicators. Both describe the same daily
pattern in the euro against the dollar:

- Breedon and Ranaldo, "Intraday Patterns in FX Returns and Order Flow"
  (Journal of Money, Credit and Banking, 2013; data 1997 to 2007):
  currencies tend to fall during their own trading hours. The euro fell
  from the European open to the US open and rose through the US session.
- Krohn, Mueller and Whelan, "Foreign Exchange Fixings and Returns Around
  the Clock" (Journal of Finance, 2024; data 1999 to 2019): the dollar rises
  before the main daily fixings and falls after them. The euro fell before
  the ECB fixing and rose after the London 4 pm fixing.

Both papers warn that trading costs take most of the profit. The second says
the returns are negative at full quoted spreads.

**The rule: trade by the clock.** Every weekday, in New York time: sell at
02:00 or 03:00 and close at 08:00; buy at 09:00 or 11:00 and close at 16:00.
The stop is two or three average true ranges. The 8 settings were fixed
before any result was seen. Two details differ from the papers because of
how the bot works: the long leg starts at 09:00 at the earliest, since only
one position is held at a time, and it ends at 16:00, an hour before the
daily rollover. It runs on 1-hour bars only.

| Rule | Bars | Trades | Result | Worst losing run | Periods in profit |
| --- | --- | --- | --- | --- | --- |
| Session rule | 1-hour | 2,066 | -418.19 | 440 | 0 of 8 |

**It fails seven of the eight checks**, every one except the trade count.

- **There was no pattern left to trade.** The 2,066 trades cost about 430 USD
  in spread, slippage and commission at the placeholder levels, close to the
  whole loss. So before costs the rule made roughly nothing over four years.
  In the papers' older data the same pattern was worth several percent a
  year before costs.
- **Cheaper costs do not rescue it.** At the best case tested (0.1-pip
  spread, no slippage) it still loses 168.70 and fails the same checks.
- **It lost on all three other pairs** (GBPUSD -311.74, AUDUSD -287.50,
  USDJPY -123.43), so it fails check 7.
- **Trading often makes costs the whole story.** About 500 trades a year is
  far more than any earlier candidate. A rule that trades this often needs
  an edge well above 2 pips a trade, which neither paper claims.

What this does and does not show: it shows that this simple hourly version
of the pattern did not pay on our data from late 2022 to late 2026. It does
not test the papers' exact windows, which use 5-minute data around the
fixing times.

## Fifth round: daily bars (14 November 2026)

Every earlier rule traded on 1-hour or 4-hour bars, and trading costs ate
most of the result. This round moved to daily bars, where a rule trades far
less often and each trade is larger compared with its cost. A "day" here is
the forex trading day, which ends at 5 pm New York.

**The rule: bet against a sharp move of a few days.** If the price has
fallen by more than 1.5 or 2 average daily ranges over the last 3 or 5 days,
buy; if it has risen by that much, sell. Leave after 3 or 5 days, or at a
stop two average daily ranges away. The 8 settings were fixed before any
result was seen.

| Rule | Bars | Trades | Result | Worst losing run | Periods in profit |
| --- | --- | --- | --- | --- | --- |
| Daily reversion | daily | 102 | +23.58 | 60 | 5 of 8 |

**It fails four of the eight checks (2, 5, 6 and 8), so it is not good
enough to trade.** It did pass the other four: enough trades, still in
profit with costs doubled (+10.86), in profit in most periods, and
acceptable on the other pairs (GBPUSD -25.38, AUDUSD +82.95, USDJPY
+120.30). That is better than most earlier candidates, and still a fail.

- **The profit is too thin (check 2).** Wins were 1.07 times losses; the
  bar is 1.2. That is about 0.23 USD a trade, against single losses of up
  to 19 USD.
- **It leans on a few big winners (check 6).** Without its best 6 trades
  the result is -108.47.
- **Nearby settings disagree (check 5).** The setting chosen most often has
  one neighbour that loses 41.60. Across all 8 settings, 4 made money and 4
  lost it, from -123.83 to +170.21. A real pattern should not depend this
  much on the exact numbers.
- **The best setting is two good half-years.** The +170.21 setting made
  about 210 in two of the eight periods and lost about 40 in the other six
  together.
- **The losing run does not fit a small account (check 8).** The worst run
  was 59.68 USD, which needs an account of about 600 USD to stay inside 10%.
- **Costs are not the problem this time.** At the cheapest costs tested the
  result is +54.37 and the same four checks fail.

Two cautions about the test itself. Daily bars give only about 100 trades in
four years, so every figure here is less certain than on hourly bars. And a
daily rule trades at 5 pm New York, the hour when real spreads are widest;
the test uses one fixed spread, so real costs would be higher than shown.

## Measured spread (25 November 2026)

Until now every result used a guessed EURUSD spread of 1.0 pip. The demo
bot recorded the real bid and ask once a minute from 11 to 25 November:
13,519 quotes covering every hour. The average spread was 0.19 pips. The
rule, fixed before the data was read, was to take the average and round it
up to 0.1 pip, so the research now uses **0.2 pips** for EURUSD.

Two things stay guessed. Slippage stays at 0.2 pips, because measuring it
needs about 30 of the bot's own fills and there are 3. The other three pairs
keep the 1.0-pip guess, because only EURUSD was recorded.

All sixteen candidates were run again with the measured spread:

| Rule | Bars | Trades | Result at 1.0 pip | Result at 0.2 pip | Checks failed |
| --- | --- | --- | --- | --- | --- |
| Moving-average crossover | 1-hour | 156 | -42.50 | +17.95 | 2, 6, 8 |
| Breakout | 1-hour | 507 | -470.64 | -437.11 | 2, 3, 4, 5, 6, 7, 8 |
| Trend plus pullback | 1-hour | 700 | -248.26 | -210.47 | 2, 3, 4, 5, 6, 7, 8 |
| Band reversion | 1-hour | 987 | -231.79 | -183.76 | 2, 3, 4, 5, 6, 7, 8 |
| RSI reversion | 1-hour | 1015 | -83.87 | -65.51 | 2, 3, 4, 5, 6, 7, 8 |
| Timed reversion | 1-hour | 922 | -105.68 | -186.85 | 2, 3, 4, 5, 6, 8 |
| Regime reversion | 1-hour | 677 | -146.33 | -131.10 | 2, 3, 4, 5, 6, 8 |
| Session rule | 1-hour | 2066 | -418.19 | -274.49 | 2, 3, 4, 5, 6, 7, 8 |
| Moving-average crossover | 4-hour | 40 | -36.00 | -42.61 | 2, 3, 4, 5, 6, 8 |
| Breakout | 4-hour | 108 | -112.57 | -144.18 | 2, 3, 4, 5, 6, 7, 8 |
| Trend plus pullback | 4-hour | 155 | +96.37 | +62.35 | 2, 5, 6, 7, 8 |
| Band reversion | 4-hour | 227 | -48.72 | -35.60 | 2, 3, 4, 5, 6, 8 |
| RSI reversion | 4-hour | 393 | -56.11 | -32.86 | 2, 3, 4, 5, 6, 8 |
| Timed reversion | 4-hour | 220 | +28.21 | +41.65 | 2, 5, 6, 8 |
| Regime reversion | 4-hour | 179 | -40.89 | -31.45 | 2, 3, 4, 5, 6, 8 |
| Daily reversion | daily | 101 | +23.58 | +49.65 | 2, 5, 6, 8 |

**Every candidate still fails.** All sixteen fail checks 2, 6 and 8:
wins are never 1.2 times losses (the best is 1.15), the result leans on a
few big trades, and the worst losing run does not fit a 200 USD account.
Fifteen also fail check 5 (nearby settings disagree). The cheaper spread
improved most results, but not enough to change any verdict.

### The daily rule at the 5 pm New York spread

The spread is not the same all day. In most hours it averaged 0.05 to 0.12
pips, but in the hour after 5 pm New York, when the trading day rolls over,
it averaged 4.37 pips (361 quotes). The daily rule opens and closes all of
its trades at exactly that time, so a single 0.2-pip figure flatters it.

Run again with 4.4 pips (4.37 rounded up) and everything else unchanged,
the daily rule loses 10.70 USD over 102 trades and fails six checks (2, 3,
4, 5, 6 and 8) instead of four. Its earlier profit came from assuming a
cheap spread at the most expensive hour. The other pairs kept the 1.0-pip
guess in this check, so check 7 was not made stricter.

## Sixth round: daily breakout on four pairs (25 November 2026)

The last round allowed under the limit agreed on 14 November. It used the
idea with the strongest published support: trend following on daily bars,
across several markets at once.

**The rule: follow a breakout.** Buy when the day's close is above the
highest close of the last 20 or 55 days; sell when it is below the lowest.
Leave when the price breaks the other way over a quarter or half of that
period, or at a stop two or three average daily ranges away. It traded
EURUSD, GBPUSD, AUDUSD and USDJPY at the same time, 0.01 lot each. In each
period one setting was chosen for all four pairs, on their combined
training result, so no pair could get its own lucky setting. The 8 settings
were fixed before any result was seen.

Because all four pairs were traded, check 7 was applied to them: at most
one of the four may have wins below 0.9 times its losses. Every other check
was judged on the pooled trades, unchanged.

| Pair | Trades | Result | Wins against losses |
| --- | --- | --- | --- |
| EURUSD | 36 | -10.00 | 0.95 |
| GBPUSD | 47 | -252.13 | 0.38 |
| AUDUSD | 47 | -211.84 | 0.36 |
| USDJPY | 38 | -19.65 | 0.93 |
| **All four** | **168** | **-493.62** | **0.60** |

**It fails seven of the eight checks**, every one except the trade count.
It was in profit in 1 of 8 periods, lost 508.86 with costs doubled, and its
worst losing run was 608.37 USD, which would need an account of about
6,000 USD. It lost more than any single-pair candidate, though it also
traded four pairs at once.

- **The trends did not last.** In 2022 to 2026 these pairs reversed more
  often than they ran, which is the condition in which breakout rules lose:
  each false start costs a stop or an early exit.
- **It was not one unlucky setting.** From November 2022 on, GBPUSD and
  AUDUSD lost money under every one of the 8 settings. USDJPY made money
  under every setting before November 2022, during its long rise, but not
  reliably after it.
- **Costs were not the main cause.** A spot check of one setting over the
  whole history, with all costs set to zero, still lost money on GBPUSD and
  AUDUSD.
- **Holding for days adds overnight fees.** Daily trend trades pay swap
  every night, which made the losing pairs worse.

Note on the drawdown: it is measured on the pooled trades in closing order.
When two pairs lost at the same time, their open losses were not added
together, so the real worst run could be larger still.

## What this means

- **These simple rules have no real edge on EURUSD** on 1-hour or 4-hour
  bars. Betting on continuation loses and betting on reversal loses, which is
  what a market with no easy pattern looks like once costs are paid. The
  daily-bar rule came closer but shows no reliable edge either, and the
  daily trend rule on four pairs lost on all four.
- **The checklist did its job.** A bare backtest of the pullback rule would
  have shown a profit. The checks showed it was luck concentrated in a few
  trades.
- **Account size is a separate problem.** Even a rule that works will have
  losing runs. Over a few hundred trades, 7 to 10 losses in a row is normal,
  which is about 30 to 40 USD at this trade size. That does not fit inside
  10% of a 200 USD account, and is far from fitting a smaller
  deposit. The live deposit and limit are left undecided until a strategy
  exists; see [PRE-LIVE.md](PRE-LIVE.md).

## What these results can and cannot say

- **Seventeen attempts raise the odds of a fluke.** The more rules are tried,
  the likelier one passes by chance. A future pass is a reason to run it on
  the demo account, not proof.
- **Today's fees were applied to all six years.** Overnight fees in
  particular were different in earlier years.
- **One fixed spread is used at every hour.** Real spreads widen at quiet
  hours and around news. The measured EURUSD spread is about 0.05 pips in
  most hours and over 4 pips in the hour after 5 pm New York, so a rule that
  trades at that hour looks better than it would be.
- **The H4 results that were in profit on GBPUSD and AUDUSD are not leads.**
  Switching the traded pair because it looked good afterwards is how lucky
  results get mistaken for real ones.
- **Not tested:** other pairs as the main market,
  news, finer time-of-day windows than hourly bars allow, or other ways of combining signals (one combination was
  tried; see the third round).

## Research closed (25 November 2026)

Seventeen rules were tested between 11 and 25 November 2026, on 1-hour,
4-hour and daily bars, on EURUSD alone and on four pairs together, with
trend following, mean reversion, a clock-based rule from published research
and a combined rule. The same eight checks were used throughout and never
loosened. None passed, also after the guessed EURUSD spread was replaced
with the measured one.

As agreed on 14 November, the research stops here. The demo bot keeps
running its plumbing example on the demo account, and live trading stays
blocked (see [PRE-LIVE.md](PRE-LIVE.md)). Every rule and result stays in the
repository so it can be re-run.

Reopening it would need something different, not another variation of the
same rules:

- a different kind of idea, from a source other than price patterns alone;
- an account large enough for the losing runs measured here (several
  hundred USD for the best single-pair rules, thousands for four pairs at
  once), or a broker that allows smaller trades;
- measured slippage and measured spreads for the other pairs.

## What would change the picture

- A different kind of idea that passes all eight checks and then holds up
  for six weeks and 50 trades on the demo account.
- A broker account type with smaller minimum trades, which would change the
  account-size arithmetic. Not checked.

## Where the evidence is

- `research/log.csv`: every run, including every failure and every cost
  level, over 1,000 rows.
- `bot/research/checklist.py`: the eight checks and their thresholds.
- `bot/research/candidates.py`: the rules and the settings tried.
- `bot/strategies/regime_reversion.py`: the third-round rule.
- `bot/strategies/session.py`: the fourth-round rule.
- `bot/strategies/daily_reversion.py`: the fifth-round rule.
- `bot/strategies/daily_breakout.py` and `bot/research/basket.py`: the
  sixth-round rule and the four-pair research command
  (`python -m bot.research.basket`).
- To repeat it: `python -m bot.research.run` and
  `python -m bot.research.sensitivity`.
