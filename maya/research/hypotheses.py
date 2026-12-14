"""Catalogue of pre-declared hypotheses.

Each entry is one fixed configuration. To try a different parameter, register
a new id; editing an entry after seeing its result is tuning, and the registry
row for the old result stays either way.
"""
from __future__ import annotations

from maya.data.models import Candle
from maya.research import alt_edges as _alt
from maya.research import daily_edges as _daily
from maya.research.costs import Sample, SampleList
from maya.research.harness import Hypothesis
from maya.signals.indicators import delta_for


def forward_return(candles: list[Candle], i: int, horizon: int) -> float | None:
    """Close-to-close return from bar ``i`` to ``i + horizon``, or None.

    Entry is at the close of bar ``i``, the first moment a signal computed
    from that bar is known.
    """
    j = i + horizon
    if j >= len(candles) or candles[i].close <= 0:
        return None
    return candles[j].close / candles[i].close - 1.0


def _cvd_follow(data: dict[str, list[Candle]]) -> list[Sample]:
    """Trade with the bar's delta and hold one bar. This is the reading the
    legacy setups assume; the README measured it wrong-signed, so it is here
    as the reference a new idea has to beat, not as a candidate."""
    out: list[Sample] = []
    for candles in data.values():
        for i, c in enumerate(candles):
            d = delta_for(c)
            fwd = forward_return(candles, i, 1)
            if fwd is None or d == 0:
                continue
            out.append(Sample(c.timestamp, fwd if d > 0 else -fwd))
    return out


CATALOG: dict[str, Hypothesis] = {}


def register(hyp: Hypothesis) -> Hypothesis:
    if hyp.id in CATALOG:
        raise ValueError(f"hypothesis id {hyp.id!r} is already declared")
    CATALOG[hyp.id] = hyp
    return hyp


register(Hypothesis(
    id="cvd_follow_baseline",
    description="Reference: trade in the direction of each bar's delta, hold one bar, taker costs.",
    generate=_cvd_follow,
))


def _cvd_fade(data: dict[str, list[Candle]], min_share: float = 0.0,
              horizon: int = 1) -> list[Sample]:
    """Fade the bar's delta (mean-reversion reading) and hold ``horizon`` bars."""
    out: list[Sample] = []
    for candles in data.values():
        for i, c in enumerate(candles):
            d = delta_for(c)
            fwd = forward_return(candles, i, horizon)
            if fwd is None or d == 0:
                continue
            if c.volume and abs(d) / c.volume < min_share:
                continue
            # Positive delta -> short (negative of forward); negative delta -> long.
            out.append(Sample(c.timestamp, -fwd if d > 0 else fwd))
    return out


register(Hypothesis(
    id="cvd_reversion_baseline",
    description="Fade each bar's delta, hold one bar, taker costs. The measured reading.",
    generate=lambda data: _cvd_fade(data),
))

register(Hypothesis(
    id="cvd_reversion_strong",
    description="Fade bars where |delta|/volume >= 0.15, hold one bar, taker costs.",
    generate=lambda data: _cvd_fade(data, min_share=0.15),
))

register(Hypothesis(
    id="cvd_reversion_strong_maker",
    description="Fade |delta|/volume >= 0.15, hold one bar, maker costs (60% fill).",
    generate=lambda data: _cvd_fade(data, min_share=0.15),
    cost="maker",
))

register(Hypothesis(
    id="cvd_reversion_strong_hold4_maker",
    description="Fade |delta|/volume >= 0.15, hold four 15m bars, maker costs (60% fill). "
                "Fixed before running: longer hold to give a ~1bp/bar effect room vs 4bp RT.",
    generate=lambda data: _cvd_fade(data, min_share=0.15, horizon=4),
    cost="maker",
))

register(Hypothesis(
    id="cvd_reversion_strong_hold16_maker",
    description="Fade |delta|/volume >= 0.15, hold sixteen 15m bars (~4h), maker costs. "
                "Fixed before running: need ~4bp gross to clear maker RT.",
    generate=lambda data: _cvd_fade(data, min_share=0.15, horizon=16),
    cost="maker",
))

register(Hypothesis(
    id="cvd_reversion_extreme_hold4_maker",
    description="Fade only |delta|/volume >= 0.40 (extreme imbalance), hold 4 bars, maker.",
    generate=lambda data: _cvd_fade(data, min_share=0.40, horizon=4),
    cost="maker",
))

