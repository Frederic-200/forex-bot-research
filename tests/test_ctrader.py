"""cTrader adapter tests against a simulated server.

Nothing here touches the network. A fake socket plays the broker's side of
the conversation using the real Protobuf message definitions.
"""

import struct
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

pytest.importorskip("ctrader_open_api")

from ctrader_open_api.messages import OpenApiCommonMessages_pb2 as common  # noqa: E402
from ctrader_open_api.messages import OpenApiMessages_pb2 as api  # noqa: E402
from ctrader_open_api.messages import OpenApiModelMessages_pb2 as model  # noqa: E402

from bot.brokers.base import (  # noqa: E402
    Approval,
    BrokerError,
    OrderRejected,
    OrderRequest,
    Side,
)
from bot.brokers.ctrader import CTraderBroker  # noqa: E402
from bot.brokers.ctrader_transport import CTraderConnection  # noqa: E402
from bot.config import load_settings  # noqa: E402
from bot.guard import ModeGuardError, verify_account  # noqa: E402

DEMO_ID, DEMO_ID_2, LIVE_ID = 111, 222, 999
EURUSD_ID = 1
CREDENTIALS = {
    "CTRADER_CLIENT_ID": "test-client-id",
    "CTRADER_CLIENT_SECRET": "test-client-secret",
    "CTRADER_ACCESS_TOKEN": "test-access-token",
}


class FakeSocket:
    """Plays the server. `handlers` maps a request class to a function that
    returns the replies; a reply wrapped in Event() is sent without the
    request's message ID, like an unsolicited server event."""

    def __init__(self, handlers, chunk_size=None):
        self.handlers = handlers
        self.chunk_size = chunk_size
        self.incoming = bytearray()
        self.outgoing = bytearray()
        self.requests = []

    def settimeout(self, value):
        pass

    def close(self):
        pass

    def sendall(self, data):
        self.incoming.extend(data)
        while len(self.incoming) >= 4:
            (length,) = struct.unpack(">I", self.incoming[:4])
            if len(self.incoming) < 4 + length:
                break
            envelope = common.ProtoMessage()
            envelope.ParseFromString(bytes(self.incoming[4 : 4 + length]))
            del self.incoming[: 4 + length]
            self._answer(envelope)

    def _answer(self, envelope):
        for cls, handler in self.handlers.items():
            if cls().payloadType == envelope.payloadType:
                request = cls()
                request.ParseFromString(envelope.payload)
                self.requests.append(request)
                for reply in handler(request):
                    event = isinstance(reply, Event)
                    message = reply.message if event else reply
                    out = common.ProtoMessage(
                        payloadType=message.payloadType,
                        payload=message.SerializeToString(),
                    )
                    if not event:
                        out.clientMsgId = envelope.clientMsgId
                    data = out.SerializeToString()
                    self.outgoing.extend(struct.pack(">I", len(data)) + data)
                return

    def recv(self, size):
        if not self.outgoing:
            raise TimeoutError
        take = min(size, self.chunk_size or size)
        chunk = bytes(self.outgoing[:take])
        del self.outgoing[:take]
        return chunk


class Event:
    def __init__(self, message):
        self.message = message


def account(account_id, live=False):
    return model.ProtoOACtidTraderAccount(ctidTraderAccountId=account_id, isLive=live)


