"""Binance (ccxt) broker order construction — no network."""
from __future__ import annotations

from maya.config import RunMode, Settings
from maya.execution.brokers import CCXTBroker
from maya.execution.models import Position
from maya.strategy.models import TradeIntent


class _Ex:
    def __init__(self, open_orders=(), fill_after_polls: int = 0,
                 partial_at_timeout: float | None = None,
                 fail_stop: bool = False,
                 fail_cancel: bool = False,
                 fail_fetch_after_partial: bool = False,
                 cancel_succeeds_on_attempt: int | None = None):
        self.orders = []
        self.cancelled = []
        self.cancel_attempts = 0
        self._open = list(open_orders)
        self._fill_after = fill_after_polls
        self._partial = partial_at_timeout
        self._fail_stop = fail_stop
        self._fail_cancel = fail_cancel
        self._fail_fetch_after_partial = fail_fetch_after_partial
        self._cancel_succeeds_on = cancel_succeeds_on_attempt
        self._polls: dict[str, int] = {}
        self._n = 0
        self._amounts: dict[str, float] = {}
        self._saw_partial = False

    def set_margin_mode(self, *a): pass
    def set_leverage(self, *a): pass

    def create_order(self, symbol, type_, side, amount, price, params=None):
        if self._fail_stop and type_ == "STOP_MARKET":
            raise RuntimeError("stop rejected")
        self._n += 1
        oid = f"o{self._n}"
        self.orders.append((type_, side, amount, price, dict(params or {}), oid))
        self._amounts[oid] = float(amount or 0.0)
        return {"id": oid, "status": "open", "filled": 0.0, "amount": amount,
                "average": price}

    def fetch_order(self, oid, symbol):
        self._polls[oid] = self._polls.get(oid, 0) + 1
        amount = self._amounts.get(oid, 0.0)
        # Once a partial was observed, further polls fail (including the
        # post-cancel read that used to drop the known fill).
        if self._fail_fetch_after_partial and self._saw_partial:
            raise RuntimeError("fetch_order failed after partial")
        # After cancel, a partial is reported as canceled with its fill.
        if oid in self.cancelled and self._partial is not None:
            return {"id": oid, "status": "canceled", "filled": self._partial,
                    "amount": amount, "average": 100.0}
        if oid in self.cancelled:
            return {"id": oid, "status": "canceled", "filled": 0.0,
                    "amount": amount, "average": 100.0}
        if self._polls[oid] > self._fill_after:
            if self._partial is not None:
                # Still resting with a partial fill (timeout path).
                self._saw_partial = True
                return {"id": oid, "status": "open", "filled": self._partial,
                        "amount": amount, "average": 100.0}
            return {"id": oid, "status": "closed", "filled": amount,
                    "amount": amount, "average": 100.0}
        return {"id": oid, "status": "open", "filled": 0.0, "amount": amount}

    def fetch_open_orders(self, symbol):
        return self._open

    def cancel_order(self, oid, symbol):
        self.cancel_attempts += 1
        if self._fail_cancel:
            raise RuntimeError("cancel rejected")
        if (self._cancel_succeeds_on is not None
                and self.cancel_attempts < self._cancel_succeeds_on):
            raise RuntimeError("cancel rejected")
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
    b.last_fill = None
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
    b = _broker(ex)
    assert b.open_position(_intent(), 0.5, 5)
    types = [o[0] for o in ex.orders]
    assert types == ["limit", "STOP_MARKET", "limit"]
    assert ex.orders[0][5] in ex._polls  # entry was polled
    assert ex.orders[2][2] == 0.5        # TP sized to the fill
    assert b.last_fill is not None and b.last_fill.size == 0.5


def test_unfilled_entry_is_cancelled_without_protective_orders():
    ex = _Ex(fill_after_polls=99)
    assert _broker(ex).open_position(_intent(), 0.5, 5) is False
    assert [o[0] for o in ex.orders] == ["limit"]
    assert ex.cancelled == ["o1"]


def test_partial_fill_at_timeout_keeps_filled_size_and_attaches_stops():
    """Returning 0 on an open partial left contracts on the venue with no stop."""
    ex = _Ex(fill_after_polls=0, partial_at_timeout=0.2)
    b = _broker(ex)
    assert b.open_position(_intent(), 0.5, 5)
    assert ex.cancelled == ["o1"]
    assert b.last_fill is not None and b.last_fill.size == 0.2
    assert [o[0] for o in ex.orders] == ["limit", "STOP_MARKET", "limit"]
    assert ex.orders[2][2] == 0.2  # TP sized to the partial


def test_stop_failure_after_fill_flattens_the_position():
    """Cancelling a filled entry does not close contracts — flatten instead."""
    ex = _Ex(fill_after_polls=0, fail_stop=True)
    b = _broker(ex)
    assert b.open_position(_intent(), 0.5, 5) is False
    types = [o[0] for o in ex.orders]
    assert "market" in types and b.last_fill is None
    market = next(o for o in ex.orders if o[0] == "market")
    assert market[1] == "sell" and market[2] == 0.5 and market[4].get("reduceOnly")


def test_fetch_error_after_partial_flattens_known_fill():
    """A fetch_order error after a partial used to leave filled=0 and cancel
    the entry id instead of closing the contracts already open."""
    ex = _Ex(fill_after_polls=0, partial_at_timeout=0.2,
             fail_fetch_after_partial=True)
    b = _broker(ex)
    assert b.open_position(_intent(), 0.5, 5) is False
    market = next(o for o in ex.orders if o[0] == "market")
    assert market[1] == "sell" and market[2] == 0.2 and market[4].get("reduceOnly")
    assert b.last_fill is None


def test_cancel_retries_until_entry_is_terminal():
    """A single failed cancel must not be treated as done — retry until dead."""
    ex = _Ex(fill_after_polls=99, cancel_succeeds_on_attempt=3)
    assert _broker(ex).open_position(_intent(), 0.5, 5) is False
    assert ex.cancel_attempts == 3
    assert ex.cancelled == ["o1"]
    assert [o[0] for o in ex.orders] == ["limit"]


def test_uncancellable_zero_fill_does_not_pretend_cancelled():
    """Returning 0 after a failed cancel left a live limit that could fill
    later with no stop and no local position."""
    ex = _Ex(fill_after_polls=99, fail_cancel=True)
    assert _broker(ex).open_position(_intent(), 0.5, 5) is False
    assert ex.cancel_attempts == 5
    assert not ex.cancelled
    assert [o[0] for o in ex.orders] == ["limit"]


def test_uncancellable_partial_flattens_known_fill():
    """If the remainder cannot be cancelled, flatten the size already filled
    rather than attach stops while more size can still trade."""
    ex = _Ex(fill_after_polls=0, partial_at_timeout=0.2, fail_cancel=True)
    b = _broker(ex)
    assert b.open_position(_intent(), 0.5, 5) is False
    market = next(o for o in ex.orders if o[0] == "market")
    assert market[2] == 0.2 and b.last_fill is None


def test_breakeven_stop_replacement_uses_the_same_valid_params():
    ex = _Ex(open_orders=[{"id": "s1", "type": "STOP_MARKET", "side": "buy"}])
    pos = Position("BTCUSDT", "short", "x", entry_price=100, stop_loss=101, take_profit=95,
                   quantity=0.5, notional=50, leverage=5, opened_ts=0,
                   confluence_score=8, rr_planned=5)
    assert _broker(ex).update_stop(pos, 100.0)
    assert ex.cancelled == ["s1"]
    (_, side, amount, _, params, _), = _stops(ex)
    assert side == "buy" and amount is None and "reduceOnly" not in params
