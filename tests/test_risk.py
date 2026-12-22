"""Tests for the risk layer — the most safety-critical code (spec section 7)."""
import pytest

from maya.check_connection import (
    ConnectionReport,
    _extract_balance,
    _extract_orders,
    _extract_positions,
    _extract_price,
    _extract_server_time,
    flag_undersized_live,
    run_diagnostics,
)
from maya.config import RiskLimits, RunMode, Settings, Venue, refuse_live_equity
from maya.risk.manager import RiskManager, SystemState
from maya.run import _startup_reconciliation
from maya.risk.sizing import calculate_margin_notional, calculate_position_notional, max_risk_usd
from maya.strategy.models import TradeIntent


def _settings():
    return Settings(mode=RunMode.SIM, start_equity=1000)


def test_position_sizing_caps_at_notional_limit():
    # Tiny stop distance would imply huge notional -> must be capped at the notional limit.
    notional = calculate_position_notional(1000, 0.5, entry=100, sl=99.99)
    assert notional <= 1000 * RiskLimits.POSITION_NOTIONAL_CAP_MULT


def test_position_sizing_uses_fixed_usd_risk():
    # $1000 equity: the 1% cap ($10) is tighter than the $20 ceiling.
    # 5% stop -> notional = 10 / 0.05 = 200.
    notional = calculate_position_notional(1000, RiskLimits.MAX_RISK_PER_TRADE_USD, entry=100, sl=95)
    assert abs(notional - 200) < 1e-6
    # Above $2000 the $20 ceiling is the tighter one. 5% stop, $20 risk -> $400.
    large = calculate_position_notional(3000, RiskLimits.MAX_RISK_PER_TRADE_USD, entry=100, sl=95)
    assert abs(large - 400) < 1e-6


def _intent(rr=5.0, take_profit_1=120, stop_loss=99):
    # A 1% stop. Anything much wider is unreachable at 20x: the position
    # liquidates first (see test_rejects_stop_beyond_liquidation).
    return TradeIntent("BTCUSDT", "long", "value_area_absorption",
                       entry_price=100, stop_loss=stop_loss, take_profit_1=take_profit_1,
                       take_profit_2=125, confluence_score=8, expected_rr=rr)


def test_rejects_low_roi():
    """min_roi_pct is screened on *margin*, so at 10x a 1% move to target is
    a 10% return and must still fail a 40% threshold."""
    rm = RiskManager(Settings(mode=RunMode.SIM, start_equity=1000,
                              min_roi_pct=40.0, leverage=10), 1000)
    decision = rm.screen(_intent(rr=5.0, take_profit_1=101), now_ts=0)
    assert not decision.approved
    assert "on margin" in decision.reason


def test_allows_minimum_roi():
    # 3% move x 10x = 30% on margin (29.3% after fees), clears a 25% threshold.
    rm = RiskManager(Settings(mode=RunMode.SIM, start_equity=1000,
                              min_roi_pct=25.0, leverage=10), 1000)
    decision = rm.screen(_intent(rr=5.0, take_profit_1=103, stop_loss=99.5), now_ts=0)
    assert decision.approved


def test_roi_gate_is_measured_on_margin_not_raw_price_move():
    """Regression guard for the bug that made the agent inert: comparing an
    unleveraged price move against a 40% threshold rejected every realistic
    1m scalp, because BTC does not move 40% intraday."""
    intent = _intent(rr=5.0, take_profit_1=104.64)  # ~4.64%, the scenario trade
    assert intent.expected_roi_pct < 5.0            # nowhere near 40 on its own
    assert intent.roi_on_margin_pct(20) > 90.0      # but 92.8% on margin at 20x

    rm = RiskManager(Settings(mode=RunMode.SIM, start_equity=1000,
                              min_roi_pct=40.0, leverage=10), 1000)
    assert rm.screen(intent, now_ts=0).approved


def test_same_trade_is_rejected_at_low_leverage():
    """The gate is leverage-dependent by design — the same setup that clears
    40% on margin at 20x does not at 5x."""
    intent = _intent(rr=5.0, take_profit_1=104.64)
    rm = RiskManager(Settings(mode=RunMode.SIM, start_equity=1000,
                              min_roi_pct=40.0, leverage=5), 1000)
    assert not rm.screen(intent, now_ts=0).approved


