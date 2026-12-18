"""Exact decimal money primitives.

Conventions
-----------
* Every monetary or quantity value is a :class:`decimal.Decimal`. Floats are rejected at the boundary
  because they cannot represent most decimal fractions exactly.
* Missing values are ``None`` (unknown). A real zero is ``Decimal("0")`` and is valid.
* Higher precision is kept internally; rounding happens only at an explicit settlement boundary through
  :func:`settle`, using the scale and mode recorded in the effective policy.
* Pools are split with deterministic largest-remainder rounding so the parts always sum to the whole.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import ROUND_DOWN, ROUND_HALF_EVEN, ROUND_HALF_UP, Context, Decimal, InvalidOperation

CTX = Context(prec=34)  # IEEE decimal128 precision is ample for currency arithmetic.
ZERO = Decimal("0")
HUNDRED = Decimal("100")

ROUNDING_MODES = {"half_up": ROUND_HALF_UP, "half_even": ROUND_HALF_EVEN, "down": ROUND_DOWN}

# ISO 4217 minor units for the currencies the demo uses; others must be declared in policy.
MINOR_UNITS = {"USD": 2, "EUR": 2, "GBP": 2, "INR": 2, "JPY": 0, "AUD": 2, "CAD": 2, "SGD": 2}


class MoneyError(ValueError):
    """Raised for invalid amounts, incompatible currencies or unsupported operations."""

    code = "invalid_amount"


class CurrencyMismatch(MoneyError):
    code = "currency_mismatch"


def parse_decimal(value: object, *, field: str = "value", allow_negative: bool = False) -> Decimal:
    """Parse an API value into a finite Decimal.

    Accepts ``str`` and ``int`` (not ``bool``) and existing ``Decimal`` values. Floats are refused.
    """
    if isinstance(value, bool) or value is None:
        raise MoneyError(f"{field}: expected a decimal string, got {value!r}")
    if isinstance(value, float):
        raise MoneyError(f"{field}: floats are not accepted; send the amount as a decimal string")
    if isinstance(value, Decimal):
        number = value
    elif isinstance(value, int):
        number = Decimal(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise MoneyError(f"{field}: empty amount")
        try:
            number = Decimal(text)
        except InvalidOperation as exc:
            raise MoneyError(f"{field}: {value!r} is not a decimal number") from exc
    else:
        raise MoneyError(f"{field}: unsupported type {type(value).__name__}")
    if not number.is_finite():
        raise MoneyError(f"{field}: non-finite values (NaN, Infinity) are not allowed")
    if number < 0 and not allow_negative:
        raise MoneyError(f"{field}: negative quantities are not allowed; record credits as explicit reversals")
    return number


def parse_optional(value: object, *, field: str = "value") -> Decimal | None:
    return None if value is None else parse_decimal(value, field=field)


def check_currency(code: object) -> str:
    if not isinstance(code, str) or len(code) != 3 or not code.isalpha() or not code.isupper():
        raise MoneyError(f"currency: expected an ISO 4217 code, got {code!r}")
    return code


def settle(amount: Decimal, *, scale: int = 2, mode: str = "half_up") -> Decimal:
    """Round at the settlement boundary."""
    if mode not in ROUNDING_MODES:
        raise MoneyError(f"rounding mode {mode!r} is not supported")
    quantum = Decimal(1).scaleb(-scale)
    return amount.quantize(quantum, rounding=ROUNDING_MODES[mode], context=CTX)


def fmt(amount: Decimal | None) -> str | None:
    """Canonical API string for a decimal (no exponent, trailing zeros trimmed to at least 2dp)."""
    if amount is None:
        return None
    if amount == amount.to_integral_value():
        return f"{amount.quantize(Decimal('0.01')):f}"
    text = f"{amount.normalize(CTX):f}"
    if "." in text and len(text.split(".")[1]) < 2:
        text = f"{amount.quantize(Decimal('0.01')):f}"
    return text


def ratio_pct(numerator: Decimal, denominator: Decimal) -> Decimal:
    return (HUNDRED * numerator / denominator).normalize(CTX) if denominator else ZERO


@dataclass(frozen=True)
class Money:
    amount: Decimal
    currency: str

    def __post_init__(self) -> None:
        check_currency(self.currency)
        if not self.amount.is_finite():
            raise MoneyError("non-finite money")

    def __add__(self, other: Money) -> Money:
        if other.currency != self.currency:
            raise CurrencyMismatch(f"cannot add {self.currency} and {other.currency} without an approved FX rate")
        return Money(self.amount + other.amount, self.currency)


def sum_money(items: Iterable[Money], currency: str) -> Money:
    total = Money(ZERO, currency)
    for item in items:
        total = total + item
    return total


def largest_remainder(
    total: Decimal, weights: Sequence[tuple[str, Decimal]], *, scale: int = 2
) -> dict[str, Decimal]:
    """Split ``total`` proportionally to ``weights`` at ``scale`` decimal places.

    Uses the largest-remainder method with a stable tie-breaker (the recipient key, ascending) so the parts
    always sum exactly to ``total`` rounded to ``scale``. ``total`` must already be representable at ``scale``.
    Zero or empty total weight raises: the caller decides what stays unassigned.
    """
    quantum = Decimal(1).scaleb(-scale)
    if total != total.quantize(quantum):
        raise MoneyError(f"total {total} has more precision than the allocation scale {scale}")
    weight_sum = sum((w for _, w in weights), ZERO)
    if weight_sum <= 0:
        raise MoneyError("zero total weight")
    if any(w < 0 for _, w in weights):
        raise MoneyError("negative allocation weight")
    units = int((total / quantum).to_integral_value())
    raw = {key: Decimal(units) * w / weight_sum for key, w in weights}
    floors = {key: int(v.to_integral_value(rounding=ROUND_DOWN)) for key, v in raw.items()}
    remaining = units - sum(floors.values())
    order = sorted(raw, key=lambda k: (-(raw[k] - floors[k]), k))
    for key in order[:remaining]:
        floors[key] += 1
    return {key: Decimal(floors[key]) * quantum for key, _ in weights}
