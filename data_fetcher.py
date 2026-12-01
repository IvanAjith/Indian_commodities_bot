"""
data_fetcher.py
---------------
Shared data shapes (OptionQuote, UnderlyingSnapshot) plus the providers that fill them:
  - AngelOneDataProvider (angelone_provider.py): live MCX commodity options + the underlying futures contract.
  - MockDataProvider (below): synthetic commodity-like data for testing the screener/strategy/paper-trader offline.

The rest of the bot only depends on the plain dataclass / DataFrame shapes defined here, not on any broker.
"""

import random
import datetime as dt
from dataclasses import dataclass, field
from typing import Optional

import pandas as pd


# ---------------------------------------------------------------------------
# Shared data shape used by every provider
# ---------------------------------------------------------------------------
@dataclass
class OptionQuote:
    symbol: str
    expiry: str
    strike: float
    option_type: str   # "CE" or "PE"
    ltp: float
    oi: int
    oi_change_pct: float
    iv: float
    volume: int
    lot_size: int = 1   # units per lot (e.g. CRUDEOIL 100 barrels). P&L = price move x lots x lot_size
    oi_base: str = "session"   # what oi_change_pct is measured against: "prev_close" (yesterday's last reading) or "session" (the bot's first reading today)
    day_high: float = 0.0      # the option's high / low traded price of the day so far (from the quote): a NEW high between two polls reveals a spike the polls missed
    day_low: float = 0.0


@dataclass
class UnderlyingSnapshot:
    symbol: str
    spot: float
    prev_close: float
    day_volume: int
    avg_20d_volume: float
    history: pd.DataFrame = field(default_factory=pd.DataFrame)  # OHLC, daily
    option_chain: list = field(default_factory=list)  # list[OptionQuote]
    volume_share: Optional[float] = None   # share of a normal day's volume usually traded by now (learned from 15-minute candles); None = unknown
    held_quotes: list = field(default_factory=list)   # quotes for contracts we HOLD that are outside the
                                                      # near-the-money window (so exits/targets still work)


# ---------------------------------------------------------------------------
# Mock provider: deterministic-ish synthetic data for offline testing
# ---------------------------------------------------------------------------
# (typical futures price, option strike step, option lot size, option premium range) - rough MCX-like numbers, used ONLY by the mock
MOCK_SPECS = {
    "CRUDEOIL":   (5800.0, 50.0, 100, (60.0, 220.0)),
    "NATURALGAS": (260.0, 5.0, 1250, (6.0, 22.0)),
    "GOLD":       (125000.0, 500.0, 100, (900.0, 2600.0)),
    "SILVER":     (165000.0, 1000.0, 30, (2500.0, 7000.0)),
    "GOLDM":      (125000.0, 500.0, 10, (900.0, 2600.0)),
    "SILVERM":    (165000.0, 1000.0, 5, (2500.0, 7000.0)),
    "CRUDEOILM":  (5800.0, 50.0, 10, (60.0, 220.0)),
    "NATGASMINI": (260.0, 5.0, 250, (6.0, 22.0)),
}


class MockDataProvider:
    """Generates plausible fake commodity data so you can test screener/strategy/paper trading logic without network access
    or market hours. Not for real decisions."""

    def __init__(self, seed: Optional[int] = 42):
        self.rng = random.Random(seed)

    def get_universe(self) -> list:
        import config
        return [(n, True) for n in dict.fromkeys(config.INDEX_UNIVERSE)]

    def traded_today(self):
        return True

    def get_intraday_context(self, symbol: str, is_index: bool = True):
        return None

    def _fake_history(self, base_price: float, days: int = 60) -> pd.DataFrame:
        rows = []
        price = base_price * 0.9
        today = dt.date.today()
        for i in range(days, 0, -1):
            drift = self.rng.uniform(-0.015, 0.018)
            price = max(1.0, price * (1 + drift))
            vol = int(self.rng.uniform(5e4, 3e5))
            d = today - dt.timedelta(days=i)
            rows.append({
                "CH_TIMESTAMP": d.isoformat(),
                "CH_OPENING_PRICE": price * 0.995,
                "CH_TRADE_HIGH_PRICE": price * 1.01,
                "CH_TRADE_LOW_PRICE": price * 0.985,
                "CH_CLOSING_PRICE": price,
                "CH_PREVIOUS_CLS_PRICE": price * (1 - drift),
                "CH_TOT_TRADED_QTY": vol,
            })
        return pd.DataFrame(rows)

    def get_underlying_snapshot(self, symbol: str, is_index: bool = True) -> UnderlyingSnapshot:
        base_price, step, lot, (lo, hi) = MOCK_SPECS.get(symbol, (1000.0, 10.0, 100, (20.0, 80.0)))
        hist = self._fake_history(base_price)
        spot = float(hist["CH_CLOSING_PRICE"].iloc[-1])
        atm = round(spot / step) * step
        expiry = (dt.date.today() + dt.timedelta(days=(3 - dt.date.today().weekday()) % 7 or 7)).isoformat()

        quotes = []
        for offset in range(-3, 4):
            strike = atm + offset * step
            for side in ("CE", "PE"):
                intrinsic = max(0.0, (spot - strike) if side == "CE" else (strike - spot))
                time_value = self.rng.uniform(lo, hi) * max(0.2, 1 - abs(offset) * 0.18)
                quotes.append(OptionQuote(
                    symbol=symbol,
                    expiry=expiry,
                    strike=strike,
                    option_type=side,
                    ltp=round(intrinsic + time_value, 2),
                    oi=int(self.rng.uniform(5e3, 5e4)),
                    oi_change_pct=round(self.rng.uniform(-20, 30), 2),
                    iv=round(self.rng.uniform(14, 45), 2),
                    volume=int(self.rng.uniform(1e3, 2e4)),
                    lot_size=lot,
                ))

        return UnderlyingSnapshot(
            symbol=symbol,
            spot=spot,
            prev_close=float(hist["CH_PREVIOUS_CLS_PRICE"].iloc[-1]),
            day_volume=int(hist["CH_TOT_TRADED_QTY"].iloc[-1]),
            avg_20d_volume=float(hist["CH_TOT_TRADED_QTY"].tail(20).mean()),
            history=hist,
            option_chain=quotes,
        )


def get_provider(prefer_live: bool = True, broker: str = "angelone", strict: bool = False):
    """Returns the live Angel One MCX provider, or the mock one.

    strict=True -> never fall back to fake data: raise instead, so an unattended run (GitHub Actions) fails loudly rather than
    quietly running on synthetic prices. Call this once and reuse the object (keeps the login warm)."""
    if prefer_live:
        try:
            from angelone_provider import AngelOneDataProvider
            return AngelOneDataProvider()
        except Exception as exc:
            if strict:
                raise
            print(f"[data_fetcher] Angel One login/setup failed ({exc}); falling back to MockDataProvider.")
    return MockDataProvider()
