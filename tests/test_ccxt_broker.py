"""Binance (ccxt) broker order construction — no network."""
from __future__ import annotations

from maya.config import RunMode, Settings
from maya.execution.brokers import CCXTBroker
from maya.execution.models import Position
from maya.strategy.models import TradeIntent


class _Ex:
    def __init__(self, open_orders=(), fill_after_polls: int = 0):
        self.orders = []
        self.cancelled = []
        self._open = list(open_orders)
        self._fill_after = fill_after_polls
        self._polls: dict[str, int] = {}
        self._n = 0

    def set_margin_mode(self, *a): pass
    def set_leverage(self, *a): pass

    def create_order(self, symbol, type_, side, amount, price, params=None):
        self._n += 1
        oid = f"o{self._n}"
        self.orders.append((type_, side, amount, price, dict(params or {}), oid))
        return {"id": oid, "status": "open", "filled": 0.0, "amount": amount}

    def fetch_order(self, oid, symbol):
        self._polls[oid] = self._polls.get(oid, 0) + 1
        entry = next(o for o in self.orders if o[5] == oid)
        amount = entry[2] or 0.0
        if self._polls[oid] > self._fill_after:
            return {"id": oid, "status": "closed", "filled": amount, "amount": amount}
        return {"id": oid, "status": "open", "filled": 0.0, "amount": amount}

    def fetch_open_orders(self, symbol):
        return self._open

    def cancel_order(self, oid, symbol):
        self.cancelled.append(oid)


class _Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += seconds


def _broker(ex, **kw) -> CCXTBroker:
    b = CCXTBroker.__new__(CCXTBroker)
    b.settings = Settings(mode=RunMode.TESTNET, binance_entry_timeout_s=2.0, **kw)
    b.ex = ex
    clock = _Clock()
    b._clock, b._sleep = clock, clock.sleep
    return b


def _stops(ex):
    return [o for o in ex.orders if o[0] == "STOP_MARKET"]


def _intent(**kw) -> TradeIntent:
    base = dict(symbol="BTCUSDT", direction="long", setup_name="x",
                entry_price=100, stop_loss=99, take_profit_1=105, take_profit_2=106,
                confluence_score=8, expected_rr=5)
    base.update(kw)
    return TradeIntent(**base)


def test_entry_stop_closes_the_position_without_reduce_only_or_amount():
    """Binance rejects closePosition with reduceOnly or a quantity (-1106),
    which left every Binance position without its stop-loss."""
    ex = _Ex(fill_after_polls=0)
    assert _broker(ex).open_position(_intent(), 0.5, 5)
    (_, side, amount, _, params, _), = _stops(ex)
    assert side == "sell" and amount is None
    assert params["closePosition"] is True and "reduceOnly" not in params
    assert params["workingType"] == "MARK_PRICE" and params["stopPrice"] == 99


def test_stop_and_tp_wait_until_entry_fills():
    """Placing SL/TP while the entry still rests left closePosition stops and
    reduce-only TPs live with no position. Protective orders must follow a fill."""
    ex = _Ex(fill_after_polls=2)
    assert _broker(ex).open_position(_intent(), 0.5, 5)
    types = [o[0] for o in ex.orders]
    assert types == ["limit", "STOP_MARKET", "limit"]
    assert ex.orders[0][5] in ex._polls  # entry was polled
    assert ex.orders[2][2] == 0.5        # TP sized to the fill


def test_unfilled_entry_is_cancelled_without_protective_orders():
    ex = _Ex(fill_after_polls=99)
    assert _broker(ex).open_position(_intent(), 0.5, 5) is False
    assert [o[0] for o in ex.orders] == ["limit"]
    assert ex.cancelled == ["o1"]


def test_breakeven_stop_replacement_uses_the_same_valid_params():
    ex = _Ex(open_orders=[{"id": "s1", "type": "STOP_MARKET", "side": "buy"}])
    pos = Position("BTCUSDT", "short", "x", entry_price=100, stop_loss=101, take_profit=95,
                   quantity=0.5, notional=50, leverage=5, opened_ts=0,
                   confluence_score=8, rr_planned=5)
    assert _broker(ex).update_stop(pos, 100.0)
    assert ex.cancelled == ["s1"]
    (_, side, amount, _, params, _), = _stops(ex)
    assert side == "buy" and amount is None and "reduceOnly" not in params