register(Hypothesis(
    id="cvd_reversion_strong_1h_maker",
    description="Fade |delta|/volume >= 0.15 on 1h bars, hold one bar, maker costs. "
                "Larger bars may move more than 15m per signal.",
    generate=lambda data: _cvd_fade(data, min_share=0.15, horizon=1),
    cost="maker",
    timeframe="1h",
))

register(Hypothesis(
    id="cvd_reversion_strong_1h_hold4_maker",
    description="Fade |delta|/volume >= 0.15 on 1h bars, hold four hours, maker costs.",
    generate=lambda data: _cvd_fade(data, min_share=0.15, horizon=4),
    cost="maker",
    timeframe="1h",
))


# -- pipeline hypotheses ----------------------------------------------------- #
def pipeline_samples(data: dict[str, list[Candle]], timeframe: str = "1m",
                     **overrides) -> list[Sample]:
    """Run the real graph over ``data`` and return its trades as samples.

    This is the backtester's own loop (same nodes, same risk layer), so a
    hypothesis about the pipeline tests the pipeline. Gross return is taken
    per trade from the journal, before fees; the harness charges its own cost
    model so every hypothesis is costed the same way.

    The lessons veto is switched off: it depends on the order trades happen
    in, which would make one hypothesis's result depend on its own history.
    """
    import os
    import sqlite3
    import tempfile

    from maya.backtest.runner import run_backtest
    from maya.config import get_settings

    base = get_settings()
    out = SampleList()
    for symbol, candles in data.items():
        settings = base.model_copy(update={
            "symbol": symbol, "timeframe": timeframe, "mode": base.mode.SIM,
            "llm_enabled": False, "lessons_veto_enabled": False, **overrides})
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            metrics = run_backtest(settings, iter(candles), journal_path=path,
                                   progress_every=0)
            conn = sqlite3.connect(path)
            rows = conn.execute(
                "SELECT timestamp_entry, pnl_usdt, fees_usdt, position_size, entry_price "
                "FROM trades").fetchall()
            conn.close()
        finally:
            os.unlink(path)
        for ts, pnl, fees, size, entry in rows:
            notional = (size or 0.0) * (entry or 0.0)
            if notional > 0:
                out.append(Sample(int(ts), (pnl + (fees or 0.0)) / notional))
        if metrics.maker:
            m = metrics.maker
            out.notes.append(
                f"{symbol} post-only: {m['placed']} placed, {m['filled']} filled, "
                f"{m['missed']} missed (missed share {m['missed_share']}); forward "
                f"{m['filled_forward_bps']} bps filled vs {m['missed_forward_bps']} bps "
                f"missed, adverse selection {m['adverse_selection_bps']} bps")
    return out


register(Hypothesis(
    id="baseline_1m_setups",
    description="Reference: the existing 1m setups as shipped, no multi-timeframe filter.",
    generate=lambda data: pipeline_samples(data),
    timeframe="1m",
))

register(Hypothesis(
    id="mtf_bias_filter",
    description="Existing 1m setups, taken only in the direction of the 15m bias "
                "(session VWAP side plus swing structure).",
    generate=lambda data: pipeline_samples(data, mtf_bias_filter_enabled=True),
    timeframe="1m",
))

register(Hypothesis(
    id="mtf_15s_trigger",
    description="15m bias, 1m setup and a 15s order-flow trigger together.",
    generate=lambda data: pipeline_samples(
        data, mtf_bias_filter_enabled=True, mtf_15s_trigger_enabled=True),
    timeframe="1m",
    blocked="needs trade-level (aggTrade) history; the kline cache has no ticks, "
            "and 15s bars are not faked from 1m candles",
))


register(Hypothesis(
    id="cvd_flip",
    description="Legacy momentum CVD confirmation (delta with the trade) on sweep/"
                "compression only — negative control now that defaults are mean-reverting.",
    generate=lambda data: pipeline_samples(
        data, timeframe="15m", cvd_flip_setups_enabled=True,
        setups_only="liquidity_sweep_choch_cvd_flip,compression_breakout_cvd_flip"),
    timeframe="15m",
))


