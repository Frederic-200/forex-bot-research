"""Summary statistics for a backtest result."""

from __future__ import annotations

from dataclasses import dataclass

from bot.backtest.engine import BacktestResult


@dataclass(frozen=True)
class Summary:
    trades: int
    wins: int
    losses: int
    win_rate: float  # 0.0 to 1.0
    net_profit: float
    gross_profit: float
    gross_loss: float  # negative or zero
    profit_factor: float | None  # None when there are no losing trades
    average_trade: float
    max_drawdown: float  # largest peak-to-trough fall, in account currency
    max_drawdown_pct: float  # the same fall as a percentage of the peak
    starting_balance: float
    final_balance: float


def summarize(result: BacktestResult) -> Summary:
    pnls = [trade.pnl for trade in result.trades]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p < 0]
    gross_profit = sum(wins)
    gross_loss = sum(losses)

    peak = result.starting_balance
    max_dd = 0.0
    max_dd_pct = 0.0
    for _, balance in result.equity:
        peak = max(peak, balance)
        drawdown = peak - balance
        if drawdown > max_dd:
            max_dd = drawdown
            max_dd_pct = (drawdown / peak * 100) if peak > 0 else 0.0

    return Summary(
        trades=len(pnls),
        wins=len(wins),
        losses=len(losses),
        win_rate=(len(wins) / len(pnls)) if pnls else 0.0,
        net_profit=sum(pnls),
        gross_profit=gross_profit,
        gross_loss=gross_loss,
        profit_factor=(gross_profit / -gross_loss) if gross_loss < 0 else None,
        average_trade=(sum(pnls) / len(pnls)) if pnls else 0.0,
        max_drawdown=max_dd,
        max_drawdown_pct=max_dd_pct,
        starting_balance=result.starting_balance,
        final_balance=result.final_balance,
    )


def format_summary(summary: Summary, title: str = "Backtest") -> str:
    factor = "n/a" if summary.profit_factor is None else f"{summary.profit_factor:.2f}"
    lines = [
        f"== {title} ==",
        f"Trades:          {summary.trades} ({summary.wins} wins, {summary.losses} losses)",
        f"Win rate:        {summary.win_rate * 100:.1f}%",
        f"Net profit:      {summary.net_profit:+.2f}",
        f"Profit factor:   {factor}",
        f"Average trade:   {summary.average_trade:+.2f}",
        f"Max drawdown:    {summary.max_drawdown:.2f} ({summary.max_drawdown_pct:.1f}%)",
        f"Balance:         {summary.starting_balance:.2f} -> {summary.final_balance:.2f}",
    ]
    return "\n".join(lines)
