"""Broker abstractions for the execution engine.

* :class:`PaperBroker` — records orders and reports fills, no network. Used by
  ``sim`` and ``paper`` modes.
* :class:`CCXTBroker`  — places real reduce-only stop / limit orders on Binance
  USD-M Futures (testnet or live) via ccxt. Used when ``venue=binance``.
* :class:`~maya.execution.metamask_broker.MetaMaskPerpsBroker` — places
  Hyperliquid perp orders through the MetaMask Agent Wallet ``mm`` CLI. Used
  when ``venue=hyperliquid``. Self-custodial, so it needs no exchange API
  keys; it cannot trade Binance, and the ccxt brokers cannot trade
  Hyperliquid, so the two venues are mutually exclusive per run.

The execution engine drives position lifecycle; brokers only place/cancel
orders and report fills.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable, Protocol

from loguru import logger

from maya.config import Settings
from maya.execution.models import Position
from maya.strategy.models import TradeIntent


@dataclass(frozen=True)
class Fill:
    """What the venue says an entry actually filled at."""

    price: float
    size: float


class _EntryStillLive(Exception):
    """Entry limit is still open after cancel retries (known fill retained)."""

    def __init__(self, order_id: str, filled: float) -> None:
        super().__init__(order_id)
        self.order_id = order_id
        self.filled = filled


class Broker(Protocol):
    def open_position(self, intent: TradeIntent, qty: float, leverage: int) -> bool: ...
    def close_position(self, pos: Position, price: float, reason: str) -> None: ...
    def update_stop(self, pos: Position, new_stop: float) -> bool: ...


class PaperBroker:
    """Simulated broker — assumes limit entries fill at the intent price."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def open_position(self, intent: TradeIntent, qty: float, leverage: int) -> bool:
        logger.info("[PAPER] OPEN {} {} qty={:.5f} entry={:.2f} SL={:.2f} TP={:.2f}",
                    intent.direction, intent.symbol, qty, intent.entry_price,
                    intent.stop_loss, intent.take_profit_1)
        return True

    def close_position(self, pos: Position, price: float, reason: str) -> None:
        logger.info("[PAPER] CLOSE {} {} @ {:.2f} ({}) pnl={:.2f}",
                    pos.direction, pos.symbol, price, reason, pos.pnl_at(price))

    def update_stop(self, pos: Position, new_stop: float) -> bool:
        # Nothing to sync — there's no exchange-side order in paper mode.
        # The caller already updates pos.stop_loss locally.
        return True


