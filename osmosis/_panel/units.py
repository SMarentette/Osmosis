"""SI/IP conversion driven by IddField unit metadata."""
from __future__ import annotations

import pandas as pd

# Fallback table for environments where openstudio.createQuantity is unavailable.
# Key: (from_unit, to_unit), value: multiplier (value * mult = converted).
_FALLBACK: dict[tuple[str, str], float] = {
    ("m3/s", "cfm"):        2118.88,
    ("W/m2", "W/ft2"):      0.092903,
    ("m2", "ft2"):          10.7639,
    ("m", "ft"):            3.28084,
    ("W/(m3/s)", "W/cfm"):  1.0 / 2118.88,
    ("C", "F"):             None,     # handled specially below
}


def convert(value: float, from_u: str, to_u: str) -> float:
    """Convert value between unit strings using OpenStudio SDK, falling back to a table."""
    try:
        import openstudio
        q = openstudio.createQuantity(float(value), from_u)
        if q.is_initialized():
            r = openstudio.convert(q.get(), to_u)
            if r.is_initialized():
                return r.get().value()
    except Exception:
        pass

    # Celsius ↔ Fahrenheit special case
    if from_u == "C" and to_u == "F":
        return float(value) * 9.0 / 5.0 + 32.0
    if from_u == "F" and to_u == "C":
        return (float(value) - 32.0) * 5.0 / 9.0

    key = (from_u, to_u)
    if key in _FALLBACK and _FALLBACK[key] is not None:
        return float(value) * _FALLBACK[key]
    rev = (to_u, from_u)
    if rev in _FALLBACK and _FALLBACK[rev] is not None:
        return float(value) / _FALLBACK[rev]
    return float(value)


def to_ip(value: float, si_unit: str, ip_unit: str) -> float:
    return convert(value, si_unit, ip_unit)


def to_si(value: float, si_unit: str, ip_unit: str) -> float:
    return convert(value, ip_unit, si_unit)


def apply_unit_conversion(
    df: pd.DataFrame,
    meta: dict,
    current_units: str,
    target_units: str,
) -> pd.DataFrame:
    """Convert numeric-unit columns from current_units to target_units.

    Unit conversions are affine (``out = scale*in + offset``; offset is only
    nonzero for temperature). We derive ``scale``/``offset`` from two SDK calls
    per column, then apply them vectorized with pandas — instead of one SDK
    call per cell, which is slow on large tables.
    """
    if current_units == target_units:
        return df
    df = df.copy()
    for i, m in meta.items():
        col = f"field_{i}"
        if col not in df.columns or not m.si_unit or not m.ip_unit:
            continue
        if target_units == "IP":
            from_u, to_u = m.si_unit, m.ip_unit
        else:
            from_u, to_u = m.ip_unit, m.si_unit

        offset = convert(0.0, from_u, to_u)
        scale = convert(1.0, from_u, to_u) - offset
        if scale == 0:                       # unrecognized / non-scalable unit
            continue

        nums = pd.to_numeric(df[col], errors="coerce")
        mask = nums.notna()
        if not mask.any():
            continue
        converted = (nums[mask] * scale + offset).map(_fmt_num)
        df.loc[mask, col] = converted
    return df


def _fmt_num(v: float) -> str:
    """Compact numeric string: drop trailing .0, cap noise at 6 sig figs."""
    try:
        if v == int(v):
            return str(int(v))
    except (ValueError, OverflowError):
        pass
    return f"{v:.6g}"