register(Hypothesis(
    id="maker_cvd_reversion",
    description="Default mean-reverting CVD sweep/compression with simulated post-only "
                "entries (60% fill when price trades through, one-candle wait), maker costs.",
    generate=lambda data: pipeline_samples(
        data, timeframe="15m",
        setups_only="liquidity_sweep_choch,compression_breakout",
        paper_entry_mode="post_only", compression_breakout_enabled=True),
    cost="maker_filled",
    timeframe="15m",
))

register(Hypothesis(
    id="mean_revert_setups_15m",
    description="Mean-reverting CVD liquidity sweep + compression on 15m, immediate "
                "fill, taker costs. Isolates the sign fix in the real graph.",
    generate=lambda data: pipeline_samples(
        data, timeframe="15m",
        setups_only="liquidity_sweep_choch,compression_breakout",
        compression_breakout_enabled=True),
    timeframe="15m",
))


# -- Kronos ------------------------------------------------------------------ #
# One configuration, fixed before any result: Kronos-small, 256 bars in,
# 4 bars out, 3 samples at T=1.0 / top_p=0.9, one decision every 16 bars
# (non-overlapping 4-bar holds, spaced so 24 months stays feasible on CPU),
# 5 bps margin on top of the taker round trip.
KRONOS_STRIDE = 16


def kronos_samples(data: dict[str, list[Candle]], forecaster_for=None) -> list[Sample]:
    """Trade the Kronos signal directly and hold for the forecast horizon."""
    from maya.config import get_settings
    from maya.research.costs import TAKER
    from maya.signals.kronos_signal import ForecastCache, KronosForecaster

    settings = get_settings()
    cache = ForecastCache(settings.kronos_cache_path) if forecaster_for is None else None
    out: list[Sample] = []
    for symbol, candles in data.items():
        if len(candles) < 2:
            continue
        bar_ms = candles[1].timestamp - candles[0].timestamp
        fc = forecaster_for(symbol, bar_ms) if forecaster_for else KronosForecaster(
            symbol, bar_ms, TAKER.round_trip_bps / 10_000, repo_path=settings.kronos_repo_path,
            lookback=256, pred_len=4, samples=3, temperature=1.0, top_p=0.9, margin_bps=5.0,
            cache=cache, device=settings.kronos_device or None)
        for i in range(fc.lookback - 1, len(candles) - fc.pred_len, KRONOS_STRIDE):
            sig = fc.signal(candles[: i + 1])
            if sig is None or sig.direction is None:
                continue
            fwd = forward_return(candles, i, fc.pred_len)
            if fwd is not None:
                out.append(Sample(candles[i].timestamp, fwd if sig.direction == "long" else -fwd))
    return out


def _kronos_precheck() -> str:
    from maya.config import get_settings
    from maya.signals.kronos_signal import unavailable_reason
    return unavailable_reason(get_settings().kronos_repo_path)


register(Hypothesis(
    id="kronos_small_15m",
    description="Kronos-small forecast 4 bars ahead on 15m; trade when the forecast "
                "clears taker round trip plus 5 bps; hold 4 bars.",
    generate=kronos_samples,
    timeframe="15m",
    precheck=_kronos_precheck,
))


register(Hypothesis(
    id="trail_1r_after_2r",
    description="The 1m setups with a stop that trails 1R behind the best price once a "
                "close is 2R in profit, against baseline_1m_setups (lock only).",
    generate=lambda data: pipeline_samples(
        data, profit_trail_mode="r", profit_trail_r=1.0, profit_trail_start_r=2.0),
    timeframe="1m",
))


# -- Alternative edges (non-CVD): fixed a priori from crypto mom / breakout ----- #
# Lookbacks and holds chosen before any result. Non-overlapping samples.

register(Hypothesis(
    id="ts_mom_sma48_1h_hold24_taker",
    description="Time-series momentum: long above SMA(48) on 1h, short below; "
                "hold 24h non-overlapping; taker costs. Classic crypto TS mom.",
    generate=lambda data: _alt.ts_mom_sma(data, lookback=48, hold=24),
    timeframe="1h",
))

register(Hypothesis(
    id="ts_mom_sma168_1h_hold24_taker",
    description="Time-series momentum: long above SMA(168) (~1w) on 1h, short below; "
                "hold 24h non-overlapping; taker costs.",
    generate=lambda data: _alt.ts_mom_sma(data, lookback=168, hold=24),
    timeframe="1h",
))