def test_margin_sizing_gives_margin_times_leverage():
    rm = RiskManager(Settings(mode=RunMode.SIM, start_equity=1000, leverage=10,
                              sizing_mode="margin", margin_per_trade_usd=20.0,
                              min_roi_pct=25.0), 1000)
    decision = rm.screen(_intent(rr=5.0, take_profit_1=103, stop_loss=99.5), now_ts=0)
    assert decision.approved
    assert decision.leverage == 10
    assert abs(decision.position_notional - 200.0) < 1e-6  # $20 x 10x


def test_margin_sizing_still_respects_the_per_trade_risk_ceiling():
    """Sizing by margin means the stop distance decides the loss, so a wide
    stop must be clamped by the per-trade ceiling (1% of equity or $20) —
    otherwise a '$20 trade' could lose far more than that."""
    # 50% stop: $20 x 20x = $400 notional would risk $200. On $1000 the 1%
    # cap ($10) is tighter than the $20 ceiling, and both must hold.
    notional = calculate_margin_notional(1000, 20.0, 20, entry=100, sl=50)
    assert notional * 0.5 <= max_risk_usd(1000) + 1e-9


def test_risk_sizing_mode_still_available():
    # $5000 so the $20 risk request is under the 1% cap ($50). The point of
    # the test is that risk mode follows the stop, not margin x leverage.
    rm = RiskManager(Settings(mode=RunMode.SIM, start_equity=5000, leverage=10,
                              sizing_mode="risk", risk_per_trade_usd=20.0,
                              min_roi_pct=25.0), 5000)
    decision = rm.screen(_intent(rr=5.0, take_profit_1=103, stop_loss=99.5), now_ts=0)
    # 0.5% stop, $20 risk -> $4000 notional: derived from the stop, not margin.
    # (A 0.5% stop so the prices really are ~5:1 after fees, as rr=5.0 claims.)
    assert decision.approved
    assert abs(decision.position_notional - 4000.0) < 1e-6


def test_leverage_above_hard_limit_is_rejected_not_clamped():
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="MAX_LEVERAGE"):
        Settings(mode=RunMode.SIM, leverage=RiskLimits.MAX_LEVERAGE + 1)


def test_rejects_when_halted():
    rm = RiskManager(_settings(), 1000)
    rm.manual_halt()
    assert rm.screen(_intent(), now_ts=0).approved is False


def test_four_percent_day_halts_on_the_daily_limit_only():
    """3% daily, 6% weekly: one 4% day is a daily halt, not a weekly one."""
    rm = RiskManager(_settings(), 1000)
    rm.check_kill_switch(0)
    rm.on_trade_closed(-40.0, 0)
    assert rm.account.state is SystemState.HALTED
    reasons = " ".join(rm.account.halt_reasons)
    assert "daily loss limit" in reasons
    assert "weekly loss limit" not in reasons


def test_live_equity_under_100_is_refused():
    live = Settings(mode=RunMode.LIVE, live_confirm="I_UNDERSTAND_THE_RISK",
                    binance_api_key="k", binance_api_secret="s", start_equity=1000)
    assert refuse_live_equity(live, 99.99)
    assert refuse_live_equity(live, 100.0) is None
    assert refuse_live_equity(live, 0.0)
    assert refuse_live_equity(live, None)  # unread balance is not a known $1000
    dry = Settings(mode=RunMode.LIVE, venue=Venue.HYPERLIQUID, perps_dry_run=True,
                   live_confirm="I_UNDERSTAND_THE_RISK", start_equity=10)
    assert refuse_live_equity(dry, 0.0) is None  # MetaMask broker never submits
    sdk = Settings(mode=RunMode.LIVE, venue=Venue.HYPERLIQUID, hl_broker="sdk",
                   perps_dry_run=True, live_confirm="I_UNDERSTAND_THE_RISK",
                   start_equity=10)
    assert refuse_live_equity(sdk, 50.0)  # the SDK ignores the dry-run flag
    assert refuse_live_equity(Settings(mode=RunMode.TESTNET, start_equity=10), 10.0) is None
    assert refuse_live_equity(Settings(mode=RunMode.SIM, start_equity=10), 10.0) is None

    report = ConnectionReport(ok=True, mode="live", symbol="BTCUSDT", usdt_balance=50.0)
    flag_undersized_live(report, live)
    assert not report.ok and "under $100" in report.errors[0]

    missing = ConnectionReport(ok=True, mode="live", symbol="BTCUSDT")
    flag_undersized_live(missing, live)
    assert not missing.ok and "could not be read" in missing.errors[0]

    exactly = ConnectionReport(ok=True, mode="live", symbol="BTCUSDT", usdt_balance=100.0)
    flag_undersized_live(exactly, live)
    assert exactly.ok and not exactly.errors


