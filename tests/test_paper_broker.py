from datetime import datetime, timezone

import pytest

from bot.brokers.base import Approval, BrokerError, OrderRequest, Side
from bot.brokers.paper import PaperBroker


@pytest.fixture
def broker():
    paper = PaperBroker(starting_balance=100.0)
    paper.connect()
    paper.set_quote("EURUSD", bid=1.1000, ask=1.1002)
    return paper


def place(broker, symbol, side, lots, stop_loss, client_order_id, take_profit=None):
    order = OrderRequest(symbol, side, lots, stop_loss, client_order_id, take_profit)
    return broker.place_market_order(order, Approval(order=order))


def test_must_connect_first():
    with pytest.raises(BrokerError):
        PaperBroker().account_info()


def test_account_is_never_live(broker):
    account = broker.account_info()
    assert account.is_live is False
    assert account.balance == 100.0


def test_quote_and_spread(broker):
    quote = broker.get_quote("eurusd")
    assert quote.bid == 1.1000
    assert quote.spread == pytest.approx(0.0002)


def test_unknown_symbol_has_no_quote(broker):
    with pytest.raises(BrokerError):
        broker.get_quote("GBPJPY")


def test_buy_fills_at_ask_and_sell_at_bid(broker):
    buy = place(broker, "EURUSD", Side.BUY, 0.01, 1.0960, "o-1")
    sell = place(broker, "EURUSD", Side.SELL, 0.01, 1.1040, "o-2")
    assert buy.entry_price == 1.1002
    assert sell.entry_price == 1.1000


def test_order_without_stop_loss_is_rejected(broker):
    with pytest.raises(BrokerError):
        place(broker, "EURUSD", Side.BUY, 0.01, 0, "o-1")


def test_stop_loss_on_wrong_side_is_rejected(broker):
    with pytest.raises(BrokerError):
        place(broker, "EURUSD", Side.BUY, 0.01, 1.2000, "o-1")
    with pytest.raises(BrokerError):
        place(broker, "EURUSD", Side.SELL, 0.01, 1.0000, "o-2")


def test_same_client_order_id_opens_only_one_position(broker):
    first = place(broker, "EURUSD", Side.BUY, 0.01, 1.0960, "o-1")
    retry = place(broker, "EURUSD", Side.BUY, 0.01, 1.0960, "o-1")
    assert retry == first
    assert len(broker.positions()) == 1


def test_profit_on_a_winning_buy(broker):
    position = place(broker, "EURUSD", Side.BUY, 0.01, 1.0960, "o-1")
    broker.set_quote("EURUSD", bid=1.1042, ask=1.1044)
    # 40 pips on 0.01 lot (1,000 units) = 0.0040 * 1000 = 4.00
    assert broker.close_position(position.position_id).net_pnl == pytest.approx(4.0)
    assert broker.account_info().balance == pytest.approx(104.0)
    assert broker.positions() == []


def test_loss_on_a_losing_sell(broker):
    position = place(broker, "EURUSD", Side.SELL, 0.01, 1.1040, "o-1")
    broker.set_quote("EURUSD", bid=1.1028, ask=1.1030)
    # Sold at 1.1000, bought back at 1.1030: -30 pips = -3.00
    assert broker.close_position(position.position_id).net_pnl == pytest.approx(-3.0)
    assert broker.account_info().balance == pytest.approx(97.0)


def test_closing_unknown_position_fails(broker):
    with pytest.raises(BrokerError):
        broker.close_position("P999")


def test_order_without_gate_approval_is_refused(broker):
    order = OrderRequest("EURUSD", Side.BUY, 0.01, 1.0960, "o-1")
    with pytest.raises(BrokerError, match="risk gate"):
        broker.place_market_order(order, None)
    other = OrderRequest("EURUSD", Side.BUY, 0.05, 1.0960, "o-1")
    with pytest.raises(BrokerError, match="does not match"):
        broker.place_market_order(other, Approval(order=order))
    assert broker.positions() == []


def test_stop_loss_and_take_profit_fill_at_their_own_price(broker):
    place(broker, "EURUSD", Side.BUY, 0.01, 1.0960, "o-1", take_profit=1.1050)
    broker.set_quote("EURUSD", bid=1.1060, ask=1.1062)
    assert broker.positions() == []
    place(broker, "EURUSD", Side.SELL, 0.01, 1.1100, "o-2")
    broker.set_quote("EURUSD", bid=1.1118, ask=1.1120)
    assert broker.positions() == []
    since = datetime(2000, 1, 1, tzinfo=timezone.utc)
    results = [trade.net_pnl for trade in broker.closed_trades(since)]
    # +48 pips to the target, then -40 pips to the stop (sold at 1.1060)
    assert results == [pytest.approx(4.8), pytest.approx(-4.0)]


def test_equity_includes_open_profit_and_loss(broker):
    place(broker, "EURUSD", Side.BUY, 0.01, 1.0960, "o-1")
    broker.set_quote("EURUSD", bid=1.1022, ask=1.1024)
    assert broker.equity() == pytest.approx(102.0)
    assert broker.account_info().balance == 100.0
