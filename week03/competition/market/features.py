"""Deterministic indicator table from completed 1-minute bars (no LLM arithmetic).

`FeatureBuilder.push(bar)` consumes bars strictly in time order and returns the
feature row as of that bar's close. Every value uses only bars with start <= the
current bar, and the same-time-of-day volume quantile uses only EARLIER sessions,
so a row never changes when later bars arrive (tested as prefix invariance).
"""
from bisect import bisect_right, insort
from collections import deque
from datetime import timedelta
from math import log, sqrt

from .bars import session_of
from ..common import KST

WARMUP_BARS = 60


def _ema(previous, value, span):
    if previous is None:
        return value
    k = 2 / (span + 1)
    return previous + k * (value - previous)


def _std(values):
    n = len(values)
    if n < 2:
        return 0.0
    m = sum(values) / n
    return sqrt(sum((v - m) ** 2 for v in values) / (n - 1))


class FeatureBuilder:
    def __init__(self):
        self.n = 0
        self.ema = {9: None, 21: None, 12: None, 26: None}
        self.signal = None
        self.gain = self.loss = None
        self.atr = None
        self.prev_close = None
        self.closes = deque(maxlen=61)
        self.rets = deque(maxlen=60)
        self.highs = deque(maxlen=31)
        self.lows = deque(maxlen=31)
        self.starts = deque(maxlen=31)
        self.vols = deque(maxlen=60)
        self.session = None
        self.pv = self.v = 0.0
        self.day_high = self.day_low = None
        self.profile = {}          # minute-of-day -> sorted volumes of earlier sessions
        self.pending_profile = []  # (minute, volume) of the current session
        self.bucket = None
        self.bucket_close = None
        self.ema5 = {9: None, 21: None}
        self.closes5 = deque(maxlen=4)

    def push(self, bar):
        close, high, low, volume = bar['close'], bar['high'], bar['low'], bar['volume']
        session = session_of(bar['start'])
        if session != self.session:
            for minute, vol in self.pending_profile:
                insort(self.profile.setdefault(minute, []), vol)
            self.pending_profile = []
            self.session, self.pv, self.v = session, 0.0, 0.0
            self.day_high = self.day_low = None
        # prior-window extremes exclude the current bar (breakout = close beyond earlier range)
        hh15 = max(list(self.highs)[-15:]) if len(self.highs) >= 15 else None
        ll15 = min(list(self.lows)[-15:]) if len(self.lows) >= 15 else None
        hh30 = max(list(self.highs)[-30:]) if len(self.highs) >= 30 else None
        ll30 = min(list(self.lows)[-30:]) if len(self.lows) >= 30 else None
        span30 = (bar['start'] - list(self.starts)[-30]) if len(self.starts) >= 30 else None
        contiguous = span30 is not None and span30 <= timedelta(minutes=40)
        # 5-minute bucket closes when a bar of a later bucket arrives
        bucket = bar['start'].replace(minute=bar['start'].minute - bar['start'].minute % 5)
        if self.bucket is not None and bucket != self.bucket:
            for span in self.ema5:
                self.ema5[span] = _ema(self.ema5[span], self.bucket_close, span)
            self.closes5.append(self.bucket_close)
        self.bucket, self.bucket_close = bucket, close
        tr = high - low if self.prev_close is None else max(high - low, abs(high - self.prev_close), abs(low - self.prev_close))
        self.atr = tr if self.atr is None else (self.atr * 13 + tr) / 14
        if self.prev_close is not None:
            change = close - self.prev_close
            gain, loss = max(change, 0.0), max(-change, 0.0)
            self.gain = gain if self.gain is None else (self.gain * 13 + gain) / 14
            self.loss = loss if self.loss is None else (self.loss * 13 + loss) / 14
            self.rets.append(log(close / self.prev_close))
        for span in self.ema:
            self.ema[span] = _ema(self.ema[span], close, span)
        macd = self.ema[12] - self.ema[26]
        self.signal = _ema(self.signal, macd, 9)
        typical = (high + low + close) / 3
        self.pv += typical * volume
        self.v += volume
        self.day_high = high if self.day_high is None else max(self.day_high, high)
        self.day_low = low if self.day_low is None else min(self.day_low, low)
        self.closes.append(close)
        self.highs.append(high)
        self.lows.append(low)
        self.starts.append(bar['start'])
        local = bar['start'].astimezone(KST)
        minute = local.hour * 60 + local.minute
        history = self.profile.get(minute, [])
        if len(history) >= 5:
            vol_q, vol_basis = bisect_right(history, volume) / len(history), 'same_minute_prior_sessions'
        elif len(self.vols) >= 20:
            ordered = sorted(self.vols)
            vol_q, vol_basis = bisect_right(ordered, volume) / len(ordered), 'rolling_60_bars'
        else:
            vol_q, vol_basis = None, 'insufficient'
        self.vols.append(volume)
        self.pending_profile.append((minute, volume))
        self.prev_close = close
        self.n += 1
        closes = list(self.closes)
        rets = list(self.rets)

        def ret(k):
            return log(close / closes[-1 - k]) if len(closes) > k else None

        rsi = None
        if self.gain is not None and self.n > 14:
            rsi = 100.0 if self.loss == 0 else 100 - 100 / (1 + self.gain / self.loss)
        vwap = self.pv / self.v if self.v else close
        atr = self.atr
        row = {
            't': bar['end'], 'start': bar['start'], 'n': self.n, 'ready': self.n >= WARMUP_BARS and contiguous,
            'contiguous': contiguous, 'open': bar['open'], 'high': high, 'low': low, 'close': close, 'volume': volume,
            'ema9': self.ema[9], 'ema21': self.ema[21], 'ema_gap_atr': (self.ema[9] - self.ema[21]) / atr if atr else 0.0,
            'rsi': rsi, 'macd': macd, 'macd_signal': self.signal, 'macd_hist': macd - self.signal, 'atr': atr,
            'ret1': ret(1), 'ret5': ret(5), 'ret15': ret(15),
            'rv5': _std(rets[-5:]) if len(rets) >= 5 else None,
            'rv15': _std(rets[-15:]) if len(rets) >= 15 else None,
            'rv60': _std(rets) if len(rets) >= 60 else None,
            'hh15': hh15, 'll15': ll15, 'hh30': hh30, 'll30': ll30,
            'vwap': vwap, 'vwap_dist_atr': (close - vwap) / atr if atr else 0.0,
            'range_pos': ((close - self.day_low) / (self.day_high - self.day_low)
                          if self.day_high > self.day_low else 0.5),
            'vol_q': vol_q, 'vol_basis': vol_basis,
            'ema9_5m': self.ema5[9], 'ema21_5m': self.ema5[21],
            'ret15_5m': (log(close / self.closes5[-3]) if len(self.closes5) >= 3 else None),
        }
        return row


def build(bars):
    builder = FeatureBuilder()
    return [builder.push(bar) for bar in bars]


PUBLIC_FIELDS = ('close', 'ema9', 'ema21', 'ema_gap_atr', 'rsi', 'macd', 'macd_signal', 'macd_hist', 'atr',
                 'ret1', 'ret5', 'ret15', 'rv5', 'rv15', 'rv60', 'hh15', 'll15', 'hh30', 'll30', 'vwap',
                 'vwap_dist_atr', 'range_pos', 'vol_q', 'vol_basis', 'ema9_5m', 'ema21_5m', 'ret15_5m', 'volume')


def public(row):
    """Rounded audit view of a feature row."""
    out = {'bar_end': row['t'].isoformat()}
    for k in PUBLIC_FIELDS:
        v = row.get(k)
        out[k] = round(v, 6) if isinstance(v, float) else v
    return out
