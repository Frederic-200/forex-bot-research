"""Mean-reversion candidates and the indicators they use."""

from datetime import datetime, timedelta, timezone

import pytest

from bot.brokers.base import Side
from bot.data.bars import Bar
from bot.strategies.base import Enter, Exit, OpenPosition
from bot.strategies.indicators import efficiency_ratio, rsi, zscore
from bot.strategies.regime_reversion import RegimeReversion
from bot.strategies.reversion import BandReversion, RsiReversion, TimedReversion

T0 = datetime(2026, 1, 5, tzinfo=timezone.utc)


def bars_from_closes(closes, spread=0.0005):
    bars, previous = [], closes[0]
    for i, close in enumerate(closes):
        high, low = max(previous, close) + spread, min(previous, close) - spread
        bars.append(Bar(T0 + timedelta(hours=i), previous, high, low, close))
        previous = close
    return bars


def held(side, bars_held=3):
    return OpenPosition(side, 1.1, 1.09, None, bars_held)


# A quiet market wobbling around 1.1000, then one sharp move.
QUIET = [1.1000 + 0.0002 * ((i % 4) - 1.5) for i in range(40)]
DROP = QUIET + [1.0950]
SPIKE = QUIET + [1.1050]


def test_zscore_by_hand():
    # Closes 1, 2, 3, 4, 5: mean 3, population deviation sqrt(2).
    bars = bars_from_closes([1.0, 2.0, 3.0, 4.0, 5.0])
    assert zscore(bars, 5) == pytest.approx(2 / 2**0.5)
    assert zscore(bars_from_closes([1.0] * 5), 5) == 0.0


def test_rsi_by_hand():
    # Moves: +1, +1, -1, +1. Rises 3, falls 1: 100 * 3 / 4.
    bars = bars_from_closes([10.0, 11.0, 12.0, 11.0, 12.0])
    assert rsi(bars, 4) == pytest.approx(75.0)
    assert rsi(bars_from_closes([1.0, 2.0, 3.0]), 2) == 100.0
    assert rsi(bars_from_closes([3.0, 2.0, 1.0]), 2) == 0.0
    assert rsi(bars_from_closes([1.0, 1.0, 1.0]), 2) == 50.0
    with pytest.raises(ValueError):
        rsi(bars, 5)


def test_band_reversion_trades_against_a_stretch_and_leaves_at_the_average():
    strategy = BandReversion(length=20, width=2.0, atr_mult=2.0)
    assert strategy.on_bar(bars_from_closes(QUIET), None) is None
    buy = strategy.on_bar(bars_from_closes(DROP), None)
    assert isinstance(buy, Enter) and buy.side is Side.BUY and buy.stop_pips > 0
    sell = strategy.on_bar(bars_from_closes(SPIKE), None)
    assert isinstance(sell, Enter) and sell.side is Side.SELL
    # Still stretched: hold. Back at or above the average: leave.
    assert strategy.on_bar(bars_from_closes(DROP), held(Side.BUY)) is None
    assert isinstance(strategy.on_bar(bars_from_closes(DROP + [1.1010]), held(Side.BUY)), Exit)
    assert isinstance(strategy.on_bar(bars_from_closes(SPIKE + [1.0990]), held(Side.SELL)), Exit)
    assert strategy.on_bar(bars_from_closes(QUIET[:10]), None) is None  # too few bars


def test_rsi_reversion_buys_oversold_and_exits_across_fifty():
    strategy = RsiReversion(length=7, threshold=30.0, atr_mult=2.0)
    falling = QUIET + [1.0990, 1.0980, 1.0970, 1.0960, 1.0950, 1.0940, 1.0930]
    buy = strategy.on_bar(bars_from_closes(falling), None)
    assert isinstance(buy, Enter) and buy.side is Side.BUY
    rising = QUIET + [1.1010, 1.1020, 1.1030, 1.1040, 1.1050, 1.1060, 1.1070]
    sell = strategy.on_bar(bars_from_closes(rising), None)
    assert isinstance(sell, Enter) and sell.side is Side.SELL
    assert strategy.on_bar(bars_from_closes(QUIET), None) is None
    assert strategy.on_bar(bars_from_closes(falling), held(Side.BUY)) is None
    assert isinstance(strategy.on_bar(bars_from_closes(rising), held(Side.BUY)), Exit)