register(Hypothesis(
    id="ts_mom_ret168_1h_hold24_taker",
    description="Sign of past 168h return on 1h bars; hold 24h non-overlapping; taker.",
    generate=lambda data: _alt.ts_mom_past_return(data, lookback=168, hold=24),
    timeframe="1h",
))

register(Hypothesis(
    id="donchian_breakout_48_1h_hold24_taker",
    description="Donchian 48-bar breakout on 1h (channel excludes current bar); "
                "hold 24h non-overlapping; taker costs.",
    generate=lambda data: _alt.donchian_breakout(data, channel=48, hold=24),
    timeframe="1h",
))

register(Hypothesis(
    id="xs_mom_ret24_1h_hold24_taker",
    description="Cross-sectional: long strongest / short weakest of BTC-ETH-SOL by "
                "24h return; hold 24h; taker. Equal-weight two-leg return.",
    generate=lambda data: _alt.cross_sectional_mom(data, lookback=24, hold=24),
    timeframe="1h",
))

register(Hypothesis(
    id="atr_compress_breakout_1h_hold12_maker",
    description="20-bar Donchian breakout only when ATR(14)/close is at a 20-bar low; "
                "hold 12h; maker costs (60% fill).",
    generate=lambda data: _alt.atr_compress_breakout(
        data, atr_len=14, compress_lookback=20, hold=12),
    cost="maker",
    timeframe="1h",
))

register(Hypothesis(
    id="funding_carry_8h_maker",
    description="Fade funding payers every settlement (|rate|>=0), hold 8h; gross "
                "includes funding received; maker costs. Mainstream funding is small.",
    generate=lambda data: _alt.funding_carry(data, min_abs_rate=0.0, hold_bars=8),
    cost="maker",
    timeframe="1h",
))

register(Hypothesis(
    id="funding_extreme_carry_8h_maker",
    description="Fade funding only when |rate|>=1e-4 (above typical cap noise); "
                "hold 8h; funding included in gross; maker costs.",
    generate=lambda data: _alt.funding_carry(data, min_abs_rate=1e-4, hold_bars=8),
    cost="maker",
    timeframe="1h",
))

register(Hypothesis(
    id="atr_compress_breakout_15m_hold48_maker",
    description="Same ATR-compression Donchian rule on 15m bars (hold 48 bars = 12h); "
                "maker costs. Denser bars for more compress events — companion to the 1h id.",
    generate=lambda data: _alt.atr_compress_breakout(
        data, atr_len=14, compress_lookback=20, hold=48),
    cost="maker",
    timeframe="15m",
))

register(Hypothesis(
    id="ts_mom_ret720_1h_hold168_taker",
    description="Monthly-horizon TS momentum: sign of past 720h (~30d) return, hold 168h "
                "(~7d), taker. Scaled from published crypto/equity momentum horizons.",
    generate=lambda data: _alt.ts_mom_past_return(data, lookback=720, hold=168),
    timeframe="1h",
))

register(Hypothesis(
    id="fade_donchian_48_1h_hold24_taker",
    description="Mean-revert Donchian 48: fade closes beyond the prior 48-bar channel; "
                "hold 24h; taker. Opposite premise to donchian_breakout_48.",
    generate=lambda data: _alt.donchian_fade(data, channel=48, hold=24),
    timeframe="1h",
))

register(Hypothesis(
    id="ts_mom_ret720_1h_hold168_maker",
    description="Same monthly TS mom (720h lookback, 168h hold) with maker costs. "
                "Cost-variant of ts_mom_ret720_1h_hold168_taker.",
    generate=lambda data: _alt.ts_mom_past_return(data, lookback=720, hold=168),
    cost="maker",
    timeframe="1h",
))

register(Hypothesis(
    id="ts_mom_funding_align_720_168_maker",
    description="Monthly TS mom only when funding rate sign agrees with the side; "
                "maker costs. Filter companion to ts_mom_ret720_1h_hold168_taker.",
    generate=lambda data: _alt.ts_mom_with_funding(
        data, lookback=720, hold=168, min_abs_rate=0.0),
    cost="maker",
    timeframe="1h",
))