def standard_handlers(accounts=None, balance_cents=10_000):
    accounts = accounts if accounts is not None else [account(DEMO_ID)]

    def trader(request):
        return [
            api.ProtoOATraderRes(
                ctidTraderAccountId=request.ctidTraderAccountId,
                trader=model.ProtoOATrader(
                    ctidTraderAccountId=request.ctidTraderAccountId,
                    balance=balance_cents,
                    depositAssetId=5,
                    moneyDigits=2,
                ),
            )
        ]

    return {
        api.ProtoOAApplicationAuthReq: lambda r: [api.ProtoOAApplicationAuthRes()],
        api.ProtoOAGetAccountListByAccessTokenReq: lambda r: [
            api.ProtoOAGetAccountListByAccessTokenRes(
                accessToken=r.accessToken, ctidTraderAccount=accounts
            )
        ],
        api.ProtoOAAccountAuthReq: lambda r: [
            api.ProtoOAAccountAuthRes(ctidTraderAccountId=r.ctidTraderAccountId)
        ],
        api.ProtoOATraderReq: trader,
        api.ProtoOAAssetListReq: lambda r: [
            api.ProtoOAAssetListRes(
                ctidTraderAccountId=r.ctidTraderAccountId,
                asset=[
                    model.ProtoOAAsset(assetId=4, name="EUR"),
                    model.ProtoOAAsset(assetId=5, name="USD"),
                ],
            )
        ],
        api.ProtoOASymbolsListReq: lambda r: [
            api.ProtoOASymbolsListRes(
                ctidTraderAccountId=r.ctidTraderAccountId,
                symbol=[
                    model.ProtoOALightSymbol(
                        symbolId=EURUSD_ID,
                        symbolName="EURUSD",
                        enabled=True,
                        baseAssetId=4,
                        quoteAssetId=5,
                    ),
                    model.ProtoOALightSymbol(symbolId=2, symbolName="OLDPAIR", enabled=False),
                ],
            )
        ],
    }


def make_broker(config_dir, handlers=None, env=None, live=False, chunk_size=None):
    values = dict(CREDENTIALS)
    values.update(env or {})
    if live:
        values.update({"MODE": "live", "CONFIRM_LIVE": "yes"})
    settings = load_settings(env=values, config_dir=config_dir)
    if live:
        settings = replace(settings, allowed_account_ids=(str(LIVE_ID),))
    sock = FakeSocket(handlers or standard_handlers(), chunk_size=chunk_size)
    connection = CTraderConnection("test.invalid", sock=sock, timeout=0.2)
    sleeps = []
    broker = CTraderBroker(settings, connection=connection, sleep=sleeps.append)
    return broker, sock, settings, sleeps


# -- transport ----------------------------------------------------------------


def test_request_matches_reply_and_queues_events():
    def handler(request):
        spot = api.ProtoOASpotEvent(ctidTraderAccountId=1, symbolId=7, bid=110000)
        return [Event(spot), api.ProtoOAApplicationAuthRes()]

    sock = FakeSocket({api.ProtoOAApplicationAuthReq: handler})
    connection = CTraderConnection("test.invalid", sock=sock, timeout=0.2)
    reply = connection.request(api.ProtoOAApplicationAuthReq(clientId="a", clientSecret="b"))
    assert type(reply).__name__ == "ProtoOAApplicationAuthRes"
    assert [type(e).__name__ for e in connection.events] == ["ProtoOASpotEvent"]


def test_frames_split_across_reads_are_reassembled():
    sock = FakeSocket(
        {api.ProtoOAApplicationAuthReq: lambda r: [api.ProtoOAApplicationAuthRes()]},
        chunk_size=3,
    )
    connection = CTraderConnection("test.invalid", sock=sock, timeout=0.2)
    reply = connection.request(api.ProtoOAApplicationAuthReq(clientId="a", clientSecret="b"))
    assert type(reply).__name__ == "ProtoOAApplicationAuthRes"


def test_error_reply_raises_with_the_broker_code():
    error = api.ProtoOAErrorRes(errorCode="CH_CLIENT_AUTH_FAILURE", description="bad secret")
    sock = FakeSocket({api.ProtoOAApplicationAuthReq: lambda r: [error]})
    connection = CTraderConnection("test.invalid", sock=sock, timeout=0.2)
    with pytest.raises(BrokerError, match="CH_CLIENT_AUTH_FAILURE"):
        connection.request(api.ProtoOAApplicationAuthReq(clientId="a", clientSecret="b"))


def test_no_reply_times_out():
    sock = FakeSocket({})
    connection = CTraderConnection("test.invalid", sock=sock, timeout=0.05)
    with pytest.raises(BrokerError, match="Timed out"):
        connection.request(api.ProtoOAApplicationAuthReq(clientId="a", clientSecret="b"))


