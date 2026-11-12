"""Quant position sizing: capacities, policies A-G and execution models for large orders.

Every policy is a callable used by engine.replay_day as Policy.quantity. It sees only what is known
when the signal bar closes: the feature row of that bar, earlier bars, earlier days' signals and
1-contract outcomes, the NH account snapshot and the recorded order books. No LLM is involved.

Capacities (no arbitrary contract cap):
    margin      floor((equity + realized today - reserve) / initial margin)
    broker      NH orderable quantity (orderable-quantity endpoint)
    risk        floor(per-trade risk budget / expected stop loss per contract at that size)
    liquidity   contracts executable at once inside the live limit (touch + 1 tick), 20th percentile of the recorded books
    volume      participation cap: 20 % of the median one-minute volume of the last 30 bars
    cost        largest size whose per-contract reward / cost still meets the strategy's min_reward_to_cost
    notional    optional scenario (the internal 100M KRW cap is a scenario, not a rule here)
allowed = min of the capacities that apply to the policy.
"""
from bisect import bisect_right
from math import floor, log, sqrt
import hashlib

from ...common import KST
from .. import depth as depth_mod

LEVEL_TICK = 1                    # live limit price = touch + 1 tick, so one shot fills what sits within 1 tick
PARTICIPATION = 0.20
RESERVE_FRACTION = 0.10           # equity kept free of initial margin
LIQ_QUANTILE = 0.20


def _u(*parts):
    digest = hashlib.sha256('|'.join(str(p) for p in parts).encode()).digest()
    return int.from_bytes(digest[:8], 'big') / 2 ** 64


class Books:
    """Recorded NH 5-level books per root and side; deterministic draws per signal."""

    def __init__(self, sources, symbols):
        self.sources = {}
        for name, path in sources.items():
            snaps = depth_mod.snapshots(path, symbols)
            self.sources[name] = {sym: s for sym, s in snaps.items() if s}
        self.symbols = symbols
        self._cache = {}

    def snaps(self, source, symbol):
        if source == 'POOLED':
            return [x for src in self.sources.values() for x in src.get(symbol, [])]
        return self.sources[source][symbol]

    def draw(self, source, symbol, side, key):
        snaps = self.snaps(source, symbol)
        return snaps[int(_u(key) * len(snaps))][side]

    def quantile(self, source, symbol, side, measure, q=LIQ_QUANTILE, key=None):
        cache_key = (source, symbol, side, key, q) if key is not None else None
        if cache_key is not None and cache_key in self._cache:
            return self._cache[cache_key]
        values = sorted(measure(s[side]) for s in self.snaps(source, symbol))
        value = values[min(len(values) - 1, int(q * len(values)))]
        if cache_key is not None:
            self._cache[cache_key] = value
        return value


def within(levels, ticks=LEVEL_TICK):
    return sum(n for d, n in levels if d <= ticks)


def take(levels, quantity, max_ticks=None):
    """(filled, average extra ticks vs the touch) when sweeping the visible levels up to max_ticks from the touch."""
    left, cost, got = quantity, 0.0, 0
    for d, n in levels:
        if max_ticks is not None and d > max_ticks:
            break
        k = min(left, n)
        cost, got, left = cost + k * d, got + k, left - k
        if not left:
            break
    return got, (cost / got if got else 0.0)


class Execution:
    """Execution scenarios for an order of q contracts (fill_fn for engine.Policy)."""

    MODES = ('FULL_SAME_PRICE', 'BEST_ONLY', 'MULTI_LEVEL', 'LIMIT_1TICK_PARTIAL_CANCEL', 'SPLIT_3_BARS', 'ADVERSE', 'LIVE_CODE_QUOTE_GATE')

    def __init__(self, books, source, mode, symbols_by_root):
        self.books, self.source, self.mode, self.sym = books, source, mode, symbols_by_root
        self.extra_adverse = 1.0 if mode == 'ADVERSE' else 0.0

    def __call__(self, root, side, quantity, signal_id, seed):
        sym, mode = self.sym[root], self.mode
        if mode == 'FULL_SAME_PRICE' or quantity < 1:
            return quantity, 0.0, [(0, quantity, 0.0)]
        book = self.books.draw(self.source, sym, side, (seed, signal_id, quantity, 0))
        if mode == 'LIVE_CODE_QUOTE_GATE':                          # broker._authorize: best size < quantity -> no order
            if book[0][1] < quantity:
                return 0, 0.0, []
            got, extra = take(book, quantity, LEVEL_TICK)
            return got, extra, [(0, got, extra)]
        if mode == 'BEST_ONLY':
            got = min(quantity, book[0][1])
            return got, 0.0, [(0, got, 0.0)]
        if mode in ('MULTI_LEVEL', 'ADVERSE'):
            got, extra = take(book, quantity)
            return got, extra + self.extra_adverse, [(0, got, extra + self.extra_adverse)]
        if mode == 'LIMIT_1TICK_PARTIAL_CANCEL':
            got, extra = take(book, quantity, LEVEL_TICK)
            return got, extra, [(0, got, extra)]
        if mode == 'SPLIT_3_BARS':                                   # one child per minute at the next bar opens; rest cancelled
            children, left = [], quantity
            for off in range(3):
                levels = self.books.draw(self.source, sym, side, (seed, signal_id, quantity, off))
                got, extra = take(levels, left, LEVEL_TICK)
                if got:
                    children.append((off, got, extra))
                    left -= got
                if not left:
                    break
            filled = quantity - left
            avg = sum(q * x for _, q, x in children) / filled if filled else 0.0
            return filled, avg, children
        raise ValueError(mode)