def test_live_start_refuses_a_reported_balance_under_100(monkeypatch):
    def fake(_settings):
        return ConnectionReport(ok=True, mode="live", symbol="BTCUSDT", usdt_balance=80.0)

    monkeypatch.setattr("maya.check_connection.run_diagnostics", fake)
    settings = Settings(mode=RunMode.LIVE, live_confirm="I_UNDERSTAND_THE_RISK",
                        binance_api_key="k", binance_api_secret="s", start_equity=1000)
    with pytest.raises(SystemExit) as exc:
        _startup_reconciliation(settings)
    assert exc.value.code == 2


def test_live_start_does_not_invent_equity_when_the_balance_is_missing(monkeypatch):
    """A Binance response with no USDT row used to seed MAYA_START_EQUITY."""
    def fake(_settings):
        return ConnectionReport(ok=True, mode="live", symbol="BTCUSDT", usdt_balance=None)

    monkeypatch.setattr("maya.check_connection.run_diagnostics", fake)
    settings = Settings(mode=RunMode.LIVE, live_confirm="I_UNDERSTAND_THE_RISK",
                        binance_api_key="k", binance_api_secret="s", start_equity=1000)
    with pytest.raises(SystemExit) as exc:
        _startup_reconciliation(settings)
    assert exc.value.code == 2


def test_two_exact_daily_loss_days_do_not_trip_the_week():
    """Each day is measured from that day's open, so 3% then 3% is ~5.9%
    on the week, under the 6% weekly limit."""
    rm = RiskManager(_settings(), 1000)
    rm.check_kill_switch(0)
    rm.on_trade_closed(-30.0, 0)
    assert rm.account.state is SystemState.HALTED
    rm.check_kill_switch(86_400_000)
    assert rm.account.state is SystemState.RUNNING
    rm.on_trade_closed(-970 * 0.03, 86_400_000)
    reasons = " ".join(rm.account.halt_reasons)
    assert "daily loss limit" in reasons
    assert "weekly loss limit" not in reasons


def test_daily_loss_limit_triggers_halt():
    rm = RiskManager(_settings(), 1000)
    rm.account.equity = 1000 * (1 - 0.11)  # -11% clears both the 3% daily and 6% weekly limits
    rm.check_kill_switch(now_ts=0)
    assert rm.account.state is SystemState.HALTED


def test_max_one_position():
    rm = RiskManager(_settings(), 1000)
    rm.on_trade_opened()
    assert rm.screen(_intent(), now_ts=0).approved is False


def test_connection_extractors_handle_sdk_models():
    class FakeResponse:
        def __init__(self, payload):
            self._payload = payload

        def data(self):
            return self._payload

    class FakeModel:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)

    server_time = FakeResponse({"serverTime": 1234})
    assert _extract_server_time(server_time) == 1234

    ticker = FakeResponse({"price": "99.5"})
    assert _extract_price(ticker) == 99.5

    balance = [FakeModel(asset="USDT", balance="10", withdrawAvailable="5")]
    b, a = _extract_balance(balance)
    assert b == 10.0
    assert a == 5.0

    positions = [FakeModel(symbol="BTCUSDT", positionAmt="1", positionSide="LONG")]
    extracted_positions = _extract_positions(positions)
    assert extracted_positions[0]["contracts"] == 1.0

    orders = [FakeModel(orderId=1, type="LIMIT", side="BUY")]
    extracted_orders = _extract_orders(orders)
    assert extracted_orders[0]["id"] == 1