class CCXTBroker:
    """Live/testnet broker. Places entry (limit), waits for a fill, then SL
    (stop-market, closePosition) and TP (limit, reduce-only) — spec 8.2.

    Protective orders are attached only after the entry fills. Placing them
    while the limit still rests left closePosition stops and reduce-only TPs
    live with no position (and sized to the intended qty, not the fill).

    Partial fills at timeout keep the filled size (remainder cancelled). If
    the stop cannot be placed after a fill, the position is flattened at once
    — cancelling a filled entry does not close contracts.

    Cancel after timeout must be confirmed terminal: a failed cancel that
    returns early left a live limit that could fill later with no stop.
    ``fetch_order`` errors keep the last known fill so a later exception
    still flattens instead of only cancelling the entry id.
    """

    _TERMINAL = frozenset({"closed", "filled", "canceled", "cancelled",
                           "expired", "rejected"})
    _CANCEL_ATTEMPTS = 5

    def __init__(self, settings: Settings,
                 sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.settings = settings
        self._sleep = sleep
        self._clock = clock
        self.last_fill: Fill | None = None
        import ccxt

        ex = ccxt.binanceusdm({
            "apiKey": settings.binance_api_key,
            "secret": settings.binance_api_secret,
            "enableRateLimit": True,
            "options": {"defaultType": "future"},
        })
        if settings.mode.value == "testnet":
            ex.set_sandbox_mode(True)
        self.ex = ex

    def open_position(self, intent: TradeIntent, qty: float, leverage: int) -> bool:
        sym = intent.symbol
        side = "buy" if intent.direction == "long" else "sell"
        close_side = "sell" if intent.direction == "long" else "buy"
        entry_id: str | None = None
        filled = 0.0
        self.last_fill = None
        try:
            self.ex.set_margin_mode("isolated", sym)
            self.ex.set_leverage(leverage, sym)
            entry = self.ex.create_order(sym, "limit", side, qty, intent.entry_price,
                                         {"timeInForce": "GTC"})
            entry_id = str(entry.get("id") or "")
            if not entry_id:
                logger.error("[{}] entry returned no id; not attaching stops",
                             self.settings.mode.value.upper())
                return False

            filled = self._await_entry(sym, entry_id)
            if filled <= 0:
                logger.info("[{}] entry at {} did not fill within {:.0f}s; cancelled",
                            self.settings.mode.value.upper(), intent.entry_price,
                            self.settings.binance_entry_timeout_s)
                return False

            fill_price = self._entry_avg_price(sym, entry_id, intent.entry_price)
            self.last_fill = Fill(price=fill_price, size=filled)

            # Stop first. A failed stop after a fill must flatten — canceling
            # the entry id does nothing once contracts are open.
            try:
                self.ex.create_order(sym, "STOP_MARKET", close_side, None, None,
                                     _close_position_stop(intent.stop_loss))
            except Exception as stop_exc:  # noqa: BLE001
                logger.critical("[{}] STOP FAILED after fill; flattening: {}",
                                self.settings.mode.value.upper(), stop_exc)
                self._flatten(sym, close_side, filled)
                self.last_fill = None
                return False

            try:
                self.ex.create_order(sym, "limit", close_side, filled,
                                     intent.take_profit_1, {"reduceOnly": True})
            except Exception as tp_exc:  # noqa: BLE001
                # Stop is live; candle loop / monitor can still take the target.
                logger.warning("[{}] target order failed; stop is in place: {}",
                               self.settings.mode.value.upper(), tp_exc)

            logger.info("[{}] orders placed for {} {} (filled {:.5f})",
                        self.settings.mode.value.upper(), intent.direction, sym, filled)
            return True
        except _EntryStillLive as live:
            # Cancel never confirmed; flatten any known fill and refuse the trade.
            filled = max(filled, live.filled)
            logger.critical("[{}] entry {} still live after cancel retries "
                            "(known fill {:.5f}); flattening and aborting",
                            self.settings.mode.value.upper(), live.order_id, filled)
            if filled > 0:
                self._flatten(sym, close_side, filled)
                self.last_fill = None
            return False
        except Exception as exc:  # noqa: BLE001
            logger.error("order placement failed: {}", exc)
            if filled > 0:
                self._flatten(sym, close_side, filled)
                self.last_fill = None
            elif entry_id:
                try:
                    self.ex.cancel_order(entry_id, sym)
                except Exception as cancel_exc:  # noqa: BLE001
                    logger.error("could not cancel resting entry {}: {}",
                                 entry_id, cancel_exc)
            return False

    def _await_entry(self, symbol: str, order_id: str) -> float:
        """Wait for a complete fill, or cancel a resting remainder after timeout.

        Returns the filled size only once the order is terminal. A partial that
        is still ``open`` at the deadline is kept: the rest is cancelled and
        the filled contracts are what we protect. ``fetch_order`` errors keep
        the last known fill so a later failure still flattens. A cancel that
        never reaches a terminal status raises :class:`_EntryStillLive`.
        """
        deadline = self._clock() + self.settings.binance_entry_timeout_s
        last_filled = 0.0
        while self._clock() < deadline:
            filled, status = self._poll_order(order_id, symbol, last_filled)
            if filled is not None:
                last_filled = filled
                if status in self._TERMINAL:
                    return filled
            self._sleep(0.5)

        return self._cancel_until_terminal(symbol, order_id, last_filled)

    def _cancel_until_terminal(self, symbol: str, order_id: str,
                               last_filled: float) -> float:
        """Cancel a resting entry and do not return until it is terminal."""
        for attempt in range(1, self._CANCEL_ATTEMPTS + 1):
            filled, status = self._poll_order(order_id, symbol, last_filled)
            if filled is not None:
                last_filled = filled
                if status in self._TERMINAL:
                    return filled
            try:
                self.ex.cancel_order(order_id, symbol)
            except Exception as cancel_exc:  # noqa: BLE001
                logger.warning("cancel after timeout failed ({} attempt {}): {}",
                               order_id, attempt, cancel_exc)
            # Re-read so a fill that raced the cancel is not dropped, and so a
            # failed cancel is not mistaken for a dead order.
            filled, status = self._poll_order(order_id, symbol, last_filled)
            if filled is not None:
                last_filled = filled
                if status in self._TERMINAL:
                    return filled
            self._sleep(0.5)

        raise _EntryStillLive(order_id, last_filled)

    def _poll_order(self, order_id: str, symbol: str,
                    last_filled: float) -> tuple[float | None, str]:
        """Read fill/status. On error keep ``last_filled`` and return None size."""
        try:
            order = self.ex.fetch_order(order_id, symbol)
        except Exception as exc:  # noqa: BLE001
            logger.warning("fetch_order during entry wait failed ({}): {}",
                           order_id, exc)
            return None, ""
        filled, status = self._filled_status(order)
        return max(filled, last_filled), status

    @staticmethod
    def _filled_status(order: dict) -> tuple[float, str]:
        return float(order.get("filled") or 0.0), str(order.get("status") or "").lower()

    def _entry_avg_price(self, symbol: str, order_id: str, fallback: float) -> float:
        try:
            order = self.ex.fetch_order(order_id, symbol)
            avg = order.get("average") or order.get("price")
            if avg:
                return float(avg)
        except Exception as exc:  # noqa: BLE001
            logger.debug("could not read fill price for {}: {}", order_id, exc)
        return fallback

    def _flatten(self, symbol: str, close_side: str, size: float) -> None:
        """Market-close ``size`` on ``symbol``. Best-effort emergency exit."""
        if size <= 0:
            return
        try:
            self.ex.create_order(symbol, "market", close_side, size, None,
                                 {"reduceOnly": True})
            logger.critical("[{}] flattened {:.5f} {} after a failed protect",
                            self.settings.mode.value.upper(), size, symbol)
        except Exception as exc:  # noqa: BLE001
            logger.critical("[{}] FLATTEN FAILED on {} size={:.5f}: {}. "
                            "Close it by hand.",
                            self.settings.mode.value.upper(), symbol, size, exc)

    def close_position(self, pos: Position, price: float, reason: str) -> None:
        side = "sell" if pos.direction == "long" else "buy"
        try:
            self.ex.create_order(pos.symbol, "market", side, pos.quantity,
                                 None, {"reduceOnly": True})
            logger.info("[{}] market close {} ({})",
                        self.settings.mode.value.upper(), pos.symbol, reason)
        except Exception as exc:  # noqa: BLE001
            logger.error("close failed: {}", exc)

    def update_stop(self, pos: Position, new_stop: float) -> bool:
        """Cancel the existing STOP_MARKET reduce-only order and replace it
        at ``new_stop`` (used for the breakeven move — spec 8.3). Without
        this, moving ``pos.stop_loss`` locally does nothing on the actual
        exchange and the original stop stays live."""
        close_side = "sell" if pos.direction == "long" else "buy"
        try:
            open_orders = self.ex.fetch_open_orders(pos.symbol)
            for o in open_orders:
                if o.get("type", "").upper() in ("STOP_MARKET", "STOP") and \
                        o.get("side") == close_side:
                    self.ex.cancel_order(o["id"], pos.symbol)
            self.ex.create_order(pos.symbol, "STOP_MARKET", close_side, None, None,
                                 _close_position_stop(new_stop))
            logger.info("[{}] stop moved to {:.2f} for {}",
                        self.settings.mode.value.upper(), new_stop, pos.symbol)
            return True
        except Exception as exc:  # noqa: BLE001
            logger.error("stop update failed — original stop may still be live "
                        "at the old price: {}", exc)
            return False


def _close_position_stop(stop_price: float) -> dict:
    """Params for a stop that closes the whole position at the mark price.

    Binance rejects ``closePosition=true`` sent together with ``reduceOnly``
    or a quantity (-1106 "parameter sent when not required"). Sending
    ``reduceOnly`` here made every stop-loss placement fail, which left each
    position with no exchange-side stop. ``closePosition`` is already
    reduce-only by definition, so nothing is lost by omitting it.
    """
    return {"stopPrice": stop_price, "closePosition": True, "workingType": "MARK_PRICE"}


def build_broker(settings: Settings) -> Broker:
    if not settings.uses_real_orders:
        return PaperBroker(settings)
    if settings.uses_hl_sdk:
        from maya.execution.hyperliquid_broker import HyperliquidSDKBroker

        return HyperliquidSDKBroker(settings)
    if settings.uses_metamask:
        # Imported lazily so sim/paper runs never need the `mm` CLI present,
        # mirroring how ccxt is only imported when actually used.
        from maya.execution.metamask_broker import MetaMaskPerpsBroker

        return MetaMaskPerpsBroker(settings)
    return CCXTBroker(settings)
