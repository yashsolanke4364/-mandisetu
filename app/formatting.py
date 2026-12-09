"""Indian-numbering helpers.

``1234567`` is ``1,234,567`` to a Western reader and ``12,34,567`` to an Indian
one.  Getting this wrong makes every figure on the screen feel foreign, so the
grouping is implemented once, here, and used by the advisor, the API and the
front end (which has a matching implementation in ``web/js/lib/format.js``).
"""

from __future__ import annotations

__all__ = ["indian_group", "rupees"]


def indian_group(value: float, *, decimals: int = 0) -> str:
    """Format ``value`` with Indian digit grouping (last 3, then pairs).

    >>> indian_group(1234567)
    '12,34,567'
    >>> indian_group(-98765.432, decimals=2)
    '-98,765.43'
    """
    negative = value < 0
    quantised = f"{abs(value):.{decimals}f}"
    whole, _, fraction = quantised.partition(".")

    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        pairs: list[str] = []
        while len(head) > 2:
            pairs.insert(0, head[-2:])
            head = head[:-2]
        if head:
            pairs.insert(0, head)
        whole = ",".join([*pairs, tail])

    out = f"{whole}.{fraction}" if fraction else whole
    return f"-{out}" if negative else out


def rupees(value: float, *, decimals: int = 0) -> str:
    """``₹`` followed by an Indian-grouped amount."""
    return f"₹{indian_group(value, decimals=decimals)}"