def test_sending_without_a_connection_fails():
    connection = CTraderConnection("test.invalid")
    with pytest.raises(BrokerError):
        connection.send(api.ProtoOAApplicationAuthReq(clientId="a", clientSecret="b"))


# -- connecting and choosing the account ----------------------------------------


def test_connect_reports_the_demo_account(config_dir):
    broker, sock, settings, _ = make_broker(config_dir, chunk_size=11)
    broker.connect()
    info = broker.account_info()
    assert info.account_id == str(DEMO_ID)
    assert info.is_live is False
    assert info.balance == 100.00  # 10,000 with two money digits
    assert info.currency == "USD"
    verify_account(settings, info)  # sandbox + demo account passes the guard
    sent = sock.requests[0]
    assert sent.clientId == "test-client-id" and sent.clientSecret == "test-client-secret"


def test_missing_credentials_are_named(config_dir):
    settings = load_settings(env={}, config_dir=config_dir)
    with pytest.raises(BrokerError, match="CTRADER_CLIENT_ID"):
        CTraderBroker(settings).connect()


def test_sandbox_ignores_live_accounts_when_choosing(config_dir):
    handlers = standard_handlers([account(LIVE_ID, live=True), account(DEMO_ID)])
    broker, *_ = make_broker(config_dir, handlers)
    broker.connect()
    assert broker.account_info().account_id == str(DEMO_ID)
    assert broker.account_info().is_live is False


def test_several_demo_accounts_need_an_explicit_choice(config_dir):
    handlers = standard_handlers([account(DEMO_ID), account(DEMO_ID_2)])
    broker, *_ = make_broker(config_dir, handlers)
    with pytest.raises(BrokerError, match="CTRADER_ACCOUNT_ID"):
        broker.connect()


def test_account_id_selects_among_several(config_dir):
    handlers = standard_handlers([account(DEMO_ID), account(DEMO_ID_2)])
    broker, *_ = make_broker(config_dir, handlers, env={"CTRADER_ACCOUNT_ID": str(DEMO_ID_2)})
    broker.connect()
    assert broker.account_info().account_id == str(DEMO_ID_2)


def test_sandbox_refuses_a_configured_live_account(config_dir):
    handlers = standard_handlers([account(LIVE_ID, live=True), account(DEMO_ID)])
    broker, *_ = make_broker(config_dir, handlers, env={"CTRADER_ACCOUNT_ID": str(LIVE_ID)})
    with pytest.raises(BrokerError, match="live account"):
        broker.connect()


def test_unknown_account_id_is_an_error(config_dir):
    broker, *_ = make_broker(config_dir, env={"CTRADER_ACCOUNT_ID": "12345"})
    with pytest.raises(BrokerError, match="not found"):
        broker.connect()


def test_no_demo_account_is_an_error(config_dir):
    handlers = standard_handlers([account(LIVE_ID, live=True)])
    broker, *_ = make_broker(config_dir, handlers)
    with pytest.raises(BrokerError, match="no demo account"):
        broker.connect()


def test_live_mode_reports_a_live_account_and_guard_checks_allowlist(config_dir):
    handlers = standard_handlers([account(LIVE_ID, live=True), account(DEMO_ID)])
    broker, _, settings, _ = make_broker(config_dir, handlers, live=True)
    broker.connect()
    info = broker.account_info()
    assert info.is_live is True and info.account_id == str(LIVE_ID)
    verify_account(settings, info)
    with pytest.raises(ModeGuardError):
        verify_account(replace(settings, allowed_account_ids=("other",)), info)


def test_calls_before_connect_fail(config_dir):
    broker, *_ = make_broker(config_dir)
    with pytest.raises(BrokerError):
        broker.account_info()


# -- quotes -----------------------------------------------------------------------


