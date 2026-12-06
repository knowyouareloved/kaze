"""Share-count helpers.

Extracted from github.com/knowyouareloved/tokyo-comps (MIT, same author)."""
from __future__ import annotations

from collections.abc import Iterable


def split_factor(splits: Iterable[tuple[str, float]] | None, since: str | None) -> float:
    """Product of stock-split ratios dated strictly after `since` (ISO date).

    Annual-report share counts are as of fiscal year end, while market prices
    are post-split, so shares must be scaled by every split after that date.
    `splits` is an iterable of (ISO date, ratio) pairs, e.g. [("2026-10-01", 4.0)].
    """
    if not splits or not since:
        return 1.0
    f = 1.0
    for d, r in splits:
        if d > since and r > 0:
            f *= r
    return f