# -- Hyperliquid venue (OHLCV from api.hyperliquid.xyz; HL fee presets) ------- #
# Run with: python -m maya.research run <id> --source hyperliquid

register(Hypothesis(
    id="hl_ts_mom_ret168_1h_hold24_sdk",
    description="HL 1h: sign of past 168h return, hold 24h; Hyperliquid SDK fees "
                "(~6bps RT, no builder). Measured on HL candles.",
    generate=lambda data: _alt.ts_mom_past_return(data, lookback=168, hold=24),
    cost="hl_sdk",
    timeframe="1h",
    required_source="hyperliquid",
))

register(Hypothesis(
    id="hl_ts_mom_sma48_1h_hold24_sdk",
    description="HL 1h: SMA(48) TS mom, hold 24h; Hyperliquid SDK fees (~6bps RT).",
    generate=lambda data: _alt.ts_mom_sma(data, lookback=48, hold=24),
    cost="hl_sdk",
    timeframe="1h",
    required_source="hyperliquid",
))

register(Hypothesis(
    id="hl_ts_mom_ret720_1h_hold168_sdk",
    description="HL 1h: monthly TS mom (720/168) with Hyperliquid SDK fees. "
                "Short HL history may starve trade count vs the Binance window.",
    generate=lambda data: _alt.ts_mom_past_return(data, lookback=720, hold=168),
    cost="hl_sdk",
    timeframe="1h",
    required_source="hyperliquid",
))

register(Hypothesis(
    id="hl_funding_carry_8h_sdk",
    description="HL funding carry (fade payers; non-overlapping 8h holds; accrue "
                "settlements after entry); SDK fees.",
    generate=lambda data: _alt.funding_carry(data, min_abs_rate=0.0, hold_bars=8),
    cost="hl_sdk",
    timeframe="1h",
    required_source="hyperliquid",
))

register(Hypothesis(
    id="hl_donchian_breakout_48_1h_hold24_sdk",
    description="HL Donchian 48 breakout, hold 24h; Hyperliquid SDK fees.",
    generate=lambda data: _alt.donchian_breakout(data, channel=48, hold=24),
    cost="hl_sdk",
    timeframe="1h",
    required_source="hyperliquid",
))

register(Hypothesis(
    id="hl_ts_mom_ret168_1h_hold24_mm",
    description="Same as hl_ts_mom_ret168_1h_hold24_sdk but MetaMask builder path "
                "(~26bps RT at the 10bps builder cap).",
    generate=lambda data: _alt.ts_mom_past_return(data, lookback=168, hold=24),
    cost="hl_mm",
    timeframe="1h",
    required_source="hyperliquid",
))


# -- Daily / weekly (literature: Treo, Robot Wealth; Binance perp panel) ------ #

register(Hypothesis(
    id="xs_funding_rank_weekly_taker",
    description="Weekly cross-sectional funding rank: long 10 lowest-funding / short 10 "
                "highest among liquid Binance perps (bottom 20% by 30d $ volume dropped); "
                "hold 7d; include funding PnL; taker.",
    generate=lambda data: _daily.xs_funding_rank_weekly(data, top_n=10, hold_days=7),
    timeframe="1d",
    required_source="robotwealth",
))

register(Hypothesis(
    id="btc_trend_mom_daily_taker",
    description="Long BTC only when close>SMA(100) and 10d mom>0; hold 5d; funding "
                "included; flat otherwise. Treo-style market filter on one coin.",
    generate=lambda data: _daily.btc_trend_mom_daily(data, sma_len=100, mom_len=10, hold=5),
    timeframe="1d",
    required_source="robotwealth",
))

register(Hypothesis(
    id="breakout_20d_daily_taker",
    description="20-day Donchian breakout on BTC/ETH/SOL daily; hold 5d; funding included.",
    generate=lambda data: _daily.breakout_20d_daily(data, lookback=20, hold=5),
    timeframe="1d",
    required_source="robotwealth",
))

register(Hypothesis(
    id="spot_perp_funding_carry",
    description="Classic cash-and-carry: long spot + short perp to collect funding.",
    generate=lambda data: [],
    timeframe="1d",
    required_source="robotwealth",
    blocked="needs spot inventory and basis margin; Maya is perps-only today",
))