def test_quote_is_built_from_separate_bid_and_ask_events(config_dir):
    handlers = standard_handlers()

    def subscribe(request):
        base = dict(ctidTraderAccountId=request.ctidTraderAccountId, symbolId=EURUSD_ID)
        return [
            api.ProtoOASubscribeSpotsRes(ctidTraderAccountId=request.ctidTraderAccountId),
            Event(api.ProtoOASpotEvent(bid=110000, **base)),
            Event(api.ProtoOASpotEvent(ask=110020, **base)),
        ]

    handlers[api.ProtoOASubscribeSpotsReq] = subscribe
    broker, sock, *_ = make_broker(config_dir, handlers)
    broker.connect()
    quote = broker.get_quote("eurusd")
    assert (quote.symbol, quote.bid, quote.ask) == ("EURUSD", 1.1, 1.1002)
    # A second call reuses the subscription instead of subscribing again
    broker.get_quote("EURUSD")
    subscriptions = [r for r in sock.requests if type(r).__name__ == "ProtoOASubscribeSpotsReq"]
    assert len(subscriptions) == 1


def test_quote_times_out_when_no_price_arrives(config_dir):
    handlers = standard_handlers()
    handlers[api.ProtoOASubscribeSpotsReq] = lambda r: [
        api.ProtoOASubscribeSpotsRes(ctidTraderAccountId=r.ctidTraderAccountId)
    ]
    broker, *_ = make_broker(config_dir, handlers)
    broker.connect()
    with pytest.raises(BrokerError, match="No price"):
        broker.get_quote("EURUSD", timeout=0.1)


def test_unknown_or_disabled_symbol_is_rejected(config_dir):
    broker, *_ = make_broker(config_dir)
    broker.connect()
    for name in ("GBPJPY", "OLDPAIR"):
        with pytest.raises(BrokerError, match="not available"):
            broker.get_quote(name)


# -- history ------------------------------------------------------------------------