class Strength:
    """Direction-aligned trend strength: mean percentile rank of six features among earlier days' signals of the same root."""

    KEYS = ('gap', 'macd', 'adx', 'run', 'z15', 'volq')

    def __init__(self):
        self.hist = {}                 # root -> {key: sorted values from earlier days}
        self.pending = {}              # root -> (day, [feature dicts]) of the current day, added when the day changes
        self.adx_cache = {}

    def adx(self, rows, i):
        key = id(rows)
        cache = self.adx_cache.get(key)
        if cache is None:
            cache = self.adx_cache[key] = _adx_series(rows)
        return cache[i]

    def features(self, item):
        rows, i, s = item['rows'], item['i'], item['s']
        f = rows[i]
        sign = 1 if s['direction'] == 'LONG' else -1
        run = 0
        for k in range(i, max(i - 120, 0), -1):
            if (rows[k]['ema9'] - rows[k]['ema21']) * sign > 0:
                run += 1
            else:
                break
        rv15 = f.get('rv15') or 0.0
        return {'gap': sign * (f.get('ema_gap_atr') or 0.0), 'macd': sign * ((f.get('macd_hist') or 0.0) / f['atr'] if f.get('atr') else 0.0),
                'adx': self.adx(rows, i) or 0.0, 'run': run,
                'z15': sign * ((f.get('ret15') or 0.0) / (rv15 * sqrt(15)) if rv15 else 0.0), 'volq': f.get('vol_q') or 0.0}

    def score(self, item, day):
        root = item['s']['root']
        pend = self.pending.get(root)
        if pend and pend[0] != day:                                 # a new day: yesterday's signals become history
            h = self.hist.setdefault(root, {k: [] for k in self.KEYS})
            for x in pend[1]:
                for k in self.KEYS:
                    h[k].insert(bisect_right(h[k], x[k]), x[k])
            self.pending[root] = (day, [])
        feats = self.features(item)
        self.pending.setdefault(root, (day, []))[1].append(feats)
        h = self.hist.get(root)
        if not h or len(h['gap']) < 10:
            return None, feats
        ranks = [bisect_right(h[k], feats[k]) / len(h[k]) for k in self.KEYS]
        return sum(ranks) / len(ranks), feats


def precompute_strength(scope_days):
    """{signal_id: (strength or None, features)} for every signal, ranked against earlier days' signals only."""
    st, out = Strength(), {}
    for day in sorted(scope_days):
        for item in sorted(scope_days[day], key=lambda x: x['rows'][x['i']]['t']):
            out[item['s']['signal_id']] = st.score(item, day)
    return out


def _adx_series(rows, n=14):
    """Wilder ADX for every bar index (causal: value i uses bars <= i)."""
    out, tr_s = [None] * len(rows), None
    pdm_s = mdm_s = adx = None
    for i in range(1, len(rows)):
        h, l, pc = rows[i]['high'], rows[i]['low'], rows[i - 1]['close']
        up, dn = h - rows[i - 1]['high'], rows[i - 1]['low'] - l
        pdm, mdm = (up if up > dn and up > 0 else 0.0), (dn if dn > up and dn > 0 else 0.0)
        tr = max(h - l, abs(h - pc), abs(l - pc))
        if tr_s is None:
            tr_s, pdm_s, mdm_s = tr, pdm, mdm
        else:
            tr_s, pdm_s, mdm_s = tr_s - tr_s / n + tr, pdm_s - pdm_s / n + pdm, mdm_s - mdm_s / n + mdm
        if tr_s:
            pdi, mdi = 100 * pdm_s / tr_s, 100 * mdm_s / tr_s
            dx = 100 * abs(pdi - mdi) / (pdi + mdi) if pdi + mdi else 0.0
            adx = dx if adx is None else (adx * (n - 1) + dx) / n
        out[i] = adx
    return out


