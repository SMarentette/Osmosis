"""SI ⇄ IP display conversion for the panel grid.

OpenStudio's IDD reports SI units (``C``, ``m3/s``, ``W/m2`` …) but leaves the
``ipUnits`` field empty for almost every field, and its ``QuantityConverter``
doesn't recognise the compound shorthand anyway. So we carry our own affine
table: ``ip = si * scale + offset`` (offset is only nonzero for temperature).

Only the *display* is converted — the model is always stored in SI (EnergyPlus
convention). Writeback converts IP edits back to SI before ``setString``.
"""
from __future__ import annotations

import pandas as pd

# si_unit → (ip_label, scale, offset);  ip_value = si_value * scale + offset.
SI_TO_IP: dict[str, tuple[str, float, float]] = {
    "C":            ("F", 1.8, 32.0),
    "deltaC":       ("deltaF", 1.8, 0.0),
    "m":            ("ft", 3.280839895, 0.0),
    "m2":           ("ft2", 10.76391042, 0.0),
    "m3":           ("ft3", 35.31466672, 0.0),
    "W":            ("Btu/h", 3.412141633, 0.0),
    "Pa":           ("inH2O", 0.00401474, 0.0),
    "m3/s-m2":      ("cfm/ft2", 196.8503150, 0.0),
    "m3/s-person":  ("cfm/person", 2118.880003, 0.0),
    "W/(m3/s)":     ("W/cfm", 4.719474432e-4, 0.0),
    "W/m2":         ("W/ft2", 0.09290304, 0.0),
    "W/K":          ("Btu/h-F", 1.895633976, 0.0),
    "W/m2-K":       ("Btu/h-ft2-F", 0.1761101839, 0.0),
    "m2-K/W":       ("h-ft2-F/Btu", 5.678263337, 0.0),
    "W/m-K":        ("Btu/h-ft-F", 0.5777893165, 0.0),
    "W/person":     ("Btu/h-person", 3.412141633, 0.0),
    "person/m2":    ("person/ft2", 0.09290304, 0.0),
    "m2/person":    ("ft2/person", 10.76391042, 0.0),
    "kg/m3":        ("lb/ft3", 0.06242796058, 0.0),
    "m/s":          ("ft/min", 196.8503937, 0.0),
    "J/kg":         ("Btu/lb", 4.299226139e-4, 0.0),
    "J/kg-K":       ("Btu/lb-F", 2.388458966e-4, 0.0),
}

# m3/s is a volume flow rate: air systems read in cfm, water loops in gpm.
# The IDD unit is identical for both, so disambiguate on the field label.
_M3S_AIR = ("cfm", 2118.880003, 0.0)
_M3S_WATER = ("gpm", 15850.32314, 0.0)


def ip_conversion(si_unit: str | None, label: str = "") -> tuple[str, float, float] | None:
    """Return ``(ip_label, scale, offset)`` for an SI unit, or None if no IP form.

    None means the field has no meaningful IP equivalent (dimensionless ratios,
    angles, fractions, …); the grid then keeps showing the SI unit/value.
    """
    if not si_unit:
        return None
    if si_unit == "m3/s":
        return _M3S_WATER if "water" in (label or "").lower() else _M3S_AIR
    return SI_TO_IP.get(si_unit)


def apply_unit_conversion(
    df: pd.DataFrame,
    meta: dict,
    current_units: str,
    target_units: str,
) -> pd.DataFrame:
    """Convert numeric-unit columns between SI and IP for display.

    Applied vectorized per column from the affine ``scale``/``offset`` so large
    tables stay fast. Non-numeric cells (blank, autosize, expressions) are left
    untouched.
    """
    if current_units == target_units:
        return df
    df = df.copy()
    for i, m in meta.items():
        col = f"field_{i}"
        if col not in df.columns:
            continue
        conv = ip_conversion(m.si_unit, m.label)
        if conv is None:
            continue
        _, scale, offset = conv
        if scale == 0:
            continue

        nums = pd.to_numeric(df[col], errors="coerce")
        mask = nums.notna()
        if not mask.any():
            continue
        if target_units == "IP":
            converted = nums[mask] * scale + offset
        else:
            converted = (nums[mask] - offset) / scale
        df.loc[mask, col] = converted.map(_fmt_num)
    return df


def ip_to_si(value: float, si_unit: str, label: str = "") -> float:
    """Convert a single IP-entered value back to SI for storage."""
    conv = ip_conversion(si_unit, label)
    if conv is None or conv[1] == 0:
        return float(value)
    _, scale, offset = conv
    return (float(value) - offset) / scale


def _fmt_num(v: float) -> str:
    """Compact numeric string: drop trailing .0, cap noise at 6 sig figs."""
    try:
        if v == int(v):
            return str(int(v))
    except (ValueError, OverflowError):
        pass
    return f"{v:.6g}"
