"""
indicators.py
-------------
Plain-pandas technical indicators. No TA-Lib dependency (avoids install
headaches) - these are the standard formulas.
"""

import pandas as pd
import numpy as np


def ema(series: pd.Series, span: int) -> pd.Series:
    return series.ewm(span=span, adjust=False).mean()


def rsi(series: pd.Series, period: int = 14) -> pd.Series:
    delta = series.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    out = 100 - (100 / (1 + rs))
    return out.fillna(50)


def macd(series: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9):
    macd_line = ema(series, fast) - ema(series, slow)
    signal_line = ema(macd_line, signal)
    hist = macd_line - signal_line
    return macd_line, signal_line, hist


def atr(high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14) -> pd.Series:
    prev_close = close.shift(1)
    tr = pd.concat([
        high - low,
        (high - prev_close).abs(),
        (low - prev_close).abs(),
    ], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / period, adjust=False).mean()


def iv_percentile(current_iv: float, iv_history: pd.Series) -> float:
    """% of historical IV observations below the current IV (0-100)."""
    if iv_history.empty:
        return 50.0
    return float((iv_history < current_iv).mean() * 100)


def adx(high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14):
    """Wilder's ADX with +DI / -DI: (adx, plus_di, minus_di). ADX measures how strong a trend is (not its direction): under ~15 a market is drifting,
    above ~25 it is trending; +DI above -DI means the pressure is up."""
    up, dn = high.diff(), -low.diff()
    plus_dm = up.where((up > dn) & (up > 0), 0.0)
    minus_dm = dn.where((dn > up) & (dn > 0), 0.0)
    prev_close = close.shift(1)
    tr = pd.concat([high - low, (high - prev_close).abs(), (low - prev_close).abs()], axis=1).max(axis=1)
    atr_ = tr.ewm(alpha=1 / period, adjust=False).mean().replace(0, np.nan)
    plus_di = 100 * plus_dm.ewm(alpha=1 / period, adjust=False).mean() / atr_
    minus_di = 100 * minus_dm.ewm(alpha=1 / period, adjust=False).mean() / atr_
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.ewm(alpha=1 / period, adjust=False).mean().fillna(0), plus_di.fillna(0), minus_di.fillna(0)


def bollinger_z(close: pd.Series, period: int = 20) -> pd.Series:
    """How many standard deviations the close is from its `period`-bar average (Bollinger %b in sigma units)."""
    mean = close.rolling(period).mean()
    std = close.rolling(period).std().replace(0, np.nan)
    return ((close - mean) / std).fillna(0)