def test_timed_reversion_gives_up_after_max_bars():
    strategy = TimedReversion(length=20, width=2.0, max_bars=12)
    buy = strategy.on_bar(bars_from_closes(DROP), None)
    assert isinstance(buy, Enter) and buy.side is Side.BUY
    assert strategy.on_bar(bars_from_closes(DROP), held(Side.BUY, bars_held=11)) is None
    assert isinstance(strategy.on_bar(bars_from_closes(DROP), held(Side.BUY, bars_held=12)), Exit)
    assert isinstance(strategy.on_bar(bars_from_closes(DROP + [1.1010]), held(Side.BUY, 1)), Exit)


def test_efficiency_ratio_by_hand():
    assert efficiency_ratio(bars_from_closes([1.0, 2.0, 3.0, 4.0, 5.0]), 4) == 1.0
    assert efficiency_ratio(bars_from_closes([5.0, 4.0, 3.0]), 2) == 1.0
    # Moves: +1, -1, +1, -1. Net 0 over a path of 4.
    assert efficiency_ratio(bars_from_closes([1.0, 2.0, 1.0, 2.0, 1.0]), 4) == 0.0
    # Moves: +2, -1, +2. Net 3 over a path of 5.
    assert efficiency_ratio(bars_from_closes([1.0, 3.0, 2.0, 4.0]), 3) == pytest.approx(0.6)
    assert efficiency_ratio(bars_from_closes([1.0] * 5), 4) == 0.0
    with pytest.raises(ValueError):
        efficiency_ratio(bars_from_closes([1.0, 2.0]), 2)


# A steady fall that ends in the same kind of sharp drop as DROP.
SLIDE = QUIET[:10] + [1.1000 - 0.0003 * i for i in range(1, 31)]
SLIDE_DROP = SLIDE + [SLIDE[-1] - 0.0060]


def test_regime_reversion_trades_a_stretch_in_a_range_but_not_in_a_trend():
    strategy = RegimeReversion(length=20, width=2.0, trend_len=30, max_er=0.5)
    buy = strategy.on_bar(bars_from_closes(DROP), None)
    assert isinstance(buy, Enter) and buy.side is Side.BUY and buy.stop_pips > 0
    sell = strategy.on_bar(bars_from_closes(SPIKE), None)
    assert isinstance(sell, Enter) and sell.side is Side.SELL
    assert strategy.on_bar(bars_from_closes(QUIET), None) is None
    # The plain band rule takes the stretch at the end of a slide; this one does not.
    assert isinstance(BandReversion(length=20, width=2.0).on_bar(bars_from_closes(SLIDE_DROP), None), Enter)
    assert strategy.on_bar(bars_from_closes(SLIDE_DROP), None) is None
    # The filter does not close a position: only the return to the average does.
    assert strategy.on_bar(bars_from_closes(SLIDE_DROP), held(Side.BUY)) is None
    assert isinstance(strategy.on_bar(bars_from_closes(DROP + [1.1010]), held(Side.BUY)), Exit)
    assert strategy.on_bar(bars_from_closes(DROP[-30:]), None) is None  # too few bars


@pytest.mark.parametrize(
    "build",
    [
        lambda: RegimeReversion(length=2),
        lambda: RegimeReversion(trend_len=1),
        lambda: RegimeReversion(max_er=0),
        lambda: RegimeReversion(max_er=1.5),
        lambda: RegimeReversion(width=0),
        lambda: BandReversion(length=2),
        lambda: BandReversion(width=0),
        lambda: RsiReversion(threshold=50),
        lambda: RsiReversion(length=1),
        lambda: TimedReversion(max_bars=0),
    ],
)
def test_bad_parameters_are_refused(build):
    with pytest.raises(ValueError):
        build()