def test_history_decodes_bars_chunks_requests_and_drops_out_of_range(config_dir):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    end = start + timedelta(days=90)
    inside = start + timedelta(hours=5)
    outside = end + timedelta(hours=1)

    def minutes(moment):
        return int(moment.timestamp() // 60)

    def trendbars(request):
        bars = [
            model.ProtoOATrendbar(
                volume=1500,
                low=110000,
                deltaOpen=50,
                deltaHigh=120,
                deltaClose=80,
                utcTimestampInMinutes=minutes(inside),
            ),
            model.ProtoOATrendbar(
                volume=1, low=1, deltaOpen=0, deltaHigh=0, deltaClose=0,
                utcTimestampInMinutes=minutes(outside),
            ),
        ]
        return [
            api.ProtoOAGetTrendbarsRes(
                ctidTraderAccountId=request.ctidTraderAccountId,
                period=request.period,
                timestamp=0,
                trendbar=bars,
            )
        ]

    handlers = standard_handlers()
    handlers[api.ProtoOAGetTrendbarsReq] = trendbars
    broker, sock, _, sleeps = make_broker(config_dir, handlers)
    broker.connect()
    (bar,) = broker.history("EURUSD", "h1", start, end)

    # low 1.10000, open +50, high +120, close +80 points of 1/100000
    assert bar.time == inside
    assert (bar.open, bar.high, bar.low, bar.close) == (1.1005, 1.1012, 1.1, 1.1008)
    assert bar.volume == 1500.0

    requests = [r for r in sock.requests if type(r).__name__ == "ProtoOAGetTrendbarsReq"]
    assert len(requests) == 2  # 90 days of H1 in 60-day chunks
    assert requests[0].period == 9 and requests[0].symbolId == EURUSD_ID
    assert requests[0].fromTimestamp == int(start.timestamp() * 1000)
    assert requests[0].toTimestamp == requests[1].fromTimestamp
    assert requests[1].toTimestamp == int(end.timestamp() * 1000)
    assert sleeps == [0.25]  # one pause between the two requests


def test_history_rejects_bad_arguments(config_dir):
    broker, *_ = make_broker(config_dir)
    broker.connect()
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    with pytest.raises(BrokerError, match="Unsupported timeframe"):
        broker.history("EURUSD", "H3", now, now + timedelta(days=1))
    with pytest.raises(BrokerError, match="after start"):
        broker.history("EURUSD", "H1", now, now)
    with pytest.raises(BrokerError, match="timezone-aware"):
        broker.history("EURUSD", "H1", datetime(2026, 1, 1), now)


# -- positions and orders -------------------------------------------------------------


def test_positions_are_converted(config_dir):
    handlers = standard_handlers()
    handlers[api.ProtoOAReconcileReq] = lambda r: [
        api.ProtoOAReconcileRes(
            ctidTraderAccountId=r.ctidTraderAccountId,
            position=[
                model.ProtoOAPosition(
                    positionId=42,
                    tradeData=model.ProtoOATradeData(
                        symbolId=EURUSD_ID, volume=100_000, tradeSide=2, label="order-7"
                    ),
                    positionStatus=1,
                    swap=0,
                    price=1.1010,
                    stopLoss=1.1050,
                )
            ],
        )
    ]
    broker, *_ = make_broker(config_dir, handlers)
    broker.connect()
    (position,) = broker.positions()
    assert position.position_id == "42"
    assert position.client_order_id == "order-7"
    assert position.symbol == "EURUSD"
    assert position.side is Side.SELL
    assert position.lots == 0.01  # 100,000 volume = 1,000 units
    assert position.entry_price == 1.1010
    assert position.stop_loss == 1.1050


POSITION_ID, ORDER_ID = 42, 77


def order_request(order_id="o-1", side=Side.BUY, stop=1.0962, take_profit=None):
    return OrderRequest("EURUSD", side, 0.01, stop, order_id, take_profit)


def send(broker, order):
    return broker.place_market_order(order, Approval(order=order))


def open_position(label, side=1, stop=1.0962):
    return model.ProtoOAPosition(
        positionId=POSITION_ID,
        tradeData=model.ProtoOATradeData(
            symbolId=EURUSD_ID, volume=100_000, tradeSide=side, label=label
        ),
        positionStatus=1,
        swap=0,
        price=1.1002,
        **({"stopLoss": stop} if stop else {}),
    )


def trading_handlers(accounts=None, positions=None):
    """A server with quotes, symbol details and an empty (or given) position list."""
    handlers = standard_handlers(accounts)
    positions = positions if positions is not None else []

    def subscribe(request):
        base = dict(ctidTraderAccountId=request.ctidTraderAccountId, symbolId=EURUSD_ID)
        return [
            api.ProtoOASubscribeSpotsRes(ctidTraderAccountId=request.ctidTraderAccountId),
            Event(api.ProtoOASpotEvent(bid=110000, ask=110020, **base)),
        ]

    handlers[api.ProtoOASubscribeSpotsReq] = subscribe
    handlers[api.ProtoOASymbolByIdReq] = lambda r: [
        api.ProtoOASymbolByIdRes(
            ctidTraderAccountId=r.ctidTraderAccountId,
            symbol=[model.ProtoOASymbol(symbolId=EURUSD_ID, digits=5, pipPosition=4)],
        )
    ]
    handlers[api.ProtoOAReconcileReq] = lambda r: [
        api.ProtoOAReconcileRes(ctidTraderAccountId=r.ctidTraderAccountId, position=positions)
    ]
    return handlers


def execution(request, kind, label="", **fields):
    order = model.ProtoOAOrder(
        orderId=ORDER_ID,
        tradeData=model.ProtoOATradeData(
            symbolId=EURUSD_ID, volume=100_000, tradeSide=1, label=label
        ),
        orderType=1,
        orderStatus=1,
        clientOrderId=label,
    )
    return api.ProtoOAExecutionEvent(
        ctidTraderAccountId=request.ctidTraderAccountId, executionType=kind, order=order, **fields
    )


def closing_deal(gross=-400, commission=-6, swap=-1):
    return model.ProtoOADeal(
        dealId=900,
        orderId=ORDER_ID + 1,
        positionId=POSITION_ID,
        volume=100_000,
        filledVolume=100_000,
        symbolId=EURUSD_ID,
        createTimestamp=1_768_392_000_000,
        executionTimestamp=1_768_392_000_000,
        tradeSide=2,
        dealStatus=2,
        closePositionDetail=model.ProtoOAClosePositionDetail(
            entryPrice=1.1002,
            grossProfit=gross,
            swap=swap,
            commission=commission,
            balance=9_593,
            moneyDigits=2,
        ),
    )


def test_market_order_is_sent_with_a_relative_stop_and_returns_the_fill(config_dir):
    at_broker = []
    handlers = trading_handlers(positions=at_broker)

    def new_order(r):
        at_broker.append(open_position(r.label))
        return [
            execution(r, 2, label=r.label),  # accepted
            # As on the real server: the fill is a separate event without the
            # request's ID, and it does not show the stop-loss yet.
            Event(execution(r, 3, label=r.label, position=open_position(r.label, stop=None))),
        ]

    handlers[api.ProtoOANewOrderReq] = new_order
    broker, sock, *_ = make_broker(config_dir, handlers)
    broker.connect()
    position = send(broker, order_request(take_profit=1.1082))

    (sent,) = [r for r in sock.requests if type(r).__name__ == "ProtoOANewOrderReq"]
    assert sent.orderType == 1 and sent.tradeSide == 1
    assert sent.volume == 100_000  # 0.01 lot
    assert sent.label == "o-1" and sent.clientOrderId == "o-1"
    assert sent.relativeStopLoss == 400  # 40 pips under the 1.10020 ask
    assert sent.relativeTakeProfit == 800
    assert not sent.HasField("stopLoss")
    assert position.position_id == str(POSITION_ID)
    assert position.client_order_id == "o-1"
    assert position.entry_price == 1.1002 and position.stop_loss == 1.0962


def test_sell_order_measures_its_stop_from_the_bid(config_dir):
    handlers = trading_handlers()
    handlers[api.ProtoOANewOrderReq] = lambda r: [
        execution(r, 3, label=r.label, position=open_position(r.label, side=2, stop=1.104))
    ]
    broker, sock, *_ = make_broker(config_dir, handlers)
    broker.connect()
    position = send(broker, order_request(side=Side.SELL, stop=1.1040))
    (sent,) = [r for r in sock.requests if type(r).__name__ == "ProtoOANewOrderReq"]
    assert sent.tradeSide == 2 and sent.relativeStopLoss == 400
    assert position.side is Side.SELL


def test_a_position_that_never_gets_its_stop_is_closed(config_dir, monkeypatch):
    monkeypatch.setattr("bot.brokers.ctrader.STOP_CHECK_PAUSE", 0.0)
    at_broker = []
    handlers = trading_handlers(positions=at_broker)

    def new_order(r):
        at_broker.append(open_position(r.label, stop=None))
        return [execution(r, 3, label=r.label, position=open_position(r.label, stop=None))]

    handlers[api.ProtoOANewOrderReq] = new_order
    handlers[api.ProtoOAClosePositionReq] = lambda r: [
        execution(r, 3, position=open_position("o-1", stop=None), deal=closing_deal())
    ]
    broker, sock, *_ = make_broker(config_dir, handlers)
    broker.connect()
    with pytest.raises(BrokerError, match="no stop-loss"):
        send(broker, order_request())
    assert [r for r in sock.requests if type(r).__name__ == "ProtoOAClosePositionReq"]


def test_order_without_gate_approval_sends_nothing(config_dir):
    broker, sock, *_ = make_broker(config_dir, trading_handlers())
    broker.connect()
    before = len(sock.requests)
    order = order_request()
    with pytest.raises(BrokerError, match="risk gate"):
        broker.place_market_order(order, None)
    with pytest.raises(BrokerError, match="does not match"):
        broker.place_market_order(order, Approval(order=order_request("other")))
    assert len(sock.requests) == before


def test_orders_are_refused_on_a_live_account(config_dir):
    handlers = trading_handlers([account(LIVE_ID, live=True)], [open_position("o-1")])
    broker, sock, *_ = make_broker(config_dir, handlers, live=True)
    broker.connect()
    before = len(sock.requests)
    with pytest.raises(BrokerError, match="LIVE account"):
        send(broker, order_request())
    with pytest.raises(BrokerError, match="LIVE account"):
        broker.close_position(str(POSITION_ID))
    assert len(sock.requests) == before  # nothing was sent to the broker


def test_an_id_that_already_has_a_position_is_not_sent_again(config_dir):
    handlers = trading_handlers(positions=[open_position("o-1")])
    broker, sock, *_ = make_broker(config_dir, handlers)
    broker.connect()
    position = send(broker, order_request())
    assert position.position_id == str(POSITION_ID)
    assert not [r for r in sock.requests if type(r).__name__ == "ProtoOANewOrderReq"]


def test_refused_orders_raise_order_rejected(config_dir):
    replies = {
        "error reply": lambda r: [
            api.ProtoOAErrorRes(errorCode="MARKET_CLOSED", description="closed")
        ],
        "order error": lambda r: [
            api.ProtoOAOrderErrorEvent(
                ctidTraderAccountId=r.ctidTraderAccountId, errorCode="NOT_ENOUGH_MONEY"
            )
        ],
        "rejected": lambda r: [
            execution(r, 2, label=r.label),
            Event(execution(r, 7, label=r.label, errorCode="TRADING_BAD_VOLUME")),
        ],
    }
    codes = {
        "error reply": "MARKET_CLOSED",
        "order error": "NOT_ENOUGH_MONEY",
        "rejected": "TRADING_BAD_VOLUME",
    }
    for name, handler in replies.items():
        handlers = trading_handlers()
        handlers[api.ProtoOANewOrderReq] = handler
        broker, *_ = make_broker(config_dir, handlers)
        broker.connect()
        with pytest.raises(OrderRejected, match=codes[name]):
            send(broker, order_request())


def test_no_answer_to_an_order_is_an_unknown_outcome_not_a_rejection(config_dir, monkeypatch):
    monkeypatch.setattr("bot.brokers.ctrader.ORDER_TIMEOUT", 0.05)
    handlers = trading_handlers()
    handlers[api.ProtoOANewOrderReq] = lambda r: [execution(r, 2, label=r.label)]
    broker, *_ = make_broker(config_dir, handlers)
    broker.connect()
    with pytest.raises(BrokerError) as caught:
        send(broker, order_request())
    assert not isinstance(caught.value, OrderRejected)


def test_stop_on_the_wrong_side_is_refused_before_sending(config_dir):
    broker, sock, *_ = make_broker(config_dir, trading_handlers())
    broker.connect()
    with pytest.raises(OrderRejected, match="wrong side"):
        send(broker, order_request(stop=1.2000))
    assert not [r for r in sock.requests if type(r).__name__ == "ProtoOANewOrderReq"]


def test_close_position_returns_the_net_result(config_dir):
    handlers = trading_handlers(positions=[open_position("o-1")])
    handlers[api.ProtoOAClosePositionReq] = lambda r: [
        execution(r, 2, position=open_position("o-1")),
        Event(execution(r, 3, position=open_position("o-1"), deal=closing_deal())),
    ]
    broker, sock, *_ = make_broker(config_dir, handlers)
    broker.connect()
    trade = broker.close_position(str(POSITION_ID))
    (sent,) = [r for r in sock.requests if type(r).__name__ == "ProtoOAClosePositionReq"]
    assert sent.positionId == POSITION_ID and sent.volume == 100_000
    assert trade.deal_id == "900" and trade.position_id == str(POSITION_ID)
    assert trade.symbol == "EURUSD"
    assert trade.net_pnl == pytest.approx(-4.07)  # -4.00 gross, -0.06 commission, -0.01 swap
    assert trade.closed_at.tzinfo is not None


def test_closing_an_unknown_position_fails_without_sending(config_dir):
    broker, sock, *_ = make_broker(config_dir, trading_handlers())
    broker.connect()
    with pytest.raises(BrokerError, match="No open position"):
        broker.close_position("555")
    assert not [r for r in sock.requests if type(r).__name__ == "ProtoOAClosePositionReq"]


def test_closed_trades_lists_only_closing_deals(config_dir):
    opening = model.ProtoOADeal(
        dealId=899,
        orderId=ORDER_ID,
        positionId=POSITION_ID,
        volume=100_000,
        filledVolume=100_000,
        symbolId=EURUSD_ID,
        createTimestamp=1_768_391_000_000,
        executionTimestamp=1_768_391_000_000,
        tradeSide=1,
        dealStatus=2,
    )
    handlers = trading_handlers()
    handlers[api.ProtoOADealListReq] = lambda r: [
        api.ProtoOADealListRes(
            ctidTraderAccountId=r.ctidTraderAccountId,
            deal=[opening, closing_deal(gross=250, commission=-6, swap=0)],
            hasMore=False,
        )
    ]
    broker, sock, *_ = make_broker(config_dir, handlers)
    broker.connect()
    since = datetime.now(timezone.utc) - timedelta(hours=5)
    (trade,) = broker.closed_trades(since)
    assert trade.deal_id == "900" and trade.net_pnl == pytest.approx(2.44)
    (sent,) = [r for r in sock.requests if type(r).__name__ == "ProtoOADealListReq"]
    assert sent.fromTimestamp == int(since.timestamp() * 1000)


def test_equity_is_balance_plus_net_open_profit(config_dir):
    handlers = trading_handlers()
    handlers[api.ProtoOAGetPositionUnrealizedPnLReq] = lambda r: [
        api.ProtoOAGetPositionUnrealizedPnLRes(
            ctidTraderAccountId=r.ctidTraderAccountId,
            positionUnrealizedPnL=[
                model.ProtoOAPositionUnrealizedPnL(
                    positionId=POSITION_ID, grossUnrealizedPnL=-250, netUnrealizedPnL=-256
                )
            ],
            moneyDigits=2,
        )
    ]
    broker, *_ = make_broker(config_dir, handlers)
    broker.connect()
    assert broker.equity() == pytest.approx(97.44)  # 100.00 balance - 2.56


def test_symbol_costs_come_from_the_broker_specification(config_dir):
    handlers = trading_handlers()
    handlers[api.ProtoOASymbolByIdReq] = lambda r: [
        api.ProtoOASymbolByIdRes(
            ctidTraderAccountId=r.ctidTraderAccountId,
            symbol=[
                model.ProtoOASymbol(
                    symbolId=EURUSD_ID,
                    digits=5,
                    pipPosition=4,
                    swapRollover3Days=3,
                    swapLong=-0.8,
                    swapShort=0.13,
                    commissionType=1,
                    preciseTradingCommissionRate=3_000_000_000,
                    swapCalculationType=0,
                    lotSize=10_000_000,
                )
            ],
        )
    ]
    broker, *_ = make_broker(config_dir, handlers)
    broker.connect()
    spec = broker.symbol_costs("EURUSD")
    assert spec.pip_size == pytest.approx(0.0001)
    assert spec.swap_long_pips == -0.8 and spec.swap_short_pips == 0.13
    assert spec.triple_swap_day == "Wednesday"
    assert "30 USD per 1,000,000 USD" in spec.commission_note
    # 30 per million on each side of 100,000 EUR at a mid price of 1.1001
    assert spec.commission_per_lot == pytest.approx(6.60, abs=0.01)


def test_closed_trade_carries_lots_commission_and_swap(config_dir):
    handlers = trading_handlers()
    handlers[api.ProtoOADealListReq] = lambda r: [
        api.ProtoOADealListRes(
            ctidTraderAccountId=r.ctidTraderAccountId, deal=[closing_deal()], hasMore=False
        )
    ]
    broker, *_ = make_broker(config_dir, handlers)
    broker.connect()
    (trade,) = broker.closed_trades(datetime.now(timezone.utc) - timedelta(hours=1))
    assert trade.commission == pytest.approx(-0.06) and trade.swap == pytest.approx(-0.01)