class Gate:
    """Walk-forward check that trend strength predicts the 1-contract result: Spearman rho on earlier days only."""

    def __init__(self, outcomes, min_trades=20):
        self.outcomes, self.min_trades = outcomes, min_trades      # signal_id -> (day, strength, net per contract)

    def open(self, day):
        past = [(st, n) for d, st, n in self.outcomes.values() if d < day and st is not None]
        if len(past) < self.min_trades:
            return False, None, len(past)
        rho = _spearman([a for a, _ in past], [b for _, b in past])
        return rho > 0, rho, len(past)


def _spearman(a, b):
    def ranks(x):
        order = sorted(range(len(x)), key=lambda k: x[k])
        r = [0.0] * len(x)
        for pos, k in enumerate(order):
            r[k] = pos
        return r
    ra, rb = ranks(a), ranks(b)
    n = len(a)
    ma, mb = sum(ra) / n, sum(rb) / n
    cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    va, vb = sqrt(sum((x - ma) ** 2 for x in ra)), sqrt(sum((y - mb) ** 2 for y in rb))
    return cov / (va * vb) if va and vb else 0.0


class Sizer:
    """One sizing policy.

    kind: FIXED (n contracts), VOL_TARGET, ATR_RISK, LIQUIDITY, MOMENTUM, HYBRID.
    budget: daily loss budget (USD); per-trade risk = budget * risk_share.
    """

    def __init__(self, name, kind, *, budget, facts, books, source='AFTERNOON', n=None, risk_share=1 / 3, stop_delay_ticks=0,
                 notional_cap_krw=None, strength=None, gate=None, momentum='GATED', liquidity_shots=1, vol_k=2.0, use_volume_cap=True):
        self.name, self.kind, self.budget, self.n = name, kind, float(budget), n
        self.facts, self.books, self.source = facts, books, source
        self.risk_share, self.stop_delay, self.cap_krw = risk_share, stop_delay_ticks, notional_cap_krw
        self.strength, self.gate, self.momentum = strength, gate, momentum
        self.shots, self.vol_k, self.use_volume_cap = liquidity_shots, vol_k, use_volume_cap

    # ---- per-contract economics at a given size ----
    def extra_ticks(self, root, side, q):
        sym = self.facts['symbols'][root]
        if q <= 1:
            return 0.0
        med = self.books.quantile(self.source, sym, side, lambda lv: take(lv, q)[1] if take(lv, q)[0] == q else 99.0, 0.5, key=('extra', q))
        return min(med, 10.0)

    def stop_loss_per_contract(self, signal, inst, fill, q, side):
        slip = fill.slip + self.extra_ticks(inst['root'], side, q)
        return (signal['plan']['risk_ticks'] * inst['tick_value'] + 2 * fill.fee + (fill.spread + 2 * slip) * inst['tick_value']
                + self.stop_delay * inst['tick_value'])

    def capacities(self, ctx, side, q_hint):
        s, inst, fill, account = ctx['signal'], ctx['inst'], ctx['fill'], ctx['account']
        root, net_day = s['root'], ctx['net_day']
        f = self.facts
        caps = {}
        caps['margin'] = int(floor((account.equity_usd + net_day - RESERVE_FRACTION * account.equity_usd) / f['margins'][root]))
        caps['broker'] = int(f['orderable'][root])
        remaining = min(self.budget * self.risk_share, self.budget + net_day)
        q = max(1, q_hint)
        for _ in range(4):                                        # slippage depends on size: iterate to a fixed point
            loss = self.stop_loss_per_contract(s, inst, fill, q, side)
            q_new = int(floor(remaining / loss)) if remaining > 0 else 0
            if q_new == q:
                break
            q = max(1, q_new) if q_new > 0 else 0
            if q == 0:
                break
        caps['risk'] = max(0, int(floor(remaining / self.stop_loss_per_contract(s, inst, fill, max(q, 1), side)))) if remaining > 0 else 0
        sym = f['symbols'][root]
        caps['liquidity'] = self.shots * int(self.books.quantile(self.source, sym, side, within, key='within'))
        if self.use_volume_cap:
            rows, i = ctx['item']['rows'], ctx['item']['i']
            vols = sorted(r['volume'] for r in rows[max(0, i - 29): i + 1])
            caps['volume'] = max(1, int(PARTICIPATION * vols[len(vols) // 2]))
        reward = s['plan']['target_ticks'] * inst['tick_value']
        min_rc = ctx['item']['exit'].get('min_reward_to_cost', 2.0)
        cost_cap = 0
        for k in (1, 2, 3, 5, 8, 10, 15, 20, 30, 45, 60, 80, 107):
            cost = 2 * fill.fee + (fill.spread + 2 * (fill.slip + self.extra_ticks(root, side, k))) * inst['tick_value']
            if reward / cost >= min_rc:
                cost_cap = k
        caps['cost'] = max(1, cost_cap)                         # the strategy already accepted the 1-contract plan
        if self.cap_krw is not None:
            caps['notional'] = int(self.cap_krw // ((ctx['price'] + inst['tick']) * inst['multiplier'] * account.usdkrw))
        return caps

    # ---- the policy ----
    def __call__(self, ctx):
        s, inst, fill = ctx['signal'], ctx['inst'], ctx['fill']
        side = 'BUY' if s['direction'] == 'LONG' else 'SELL'
        day = ctx['item']['rows'][ctx['item']['i']]['t'].astimezone(KST).date()
        rows, i = ctx['item']['rows'], ctx['item']['i']
        f = rows[i]
        reasons = []
        strength = feats = None
        if self.strength is not None:
            strength, feats = self.strength.get(s['signal_id'], (None, None))
        if self.kind == 'FIXED':
            base = self.n
            caps = self.capacities(ctx, side, base)
            hard = {k: v for k, v in caps.items() if k in ('margin', 'broker', 'notional')}
            q = base if all(base <= v for v in hard.values()) else 0
            binding = [k for k, v in hard.items() if base > v]
            return self._out(q, base, caps, binding, ['fixed %d' % base], s, inst, ctx, side, strength, feats)
        caps = self.capacities(ctx, side, 1)
        base = caps['risk']
        reasons.append('ATR risk: floor(%.0f / %.1f)' % (min(self.budget * self.risk_share, self.budget + ctx['net_day']),
                                                         self.stop_loss_per_contract(s, inst, fill, max(base, 1), side)))
        if self.kind == 'VOL_TARGET':
            dollar_vol = (f.get('rv15') or 0.0) * f['close'] * inst['multiplier'] * sqrt(30)
            base = int(floor(self.budget * self.risk_share / (self.vol_k * dollar_vol))) if dollar_vol else 0
            reasons = ['vol target: floor(%.0f / (%.1f x %.1f))' % (self.budget * self.risk_share, self.vol_k, dollar_vol)]
        if self.kind in ('MOMENTUM', 'HYBRID') and strength is not None:
            use = self.momentum == 'FORCED'
            if self.momentum == 'GATED' and self.gate is not None:
                use, rho, n = self.gate.open(day)
                reasons.append('momentum gate rho=%s on %d earlier trades -> %s' % (None if rho is None else round(rho, 3), n, 'ON' if use else 'OFF'))
            if use:
                factor = 0.5 + strength
                base = int(floor(base * factor))
                reasons.append('momentum x%.2f (strength %.2f)' % (factor, strength))
        if self.kind == 'HYBRID':
            ratio = (f.get('rv15') or 0) / f['rv60'] if f.get('rv60') else 1.0
            shock = (f['high'] - f['low']) > 3 * f['atr'] if f.get('atr') else False
            vf = 0.5 if shock or ratio > 1.5 else 0.75 if ratio > 1.2 else 1.0
            if vf < 1:
                base = int(floor(base * vf))
                reasons.append('volatility x%.2f (rv15/rv60 %.2f, shock %s)' % (vf, ratio, shock))
        applies = ('margin', 'broker', 'risk', 'cost', 'notional') + (('liquidity', 'volume') if self.kind in ('LIQUIDITY', 'HYBRID') else ())
        limits = {k: v for k, v in caps.items() if k in applies}
        q = min([base] + list(limits.values()))
        binding = [k for k, v in limits.items() if v == q and v < base]
        return self._out(q, base, caps, binding, reasons, s, inst, ctx, side, strength, feats)

    def _out(self, q, base, caps, binding, reasons, s, inst, ctx, side, strength, feats):
        fill = ctx['fill']
        loss = self.stop_loss_per_contract(s, inst, fill, max(q, 1), side)
        decision = {'policy': self.name, 'root': s['root'], 'direction': s['direction'], 'recommended': q, 'policy_size': base,
                    'capacities': caps, 'binding': binding, 'margin_usd': round(q * self.facts['margins'][s['root']], 2),
                    'notional_krw': round(q * (ctx['price'] + inst['tick']) * inst['multiplier'] * ctx['account'].usdkrw),
                    'expected_stop_loss_usd': round(q * loss, 2), 'expected_extra_slip_ticks': round(self.extra_ticks(s['root'], side, max(q, 1)), 3),
                    'orderable': self.facts['orderable'][s['root']], 'strength': None if strength is None else round(strength, 3),
                    'features': {k: round(v, 3) for k, v in (feats or {}).items()}, 'reasons': reasons, 'tradable': q >= 1}
        if q < 1:
            decision['block'] = 'SIZE_ZERO:' + (','.join(binding) or 'policy')
        return q, decision