def test_run_diagnostics_uses_supported_binance_methods(monkeypatch):
    class FakeExchange:
        def __init__(self):
            self.rest_api = self

        def check_server_time(self):
            return {"serverTime": 1_700_000_000_000}

        def symbol_price_ticker(self, symbol):
            return {"symbol": symbol, "price": "100.0"}

        def futures_account_balance_v3(self):
            return [{"asset": "USDT", "balance": "100", "withdrawAvailable": "100"}]

        def futures_account_configuration(self):
            return {"dualSidePosition": False}

        def position_information_v3(self, symbol):
            return [{"symbol": symbol, "positionAmt": "1", "positionSide": "LONG"}]

        def current_all_open_orders(self, symbol):
            return [{"orderId": 1, "type": "LIMIT", "side": "BUY"}]

    monkeypatch.setattr("maya.check_connection._build_exchange", lambda settings: FakeExchange())
    monkeypatch.setenv("BINANCE_API_KEY", "key")
    monkeypatch.setenv("BINANCE_API_SECRET", "secret")

    report = run_diagnostics(Settings(mode=RunMode.TESTNET, start_equity=1000))

    assert report.last_price == 100.0
    assert report.open_positions[0]["contracts"] == 1.0
    assert report.open_orders[0]["id"] == 1


# -- periodic limit rollover ------------------------------------------------ #
# Regression: trades_today was only ever incremented and day/week_start_equity
# were only ever set at construction, which silently turned three *periodic*
# limits into lifetime ones — MAX_TRADES_PER_DAY became a cap of 5 trades for
# the life of the process, and the "daily"/"weekly" loss limits measured
# drawdown from session start forever.
_DAY = 86_400_000


def _spend_daily_trade_budget(rm, ts=0):
    for _ in range(RiskLimits.MAX_TRADES_PER_DAY):
        assert rm.screen(_intent(), ts).approved
        rm.on_trade_opened()
        rm.on_trade_closed(+1.0, ts)  # a win: no cooldown, no consecutive losses


def test_daily_trade_cap_resets_on_the_next_day():
    rm = RiskManager(_settings(), equity=1000)
    _spend_daily_trade_budget(rm)
    assert not rm.screen(_intent(), 0).approved  # budget spent today

    assert rm.screen(_intent(), _DAY).approved
    assert rm.account.trades_today == 0


def test_daily_trade_cap_is_not_a_lifetime_cap():
    """A month later the agent must still be allowed to trade."""
    rm = RiskManager(_settings(), equity=1000)
    _spend_daily_trade_budget(rm)
    assert rm.screen(_intent(), 30 * _DAY).approved


def test_day_start_equity_rolls_so_daily_loss_limit_is_daily():
    rm = RiskManager(_settings(), equity=1000)
    rm.on_trade_opened()
    rm.on_trade_closed(-25.0, 0)          # -2.5%: under the 3% daily limit
    assert rm.account.state is not SystemState.HALTED

    rm.check_kill_switch(_DAY)             # new day -> today's baseline is 975
    assert rm.account.day_start_equity == 975.0
    rm.on_trade_opened()
    rm.on_trade_closed(-25.0, _DAY)        # another -2.56% *of the new day*
    # Cumulative drawdown is now 5% from session start, but only ~2.6% today,
    # so a *daily* limit must not have fired.
    assert rm.account.state is not SystemState.HALTED


def test_period_anchor_does_not_reset_counters_restored_from_journal():
    """The first roll must anchor the period, not wipe restored state — and
    epoch day 0 is a legitimate anchor, not a 'never anchored' sentinel."""
    rm = RiskManager(_settings(), equity=1000)
    rm.account.trades_today = 3
    rm.check_kill_switch(0)
    assert rm.account.trades_today == 3


def test_rollover_does_not_resume_a_manually_halted_system():
    """A manual halt describes a condition a calendar change does not repair,
    so it must survive the rollover that clears a daily-loss halt."""
    rm = RiskManager(_settings(), equity=1000)
    rm.manual_halt()
    rm.check_kill_switch(_DAY)
    assert rm.account.state is SystemState.HALTED
    assert not rm.screen(_intent(), _DAY).approved


def test_daily_loss_halt_lifts_on_the_next_day():
    """A 'daily' limit that halts forever is a one-shot kill switch wearing
    the wrong name."""
    rm = RiskManager(_settings(), equity=1000)
    rm.check_kill_switch(0)                 # anchor the period
    # -10.8% on the day also exceeds the 6% weekly limit if the week started
    # at the same equity, and a weekly halt would not lift tomorrow. The day
    # starts at 1200 against a week that started at 1000, so only the daily
    # limit fires.
    rm.account.equity = rm.account.day_start_equity = 1200.0
    rm.on_trade_opened()
    rm.on_trade_closed(-130.0, 0)           # -10.8% on the day, week still +7%
    assert rm.account.state is SystemState.HALTED

    rm.check_kill_switch(_DAY)
    assert rm.account.state is SystemState.RUNNING
    assert rm.screen(_intent(), _DAY).approved


