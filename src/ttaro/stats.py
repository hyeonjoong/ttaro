"""Agreement for nominal labels. Each unit is a list of the labels it was given."""

from __future__ import annotations

import math
import random
from collections import Counter


def _units(units) -> Counter:
    """Units with the same labels are counted together, which keeps the bootstrap fast."""
    return Counter(tuple(sorted(u)) for u in units if len(u) >= 2)


def _agreement(u: Counter) -> float | None:
    """Share of rater pairs that agree, averaged over units."""
    n = sum(u.values())
    if not n:
        return None
    return sum(k * sum(c * (c - 1) for c in Counter(v).values()) / (len(v) * (len(v) - 1)) for v, k in u.items()) / n


def _alpha(u: Counter) -> float | None:
    """Krippendorff's alpha, nominal."""
    total: Counter = Counter()
    seen = 0.0
    for v, k in u.items():
        c = Counter(v)
        for x, m in c.items():
            total[x] += k * m
        seen += k * sum(m * (len(v) - m) for m in c.values()) / (len(v) - 1)
    n = sum(total.values())
    chance = sum(m * (n - m) for m in total.values())
    return 1 - (n - 1) * seen / chance if chance else None


def _ac1(u: Counter, labels: int) -> float | None:
    """Gwet's AC1. Units rated once are left out, also from the label shares. The desk only passes complete items."""
    n = sum(u.values())
    if not n or labels < 2:
        return None
    share: Counter = Counter()
    for v, k in u.items():
        for x, m in Counter(v).items():
            share[x] += k * m / len(v)
    chance = sum((s / n) * (1 - s / n) for s in share.values()) / (labels - 1)
    return (_agreement(u) - chance) / (1 - chance)


def agreement(units) -> float | None:
    return _agreement(_units(units))


def alpha(units) -> float | None:
    return _alpha(_units(units))


def ac1(units, labels: int) -> float | None:
    return _ac1(_units(units), labels)


def kappa(pairs) -> float | None:
    """Cohen's kappa for two raters. None when both used a single label."""
    pairs = list(pairs)
    n = len(pairs)
    if not n:
        return None
    a, b = Counter(x for x, _ in pairs), Counter(y for _, y in pairs)
    chance = sum(a[x] * b[x] for x in a) / n**2
    return None if chance == 1 else (sum(x == y for x, y in pairs) / n - chance) / (1 - chance)


def summary(units, labels: int, reps: int = 1000, seed: int = 1) -> dict:
    """Agreement, alpha and AC1 with 95% percentile intervals from resampling units."""
    u = _units(units)
    n = sum(u.values())
    f = {"agreement": _agreement, "alpha": _alpha, "ac1": lambda c: _ac1(c, labels)}
    out: dict = {"items": n} | {k: {"value": g(u), "low": None, "high": None} for k, g in f.items()}
    if n < 2:
        return out
    rng, keys, weights = random.Random(seed), list(u), list(u.values())
    draws: dict[str, list[float]] = {k: [] for k in f}
    for _ in range(reps):
        c = Counter(rng.choices(keys, weights, k=n))
        for k, g in f.items():
            if (v := g(c)) is not None:
                draws[k].append(v)
    for k, d in draws.items():
        # When many resamples hold a single label, an interval from the rest would be misleading.
        d.sort()
        # The same goes for resamples that are all equal, as when every item agrees: 5 of 5 is not certainty.
        if out[k]["value"] is not None and len(d) >= 0.95 * reps and d[0] < d[-1]:
            out[k]["low"], out[k]["high"] = d[int(0.025 * len(d))], d[min(len(d) - 1, int(0.975 * len(d)))]
    return out


def wilson(k: int, n: int) -> tuple[float, float]:
    """95% interval for a proportion."""
    if not n:
        return 0.0, 1.0
    z = 1.959964
    mid, half = (k + z * z / 2) / (n + z * z), z / (n + z * z) * math.sqrt(k * (n - k) / n + z * z / 4)
    return max(0.0, mid - half), min(1.0, mid + half)
