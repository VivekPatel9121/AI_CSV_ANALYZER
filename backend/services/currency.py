"""Currency identification and display helpers for monetary columns."""

from __future__ import annotations

import re
from typing import Any


_MARKERS = (
    ("INR", re.compile(r"(?:\bINR\b|₹|Rs\.?\s*)", re.IGNORECASE)),
    ("USD", re.compile(r"(?:\bUSD\b|\$)", re.IGNORECASE)),
    ("EUR", re.compile(r"(?:\bEUR\b|€)", re.IGNORECASE)),
    ("GBP", re.compile(r"(?:\bGBP\b|£)", re.IGNORECASE)),
    ("AED", re.compile(r"\bAED\b", re.IGNORECASE)),
)


def currency_for_column(name: str, values: Any) -> str | None:
    """Return a currency only when an explicit, unambiguous marker is present."""
    found: set[str] = set()
    samples = [str(name), str(name).replace("_", " ").replace("-", " ")]
    try:
        samples.extend(str(value) for value in values.dropna())
    except AttributeError:
        pass
    for sample in samples:
        for code, pattern in _MARKERS:
            if pattern.search(sample):
                found.add(code)
    return next(iter(found)) if len(found) == 1 else None


def monetary_columns(semantics: dict[str, str | None]) -> list[str]:
    """Monetary columns are limited to semantic revenue, price, and profit roles."""
    return list(dict.fromkeys(semantics.get(role) for role in ("revenue", "price", "profit") if semantics.get(role)))


def format_currency(value: Any, currency: str | None) -> str:
    """Format report text while preserving the original numeric value."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "N/A" if value is None else str(value)
    if currency == "INR":
        whole, fraction = f"{abs(number):.2f}".split(".")
        if len(whole) > 3:
            tail, head = whole[-3:], whole[:-3]
            groups = []
            while head:
                groups.append(head[-2:])
                head = head[:-2]
            whole = ",".join(reversed(groups)) + "," + tail
        return f"{'-' if number < 0 else ''}₹{whole}.{fraction}"
    symbol = {"USD": "$", "EUR": "€", "GBP": "£", "AED": "AED "}.get(currency)
    return f"{symbol}{number:,.2f}" if symbol else f"{number:,.2f}"