def test_runners_keep_going_through_a_halt_that_lifts_by_itself():
    """Regression: both runners exited on ANY halt, so the process was gone
    before the next day could lift a daily-loss halt: the 'daily' limit was
    a permanent shutdown in practice. Only halts a person must clear stop
    the loop."""
    from maya.execution.engine import ExecutionEngine
    from maya.scan_run import should_stop

    execution = ExecutionEngine(_settings())
    rm = RiskManager(_settings(), equity=1000)
    rm.check_kill_switch(0)
    rm.account.equity = rm.account.day_start_equity = 1200.0
    rm.on_trade_opened()
    rm.on_trade_closed(-130.0, 0)                       # daily-loss halt
    assert rm.halt_lifts_by_itself and not should_stop(rm, execution)
    rm.check_kill_switch(_DAY)                          # the loop is still there to see this
    assert rm.account.state is SystemState.RUNNING and not rm.halt_lifts_by_itself

    rm.manual_halt()                                    # a person must clear this one
    assert not rm.halt_lifts_by_itself and should_stop(rm, execution)


def test_equity_floor_halt_survives_the_day_rollover():
    """Below the floor is not a condition tomorrow fixes."""
    rm = RiskManager(_settings(), equity=1000)
    rm.check_kill_switch(0)
    rm.account.equity = RiskLimits.EQUITY_FLOOR_USDT - 1
    rm.check_kill_switch(0)
    assert rm.account.state is SystemState.HALTED
    rm.check_kill_switch(_DAY)
    assert rm.account.state is SystemState.HALTED


def test_a_system_halted_twice_stays_halted_after_one_period_clears():
    rm = RiskManager(_settings(), equity=1000)
    rm.check_kill_switch(0)
    rm.manual_halt()
    rm.account.equity = rm.account.day_start_equity = 1200.0
    rm.on_trade_opened()
    rm.on_trade_closed(-130.0, 0)           # daily halt on top of the manual one
    rm.check_kill_switch(_DAY)              # clears only the daily one
    assert rm.account.state is SystemState.HALTED


def test_rejects_stop_beyond_liquidation():
    """At 10x an isolated position liquidates after roughly an 8.75% adverse
    move (10% initial margin less 1.25% maintenance), and the stop must sit
    inside 80% of that, so 7%. An 8% stop is too close to liquidation: the
    venue could liquidate first and keep the whole margin."""
    rm = RiskManager(Settings(mode=RunMode.SIM, start_equity=1000,
                              min_roi_pct=10.0, leverage=10), 1000)
    decision = rm.screen(_intent(rr=5.0, take_profit_1=140, stop_loss=92), now_ts=0)
    assert not decision.approved
    assert "liquidation" in decision.reason


def test_same_wide_stop_is_fine_at_lower_leverage():
    # At 5x liquidation is ~18.75% away, so a 5% stop is well inside it.
    rm = RiskManager(Settings(mode=RunMode.SIM, start_equity=1000,
                              min_roi_pct=10.0, leverage=5), 1000)
    assert rm.screen(_intent(rr=5.0, take_profit_1=125, stop_loss=95), now_ts=0).approved


def test_liquidation_distance_estimate():
    from maya.risk.sizing import liquidation_distance_frac

    assert liquidation_distance_frac(20, 0.0125) == pytest.approx(0.0375)
    assert liquidation_distance_frac(1, 0.0125) == pytest.approx(0.9875)


# -- fee-aware gate ---------------------------------------------------------- #
def _fee_rm(**kw):
    from maya.config import Venue

    return RiskManager(Settings(mode=RunMode.SIM, venue=Venue.HYPERLIQUID, start_equity=1000,
                                leverage=10, min_roi_pct=10.0, **kw), 1000)


