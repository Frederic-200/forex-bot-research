"""Indicators over closed bars. Each one reads only the bars it is given.

`offset` counts bars back from the newest: 0 ends at the bar that just
closed, 1 ends one bar earlier.
"""

from __future__ import annotations

from typing import Sequence

from bot.data.bars import Bar

# A stop closer than this is not sent; very quiet markets get this distance.
MIN_STOP_PIPS = 5.0


def _window(history: Sequence[Bar], length: int, offset: int) -> Sequence[Bar]:
    end = len(history) - offset
    if length < 1 or end - length < 0:
        raise ValueError("not enough bars for this indicator")
    return history[end - length : end]


def sma(history: Sequence[Bar], length: int, offset: int = 0) -> float:
    """Simple moving average of closes."""
    return sum(bar.close for bar in _window(history, length, offset)) / length


def highest_high(history: Sequence[Bar], length: int, offset: int = 0) -> float:
    return max(bar.high for bar in _window(history, length, offset))


def lowest_low(history: Sequence[Bar], length: int, offset: int = 0) -> float:
    return min(bar.low for bar in _window(history, length, offset))


def atr(history: Sequence[Bar], length: int = 14) -> float:
    """Average true range: the mean bar range, counting gaps from the prior close.

    Needs length + 1 bars.
    """
    bars = _window(history, length + 1, 0)
    total = 0.0
    for previous, bar in zip(bars, bars[1:]):
        total += max(
            bar.high - bar.low, abs(bar.high - previous.close), abs(bar.low - previous.close)
        )
    return total / length


def zscore(history: Sequence[Bar], length: int) -> float:
    """How many standard deviations the last close is from its average.

    0.0 when the closes in the window do not vary.
    """
    closes = [bar.close for bar in _window(history, length, 0)]
    mean = sum(closes) / length
    deviation = (sum((c - mean) ** 2 for c in closes) / length) ** 0.5
    return (closes[-1] - mean) / deviation if deviation > 0 else 0.0


def rsi(history: Sequence[Bar], length: int = 14) -> float:
    """Relative strength index, 0 to 100, from the last `length` close-to-close moves.

    Simple averages of the rises and falls (no smoothing carried from earlier
    bars), so the value depends only on the bars in the window. 50.0 when
    there was no movement. Needs length + 1 bars.
    """
    bars = _window(history, length + 1, 0)
    gains = losses = 0.0
    for previous, bar in zip(bars, bars[1:]):
        change = bar.close - previous.close
        if change > 0:
            gains += change
        else:
            losses -= change
    if gains + losses == 0:
        return 50.0
    return 100.0 * gains / (gains + losses)


def efficiency_ratio(history: Sequence[Bar], length: int) -> float:
    """How straight the last `length` close-to-close moves were, 0 to 1.

    The net move divided by the sum of the single moves: 1.0 is a straight
    line, near 0 is back-and-forth. 0.0 when there was no movement. Needs
    length + 1 bars.
    """
    bars = _window(history, length + 1, 0)
    path = sum(abs(bar.close - previous.close) for previous, bar in zip(bars, bars[1:]))
    return abs(bars[-1].close - bars[0].close) / path if path > 0 else 0.0


def atr_stop_pips(history: Sequence[Bar], multiple: float, pip_size: float, length: int = 14) -> float:
    """Stop distance in pips: `multiple` average true ranges, never below the minimum."""
    return max(atr(history, length) * multiple / pip_size, MIN_STOP_PIPS)
