"""Cost models for the research harness.

Every return the harness judges is charged a round trip before it counts.
The README measured the order-flow effect at about 1 bps against about 10 bps
of taker cost, so a harness that judged gross returns would pass exactly the
ideas that lose money once traded.

Two presets:

- ``TAKER``: 4 bps fee plus 1 bp slippage per side, 10 bps round trip. This is
  the default and matches the README's working number.
- ``MAKER``: post-only entries. Lower fee and no slippage, but a resting order
  only fills some of the time. The haircut drops trades deterministically
  (seeded), so a missed trade is a trade that never happened rather than a
  smaller one. The 2 bps fee and 60% fill rate are assumptions, not
  measurements; Phase 3 replaces the fill rate with a simulated order book.
"""
from __future__ import annotations

import random
from dataclasses import dataclass


@dataclass(frozen=True)
class Sample:
    """One hypothetical trade: when it was entered and its gross return.

    ``gross_return`` is a fraction (0.001 = 10 bps) already signed in the
    direction the hypothesis traded, so a short that worked is positive.

    ``symbol``, ``direction`` (+1 long, -1 short) and ``hold_ms`` let the
    harness take out what simply holding the coin earned over the same time
    (the buy-and-hold gate). A sample without them cannot pass that gate.

    ``weight`` is the position size relative to a unit trade (1.0 = the
    unweighted trade every earlier hypothesis used). The harness applies it to
    the *net* return and to the buy-and-hold hurdle, so fees, slippage and
    funding scale with size: a 2x position pays 2x the round trip. Weighting
    only the gross return would let a sizing rule hide its own costs.
    """

    timestamp: int
    gross_return: float
    symbol: str = ""
    direction: int = 0
    hold_ms: int = 0
    weight: float = 1.0

    def __post_init__(self) -> None:
        # A zero or negative size is not a trade: it would invert or erase the
        # return and its costs while still counting towards the trade total.
        if not self.weight > 0:
            raise ValueError(f"weight must be positive, got {self.weight}")


class SampleList(list):
    """A list of samples that can carry notes into the report, such as the
    missed-fill share from a generator that simulated its own fills."""

    def __init__(self, samples=(), notes: list[str] | None = None) -> None:
        super().__init__(samples)
        self.notes: list[str] = list(notes or [])


@dataclass(frozen=True)
class CostModel:
    name: str
    fee_bps_per_side: float
    slippage_bps_per_side: float
    fill_probability: float = 1.0

    def __post_init__(self) -> None:
        if not 0.0 < self.fill_probability <= 1.0:
            raise ValueError(f"fill_probability must be in (0, 1], got {self.fill_probability}")
        if self.fee_bps_per_side < 0 or self.slippage_bps_per_side < 0:
            raise ValueError("fees and slippage cannot be negative")

    @property
    def round_trip_bps(self) -> float:
        return 2.0 * (self.fee_bps_per_side + self.slippage_bps_per_side)

    def net(self, gross_return: float) -> float:
        return gross_return - self.round_trip_bps / 10_000.0

    def fill(self, samples: list[Sample], seed: int = 7) -> tuple[list[Sample], int]:
        """Return the samples that filled and how many were missed.

        The draw is seeded so a rerun of the same hypothesis on the same data
        gets the same fills; otherwise a maker test could be rerun until the
        lucky subset turned up.
        """
        if self.fill_probability >= 1.0:
            return list(samples), 0
        rng = random.Random(seed)
        filled = [s for s in samples if rng.random() < self.fill_probability]
        return filled, len(samples) - len(filled)


TAKER = CostModel("taker", fee_bps_per_side=4.0, slippage_bps_per_side=1.0)
MAKER = CostModel("maker", fee_bps_per_side=2.0, slippage_bps_per_side=0.0,
                  fill_probability=0.6)

# For hypotheses whose generator already simulated the fills (the post-only
# paper broker). Same maker fee, no second haircut on top.
MAKER_FILLED = CostModel("maker_filled", fee_bps_per_side=2.0, slippage_bps_per_side=0.0)

# Hyperliquid SDK path (no MetaMask builder): limit entry 1.5bps + trigger
# exit 4.5bps ≈ 6bps round trip. Modelled as 3bps/side so the harness stays
# symmetric; see ``maya.fees``.
HL_SDK = CostModel("hl_sdk", fee_bps_per_side=3.0, slippage_bps_per_side=0.0)
# Hyperliquid via MetaMask: same exchange legs plus up to 10bps builder each
# side → ~26bps round trip at the cap.
HL_MM = CostModel("hl_mm", fee_bps_per_side=13.0, slippage_bps_per_side=0.0)

PRESETS: dict[str, CostModel] = {
    m.name: m for m in (TAKER, MAKER, MAKER_FILLED, HL_SDK, HL_MM)}


def custom(fee_bps_per_side: float, slippage_bps_per_side: float,
           fill_probability: float = 1.0) -> CostModel:
    return CostModel("custom", fee_bps_per_side, slippage_bps_per_side, fill_probability)
