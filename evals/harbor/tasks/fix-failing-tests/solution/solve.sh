#!/bin/bash
cat > /app/pricing.py <<'PY'
"""Order pricing helpers."""


def apply_discount(price: float, percent: float) -> float:
    """Price after a percentage discount, rounded to cents."""
    return round(price * (1 - percent / 100), 2)


def bulk_unit_price(base: float, quantity: int) -> float:
    """10% off at 10+ units, 20% off at 50+ units."""
    if quantity >= 50:
        return round(base * 0.8, 2)
    if quantity >= 10:
        return round(base * 0.9, 2)
    return base


def order_total(base: float, quantity: int, discount_percent: float = 0) -> float:
    unit = bulk_unit_price(base, quantity)
    return apply_discount(unit * quantity, discount_percent)
PY
