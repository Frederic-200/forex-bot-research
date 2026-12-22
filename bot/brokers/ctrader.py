"""cTrader Open API adapter.

Reads: account details, live quotes, historical bars, open positions and
closed trades. Orders: market orders with a broker-held stop-loss, and
closing a position.

Orders are DEMO ONLY for now. Both order methods refuse to run when cTrader
reports a live account, whatever the configured mode is. An order must also
carry the risk gate's approval for exactly that order.

The automated tests use simulated broker replies. The read-only calls have
also been run by hand against a real cTrader demo account.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Callable

from bot.brokers.base import (
    AccountInfo,
    Approval,
    Broker,
    BrokerError,
    ClosedTrade,
    OrderRejected,
    OrderRequest,
    Position,
    Quote,
    Side,
    SymbolCosts,
    require_approval,
)
from bot.brokers.ctrader_transport import (
    DEMO_HOST,
    LIVE_HOST,
    CTraderConnection,
    CTraderRefusal,
    load_messages,
)
from bot.config import Settings
from bot.data.bars import Bar

# cTrader sends prices as integers in units of 1/100000
PRICE_SCALE = 100_000
# Volume is in cents of a unit: 1.00 lot = 100,000 units = 10,000,000
VOLUME_PER_LOT = 10_000_000

PERIODS = {"M1": 1, "M5": 5, "M15": 7, "M30": 8, "H1": 9, "H4": 10, "D1": 12}
# Days of history asked for per request. Kept small to stay well inside the
# server's limits for each bar size.
CHUNK_DAYS = {"M1": 3, "M5": 3, "M15": 60, "M30": 60, "H1": 60, "H4": 300, "D1": 300}
# The API allows 5 historical requests per second per connection.
HISTORY_PAUSE_SECONDS = 0.25

# Seconds to wait for an order to be filled or refused
ORDER_TIMEOUT = 30.0
# How often, and how far apart, a new position is re-read to confirm its stop
STOP_CHECKS = 4
STOP_CHECK_PAUSE = 0.5

# Values from the API's enums (ProtoOAOrderType, ProtoOATradeSide, ProtoOAExecutionType)
ORDER_TYPE_MARKET = 1
TRADE_SIDE_BUY, TRADE_SIDE_SELL = 1, 2
EXECUTION_FILLED, EXECUTION_PARTIAL_FILL = 3, 11
EXECUTION_REFUSED = (5, 6, 7)  # cancelled, expired, rejected
# ProtoOASwapCalculationType and ProtoOACommissionType
SWAP_IN_PIPS = 0
COMMISSION_USD_PER_MILLION_USD = 1

_LIVE_ORDERS_MESSAGE = (
    "cTrader reports a LIVE account. Orders on live accounts are disabled in this version."
)


class CTraderBroker(Broker):
    def __init__(
        self,
        settings: Settings,
        connection: CTraderConnection | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._settings = settings
        self._conn = connection
        self._sleep = sleep
        self._api = None
        self._account_id: int | None = None
        self._is_live = False
        self._balance = 0.0
        self._currency = ""
        self._symbol_ids: dict[str, int] = {}
        self._symbol_names: dict[int, str] = {}
        self._quote_assets: dict[int, int] = {}
        self._base_assets: dict[int, int] = {}
        self._deposit_asset: int | None = None
        self._asset_names: dict[int, str] = {}
        self._subscribed: set[int] = set()
        self._price_steps: dict[int, int] = {}
        self._bids: dict[int, float] = {}
        self._asks: dict[int, float] = {}

    # -- connection ---------------------------------------------------------

    def _credential(self, key: str) -> str:
        value = self._settings.credentials.get(key, "")
        if not value:
            raise BrokerError(
                f"{key} is not set. Add it to your .env file (see .env.example)."
            )
        return value

    def connect(self) -> None:
        client_id = self._credential("CTRADER_CLIENT_ID")
        client_secret = self._credential("CTRADER_CLIENT_SECRET")
        access_token = self._credential("CTRADER_ACCESS_TOKEN")
        _, self._api = load_messages()
        api = self._api

        if self._conn is None:
            host = LIVE_HOST if self._settings.is_live else DEMO_HOST
            self._conn = CTraderConnection(host)
        self._conn.connect()

        self._conn.request(
            api.ProtoOAApplicationAuthReq(clientId=client_id, clientSecret=client_secret)
        )
        listing = self._conn.request(
            api.ProtoOAGetAccountListByAccessTokenReq(accessToken=access_token)
        )
        account = self._choose_account(list(listing.ctidTraderAccount))
        self._account_id = int(account.ctidTraderAccountId)
        self._is_live = bool(account.isLive)

        self._conn.request(
            api.ProtoOAAccountAuthReq(
                ctidTraderAccountId=self._account_id, accessToken=access_token
            )
        )
        self._refresh_account()
        self._load_symbols()

    def _choose_account(self, accounts: list):
        wanted_mode = "live" if self._settings.is_live else "demo"
        wanted_id = self._settings.credentials.get("CTRADER_ACCOUNT_ID", "").strip()

        if wanted_id:
            for account in accounts:
                if str(account.ctidTraderAccountId) == wanted_id:
                    actual = "live" if account.isLive else "demo"
                    if actual != wanted_mode:
                        raise BrokerError(
                            f"CTRADER_ACCOUNT_ID points at a {actual} account but "
                            f"MODE needs a {wanted_mode} account. Refusing to continue."
                        )
                    return account
            raise BrokerError(
                "CTRADER_ACCOUNT_ID was not found among the accounts this access "
                "token can use. Run: python -m bot.tools.ctrader_auth accounts"
            )

        matching = [a for a in accounts if bool(a.isLive) == self._settings.is_live]
        if len(matching) == 1:
            return matching[0]
        if not matching:
            raise BrokerError(f"This access token has no {wanted_mode} account.")
        raise BrokerError(
            f"This access token has {len(matching)} {wanted_mode} accounts. Set "
            "CTRADER_ACCOUNT_ID in .env to choose one. To list them run: "
            "python -m bot.tools.ctrader_auth accounts"
        )

    def _require_connection(self):
        if self._conn is None or self._account_id is None or self._api is None:
            raise BrokerError("cTrader broker is not connected; call connect() first")
        return self._api

    def _refresh_balance(self):
        api = self._require_connection()
        trader = self._conn.request(
            api.ProtoOATraderReq(ctidTraderAccountId=self._account_id)
        ).trader
        digits = trader.moneyDigits if trader.HasField("moneyDigits") else 2
        self._balance = trader.balance / (10**digits)
        return trader

    def _refresh_account(self) -> None:
        api = self._require_connection()
        trader = self._refresh_balance()
        assets = self._conn.request(
            api.ProtoOAAssetListReq(ctidTraderAccountId=self._account_id)
        )
        self._deposit_asset = int(trader.depositAssetId)
        for asset in assets.asset:
            self._asset_names[int(asset.assetId)] = asset.name
            if asset.assetId == trader.depositAssetId:
                self._currency = asset.name

    def _load_symbols(self) -> None:
        api = self._require_connection()
        listing = self._conn.request(
            api.ProtoOASymbolsListReq(ctidTraderAccountId=self._account_id)
        )
        for symbol in listing.symbol:
            if symbol.HasField("enabled") and not symbol.enabled:
                continue
            name = symbol.symbolName.upper()
            self._symbol_ids[name] = int(symbol.symbolId)
            self._symbol_names[int(symbol.symbolId)] = name
            self._base_assets[int(symbol.symbolId)] = int(symbol.baseAssetId)
            self._quote_assets[int(symbol.symbolId)] = int(symbol.quoteAssetId)

    def _symbol_id(self, symbol: str) -> int:
        try:
            return self._symbol_ids[symbol.upper()]
        except KeyError:
            raise BrokerError(f"Symbol {symbol} is not available on this account") from None

    def idle(self, seconds: float) -> None:
        """Wait while keeping the connection alive and collecting prices."""
        self._require_connection()
        self._conn.poll(seconds)
        self._drain_events()

    def disconnect(self) -> None:
        if self._conn is not None:
            self._conn.close()

    # -- account and prices -------------------------------------------------

    def account_info(self) -> AccountInfo:
        self._require_connection()
        return AccountInfo(
            account_id=str(self._account_id),
            is_live=self._is_live,  # as reported by cTrader, not by our config
            balance=round(self._balance, 2),
            currency=self._currency,
        )

    def equity(self) -> float:
        """Balance plus net open profit or loss, both as cTrader reports them."""
        api = self._require_connection()
        self._refresh_balance()
        reply = self._conn.request(
            api.ProtoOAGetPositionUnrealizedPnLReq(ctidTraderAccountId=self._account_id)
        )
        scale = 10**reply.moneyDigits
        open_pnl = sum(item.netUnrealizedPnL for item in reply.positionUnrealizedPnL) / scale
        return round(self._balance + open_pnl, 2)

    def _drain_events(self) -> None:
        while self._conn.events:
            event = self._conn.events.popleft()
            if type(event).__name__ != "ProtoOASpotEvent":
                continue
            symbol_id = int(event.symbolId)
            if event.HasField("bid"):
                self._bids[symbol_id] = event.bid / PRICE_SCALE
            if event.HasField("ask"):
                self._asks[symbol_id] = event.ask / PRICE_SCALE

    def get_quote(self, symbol: str, timeout: float = 10.0) -> Quote:
        api = self._require_connection()
        symbol_id = self._symbol_id(symbol)
        if symbol_id not in self._subscribed:
            self._conn.request(
                api.ProtoOASubscribeSpotsReq(
                    ctidTraderAccountId=self._account_id, symbolId=[symbol_id]
                )
            )
            self._subscribed.add(symbol_id)

        deadline = time.monotonic() + timeout
        while True:
            self._drain_events()
            if symbol_id in self._bids and symbol_id in self._asks:
                return Quote(symbol.upper(), self._bids[symbol_id], self._asks[symbol_id])
            if time.monotonic() >= deadline:
                raise BrokerError(
                    f"No price received for {symbol} within {timeout:.0f}s "
                    "(the market may be closed)"
                )
            self._conn.poll(0.5)

    # -- history ------------------------------------------------------------

    def history(
        self, symbol: str, timeframe: str, start: datetime, end: datetime
    ) -> list[Bar]:
        """Download historical bars for [start, end). Prices are BID prices.

        The backtester treats bars as mid prices, so bid-based bars sit half a
        spread low. That is small next to the spread cost it already charges.
        """
        api = self._require_connection()
        timeframe = timeframe.upper()
        if timeframe not in PERIODS:
            raise BrokerError(f"Unsupported timeframe {timeframe}; use one of {sorted(PERIODS)}")
        if start.tzinfo is None or end.tzinfo is None:
            raise BrokerError("start and end must be timezone-aware (UTC)")
        if end <= start:
            raise BrokerError("end must be after start")

        symbol_id = self._symbol_id(symbol)
        step = timedelta(days=CHUNK_DAYS[timeframe])
        bars: dict[datetime, Bar] = {}
        cursor = start
        first = True
        while cursor < end:
            chunk_end = min(cursor + step, end)
            if not first:
                self._sleep(HISTORY_PAUSE_SECONDS)
            first = False
            reply = self._conn.request(
                api.ProtoOAGetTrendbarsReq(
                    ctidTraderAccountId=self._account_id,
                    fromTimestamp=int(cursor.timestamp() * 1000),
                    toTimestamp=int(chunk_end.timestamp() * 1000),
                    period=PERIODS[timeframe],
                    symbolId=symbol_id,
                ),
                timeout=30.0,
            )
            for item in reply.trendbar:
                opened = datetime.fromtimestamp(
                    item.utcTimestampInMinutes * 60, tz=timezone.utc
                )
                if not start <= opened < end:
                    continue
                low = item.low
                bars[opened] = Bar(
                    time=opened,
                    open=(low + item.deltaOpen) / PRICE_SCALE,
                    high=(low + item.deltaHigh) / PRICE_SCALE,
                    low=low / PRICE_SCALE,
                    close=(low + item.deltaClose) / PRICE_SCALE,
                    volume=float(item.volume),
                )
            cursor = chunk_end
        return [bars[key] for key in sorted(bars)]

    # -- positions and orders -----------------------------------------------

    def _to_position(self, item) -> Position:
        trade = item.tradeData
        symbol_id = int(trade.symbolId)
        return Position(
            position_id=str(item.positionId),
            client_order_id=trade.label,
            symbol=self._symbol_names.get(symbol_id, str(symbol_id)),
            side=Side.BUY if trade.tradeSide == TRADE_SIDE_BUY else Side.SELL,
            lots=trade.volume / VOLUME_PER_LOT,
            entry_price=item.price,
            stop_loss=item.stopLoss if item.HasField("stopLoss") else 0.0,
            take_profit=item.takeProfit if item.HasField("takeProfit") else 0.0,
        )

    def _reconcile(self):
        api = self._require_connection()
        return self._conn.request(api.ProtoOAReconcileReq(ctidTraderAccountId=self._account_id))

    def positions(self) -> list[Position]:
        return [self._to_position(item) for item in self._reconcile().position]

    def _refuse_live(self) -> None:
        if self._is_live:
            raise BrokerError(_LIVE_ORDERS_MESSAGE)

    def _price_step(self, symbol_id: int) -> int:
        """Smallest price change for a symbol, in units of 1/100000."""
        if symbol_id not in self._price_steps:
            api = self._require_connection()
            reply = self._conn.request(
                api.ProtoOASymbolByIdReq(
                    ctidTraderAccountId=self._account_id, symbolId=[symbol_id]
                )
            )
            if not reply.symbol:
                raise BrokerError("cTrader returned no details for the symbol")
            self._price_steps[symbol_id] = 10 ** max(0, 5 - int(reply.symbol[0].digits))
        return self._price_steps[symbol_id]

    @staticmethod
    def _refusal_text(message) -> str:
        code = getattr(message, "errorCode", "") or "ORDER_REFUSED"
        description = getattr(message, "description", "")
        return f"{code}: {description}" if description else code

    def place_market_order(self, order: OrderRequest, approval: Approval) -> Position:
        """Send a market order. The stop-loss is held by cTrader.

        cTrader takes the stop of a market order as a distance from the fill
        price, so the distance is measured from the current quote and the
        final stop price moves with any slippage on the fill.
        """
        api = self._require_connection()
        require_approval(order, approval)
        self._refuse_live()
        client_id = order.client_order_id
        if not client_id:
            raise OrderRejected("client_order_id is required")
        symbol_id = self._symbol_id(order.symbol)

        # Idempotency: if this ID already opened a position, return that one.
        for position in self.positions():
            if position.client_order_id == client_id:
                return position

        quote = self.get_quote(order.symbol)
        buy = order.side is Side.BUY
        reference = quote.ask if buy else quote.bid
        step = self._price_step(symbol_id)

        def distance(price: float) -> int:
            gap = (reference - price) if buy else (price - reference)
            return int(round(gap * PRICE_SCALE / step)) * step

        stop_distance = distance(order.stop_loss)
        if stop_distance <= 0:
            raise OrderRejected("The stop-loss is on the wrong side of the current price")
        request = api.ProtoOANewOrderReq(
            ctidTraderAccountId=self._account_id,
            symbolId=symbol_id,
            orderType=ORDER_TYPE_MARKET,
            tradeSide=TRADE_SIDE_BUY if buy else TRADE_SIDE_SELL,
            volume=int(round(order.lots * VOLUME_PER_LOT)),
            label=client_id,
            clientOrderId=client_id,
            relativeStopLoss=stop_distance,
        )
        if order.take_profit:
            target_distance = -distance(order.take_profit)
            if target_distance <= 0:
                raise OrderRejected("The take-profit is on the wrong side of the current price")
            request.relativeTakeProfit = target_distance

        def is_final(message, is_reply: bool) -> bool:
            kind = type(message).__name__
            if kind == "ProtoOAOrderErrorEvent":
                return is_reply
            if kind != "ProtoOAExecutionEvent":
                return False
            ours = (
                message.order.clientOrderId == client_id
                or message.order.tradeData.label == client_id
                or message.position.tradeData.label == client_id
            )
            return ours and message.executionType in (
                EXECUTION_FILLED,
                EXECUTION_PARTIAL_FILL,
                *EXECUTION_REFUSED,
            )

        try:
            reply = self._conn.converse(request, is_final, timeout=ORDER_TIMEOUT)
        except CTraderRefusal as error:
            raise OrderRejected(str(error)) from None
        if type(reply).__name__ == "ProtoOAOrderErrorEvent" or (
            reply.executionType in EXECUTION_REFUSED
        ):
            raise OrderRejected(f"cTrader refused the order: {self._refusal_text(reply)}")
        return self._confirm_stop(self._to_position(reply.position))

    def _confirm_stop(self, position: Position) -> Position:
        """Make sure a new position really has its stop-loss at the broker.

        The fill message usually arrives before cTrader attaches the stop, so
        the position is read back. If no stop appears, the position is closed.
        """
        for attempt in range(STOP_CHECKS):
            if position.stop_loss > 0:
                return position
            if attempt:
                self._conn.poll(STOP_CHECK_PAUSE)
            for current in self.positions():
                if current.position_id == position.position_id:
                    position = current
        if position.stop_loss > 0:
            return position
        self.close_position(position.position_id)
        raise BrokerError(
            f"Position {position.position_id} had no stop-loss at the broker, so it was closed"
        )

    def _to_closed_trade(self, deal) -> ClosedTrade:
        detail = deal.closePositionDetail
        if detail.HasField("moneyDigits"):
            digits = detail.moneyDigits
        else:
            digits = deal.moneyDigits if deal.HasField("moneyDigits") else 2
        # Commission, swap and the conversion fee arrive as signed amounts.
        net = detail.grossProfit + detail.swap + detail.commission + detail.pnlConversionFee
        symbol_id = int(deal.symbolId)
        return ClosedTrade(
            deal_id=str(deal.dealId),
            position_id=str(deal.positionId),
            symbol=self._symbol_names.get(symbol_id, str(symbol_id)),
            closed_at=datetime.fromtimestamp(deal.executionTimestamp / 1000, tz=timezone.utc),
            net_pnl=round(net / (10**digits), 2),
            lots=detail.closedVolume / VOLUME_PER_LOT,
            commission=detail.commission / (10**digits),
            swap=detail.swap / (10**digits),
        )

    def close_position(self, position_id: str) -> ClosedTrade:
        api = self._require_connection()
        self._refuse_live()
        volume = None
        for item in self._reconcile().position:
            if str(item.positionId) == str(position_id):
                volume = item.tradeData.volume
        if volume is None:
            raise BrokerError(f"No open position with id {position_id}")

        def is_final(message, is_reply: bool) -> bool:
            kind = type(message).__name__
            if kind == "ProtoOAOrderErrorEvent":
                return is_reply or str(message.positionId) == str(position_id)
            if kind != "ProtoOAExecutionEvent":
                return False
            if str(message.position.positionId) != str(position_id):
                return False
            if message.executionType in EXECUTION_REFUSED:
                return True
            return message.executionType in (
                EXECUTION_FILLED,
                EXECUTION_PARTIAL_FILL,
            ) and message.deal.HasField("closePositionDetail")

        request = api.ProtoOAClosePositionReq(
            ctidTraderAccountId=self._account_id, positionId=int(position_id), volume=volume
        )
        try:
            reply = self._conn.converse(request, is_final, timeout=ORDER_TIMEOUT)
        except CTraderRefusal as error:
            raise OrderRejected(str(error)) from None
        if type(reply).__name__ == "ProtoOAOrderErrorEvent" or (
            reply.executionType in EXECUTION_REFUSED
        ):
            raise OrderRejected(f"cTrader refused to close: {self._refusal_text(reply)}")
        return self._to_closed_trade(reply.deal)

    def closed_trades(self, since: datetime) -> list[ClosedTrade]:
        """Every closing fill on the account since `since` (at most a week back)."""
        api = self._require_connection()
        if since.tzinfo is None:
            raise BrokerError("since must be timezone-aware (UTC)")
        now = datetime.now(timezone.utc)
        start = max(since, now - timedelta(days=7) + timedelta(minutes=1))
        reply = self._conn.request(
            api.ProtoOADealListReq(
                ctidTraderAccountId=self._account_id,
                fromTimestamp=int(start.timestamp() * 1000),
                toTimestamp=int(now.timestamp() * 1000) + 1000,
                maxRows=1000,
            )
        )
        return [
            self._to_closed_trade(deal)
            for deal in reply.deal
            if deal.HasField("closePositionDetail")
        ]

    # -- costs --------------------------------------------------------------

    def symbol_costs(self, symbol: str) -> SymbolCosts:
        """Commission and swap as cTrader states them for a symbol."""
        api = self._require_connection()
        symbol_id = self._symbol_id(symbol)
        reply = self._conn.request(
            api.ProtoOASymbolByIdReq(ctidTraderAccountId=self._account_id, symbolId=[symbol_id])
        )
        if not reply.symbol:
            raise BrokerError("cTrader returned no details for the symbol")
        spec = reply.symbol[0]

        in_pips = spec.swapCalculationType == SWAP_IN_PIPS
        days = ("none", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")
        days += ("Sunday",)
        triple = days[spec.swapRollover3Days] if 0 <= spec.swapRollover3Days < 8 else "unknown"

        if spec.HasField("preciseTradingCommissionRate"):
            rate = spec.preciseTradingCommissionRate / 10**8
        else:
            rate = spec.commission / 100
        note, per_lot = f"type {spec.commissionType}, rate {rate:g}", None
        if spec.commissionType == COMMISSION_USD_PER_MILLION_USD:
            note = f"{rate:g} USD per 1,000,000 USD traded, charged on each side"
            lot_units = (spec.lotSize or VOLUME_PER_LOT) / 100
            # The lot's value in USD needs the base currency's price in USD.
            usd_per_base = None
            if self._asset_names.get(self._base_assets.get(symbol_id)) == "USD":
                usd_per_base = 1.0
            elif self._asset_names.get(self._quote_assets.get(symbol_id)) == "USD":
                quote = self.get_quote(symbol)
                usd_per_base = (quote.bid + quote.ask) / 2
            if usd_per_base is not None and self._currency == "USD":
                per_lot = round(2 * rate * lot_units * usd_per_base / 1_000_000, 2)
        return SymbolCosts(
            symbol=symbol.upper(),
            pip_size=10 ** -int(spec.pipPosition),
            swap_long_pips=spec.swapLong if in_pips else None,
            swap_short_pips=spec.swapShort if in_pips else None,
            triple_swap_day=triple,
            commission_note=note,
            commission_per_lot=per_lot,
        )