def test_fee_gate_rejects_a_scalp_that_only_pays_the_fees():
    """The classic 1m scalp: 0.3% stop, 0.5% target. Gross it is 1.7:1; after
    Hyperliquid + MetaMask's builder fee (0.26% round trip) the win is 0.24%
    and the loss 0.56% — it needs a 70% win rate just to break even."""
    rm = _fee_rm()
    intent = TradeIntent("BTCUSDT", "long", "value_area_absorption", entry_price=100,
                         stop_loss=99.7, take_profit_1=100.5, take_profit_2=101,
                         confluence_score=8, expected_rr=5.0)
    decision = rm.screen(intent, now_ts=0)
    assert not decision.approved
    assert "fees" in decision.reason


def test_fee_gate_passes_a_trade_with_room_for_the_round_trip():
    rm = _fee_rm()
    intent = TradeIntent("BTCUSDT", "long", "value_area_absorption", entry_price=100,
                         stop_loss=99.5, take_profit_1=103, take_profit_2=104,
                         confluence_score=8, expected_rr=6.0)
    assert rm.screen(intent, now_ts=0).approved


def test_fee_gate_uses_the_calibrated_builder_fee():
    """With MetaMask's real builder fee below the cap, a marginal trade can
    pass that the conservative default would refuse."""
    intent = TradeIntent("BTCUSDT", "long", "value_area_absorption", entry_price=100,
                         stop_loss=99.6, take_profit_1=101.6, take_profit_2=102,
                         confluence_score=8, expected_rr=4.0)
    assert not _fee_rm().screen(intent, now_ts=0).approved
    assert _fee_rm(builder_fee_bps=0.0).screen(intent, now_ts=0).approved


def test_roi_gate_is_net_of_fees():
    # 0.6% move x 20 = 12% gross on margin, but only 6.8% after a 0.26% round trip.
    rm = _fee_rm(max_fee_share=1.0, min_net_rr=0.0)
    intent = TradeIntent("BTCUSDT", "long", "value_area_absorption", entry_price=100,
                         stop_loss=99.9, take_profit_1=100.6, take_profit_2=101,
                         confluence_score=8, expected_rr=6.0)
    decision = rm.screen(intent, now_ts=0)
    assert not decision.approved and "after fees" in decision.reason


def test_blank_fee_settings_mean_use_the_default():
    s = Settings(fee_maker_bps="", builder_fee_bps="  ", fee_rate="")
    assert s.fee_maker_bps is None and s.builder_fee_bps is None and s.fee_rate is None


# -- cooldown is a timed penalty, not a permanent one ------------------------- #
def _cooldown_rm():
    rm = RiskManager(Settings(mode=RunMode.SIM, start_equity=1000, min_roi_pct=10.0), 1000)
    rm.roll_periods(0)
    for _ in range(RiskLimits.MAX_CONSECUTIVE_LOSSES):
        rm.on_trade_opened()
        rm.on_trade_closed(-5, 0)
    assert rm.account.state is SystemState.COOLDOWN
    return rm


def test_serving_the_cooldown_resets_the_loss_streak():
    rm = _cooldown_rm()
    after = rm.account.cooldown_until_ts + 1
    assert rm.screen(_intent(rr=5.0, take_profit_1=103, stop_loss=99.5), after).approved
    assert rm.account.consecutive_losses == 0


def test_one_loss_after_a_served_cooldown_does_not_retrigger_it():
    rm = _cooldown_rm()
    after = rm.account.cooldown_until_ts + 1
    rm.screen(_intent(rr=5.0, take_profit_1=103, stop_loss=99.5), after)
    rm.on_trade_opened()
    rm.on_trade_closed(-5, after + 1)
    assert rm.account.state is SystemState.RUNNING


def test_cooldown_still_blocks_until_it_expires():
    rm = _cooldown_rm()
    decision = rm.screen(_intent(rr=5.0, take_profit_1=103, stop_loss=99.5),
                         rm.account.cooldown_until_ts - 1)
    assert not decision.approved and decision.reason == "in cooldown"


def test_missing_binance_sdk_is_named_not_blamed_on_ccxt(monkeypatch):
    def missing(settings):
        raise ModuleNotFoundError("No module named 'x'",
                                  name="binance_sdk_derivatives_trading_usds_futures")

    monkeypatch.setattr("maya.check_connection._build_exchange", missing)
    report = run_diagnostics(Settings(mode=RunMode.PAPER))
    assert not report.ok
    assert "binance-sdk-derivatives-trading-usds-futures" in report.errors[0]
    assert "ccxt" not in report.errors[0]
