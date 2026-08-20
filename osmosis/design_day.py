"""Design days built from an EPW's ASHRAE design-conditions header.

EnergyPlus needs SizingPeriod:DesignDay objects before it will run a zone,
system, or plant sizing calculation, and autosized components are fatal without
one. Those design days normally come from the ``.ddy`` file shipped beside the
weather file — when that file isn't at hand, every EPW carries the same ASHRAE
numbers in its ``DESIGN CONDITIONS`` header line, which is what this module
reads. OpenStudio's own ``EpwFile.designConditions()`` refuses any header whose
field count doesn't match the vintage it was built against (a 2025 ASHRAE header
has 81 fields where it expects 69), so the parsing here is deliberately anchored
on the ``Heating`` / ``Cooling`` keywords instead of absolute positions.
"""

from __future__ import annotations

from pathlib import Path

import openstudio

from .base import OsmObject

# Offsets from the "Heating" / "Cooling" keywords in the DESIGN CONDITIONS line.
# This block ordering has been stable across the 2009-2025 ASHRAE vintages.
_HEATING = {"month": 1, "dry_bulb_99_6": 2, "wind_speed": 14, "wind_direction": 15}
_COOLING = {
    "month": 1,
    "dry_bulb_range": 2,
    "dry_bulb_0_4": 3,
    "wet_bulb_0_4": 4,
    "wind_speed": 15,
    "wind_direction": 16,
}

# Used when the header stops short of the wind fields; ASHRAE-typical values.
_DEFAULT_WIND_SPEED = 4.9
_DEFAULT_WIND_DIRECTION = 0.0


def read_design_conditions(epw_path: str | Path) -> dict:
    """Return the ASHRAE design conditions in an EPW header.

    Keys: ``heating`` and ``cooling`` dicts of the fields in ``_HEATING`` /
    ``_COOLING``, plus ``city`` and ``elevation``.

    Raises:
        ValueError: when the file has no parseable DESIGN CONDITIONS line.
    """
    epw_path = Path(epw_path)
    line = _design_conditions_line(epw_path)
    fields = [field.strip() for field in line.split(",")]

    city, elevation = _location(epw_path)
    conditions = {"city": city, "elevation": elevation}
    for key, keyword, offsets in (
        ("heating", "Heating", _HEATING),
        ("cooling", "Cooling", _COOLING),
    ):
        conditions[key] = _block(fields, keyword, offsets, epw_path)
    return conditions


def add_design_days_from_epw(
    model,
    epw_path: str | Path | None = None,
    *,
    heating: bool = True,
    cooling: bool = True,
    clear_existing: bool = False,
) -> list:
    """Create ASHRAE heating/cooling design days from an EPW header.

    Args:
        model: Osmosis Model to add the design days to.
        epw_path: EPW to read. Defaults to the model's own weather file.
        heating: Create the 99.6% heating design day.
        cooling: Create the 0.4% cooling design day.
        clear_existing: Remove the model's current design days first, so
            repeated calls don't stack duplicates.

    Returns:
        The created design days, wrapped.

    Raises:
        ValueError: when no EPW is given and the model has no weather file, or
            the EPW header can't be parsed.
    """
    from .registry import wrap

    epw_path = _resolve_epw_path(model, epw_path)
    conditions = read_design_conditions(epw_path)
    raw_model = OsmObject.unwrap(model)

    if clear_existing:
        for existing in raw_model.getDesignDays():
            existing.remove()

    created = []
    if heating:
        created.append(_heating_design_day(raw_model, conditions))
    if cooling:
        created.append(_cooling_design_day(raw_model, conditions))
    return [wrap(day) for day in created]


def _heating_design_day(raw_model, conditions: dict):
    values = conditions["heating"]
    dry_bulb = values["dry_bulb_99_6"]
    day = _design_day(
        raw_model,
        name=f"{conditions['city']} Htg 99.6% Condns DB",
        dry_bulb=dry_bulb,
        dry_bulb_range=0.0,
        # A heating design day is defined at saturation: wet bulb == dry bulb.
        wet_bulb=dry_bulb,
        month=values["month"],
        day_type="WinterDesignDay",
        sky_clearness=0.0,
        conditions=conditions,
        wind=values,
    )
    return day


def _cooling_design_day(raw_model, conditions: dict):
    values = conditions["cooling"]
    return _design_day(
        raw_model,
        name=f"{conditions['city']} Clg 0.4% Condns DB=>MCWB",
        dry_bulb=values["dry_bulb_0_4"],
        dry_bulb_range=values["dry_bulb_range"],
        wet_bulb=values["wet_bulb_0_4"],
        month=values["month"],
        day_type="SummerDesignDay",
        sky_clearness=1.0,
        conditions=conditions,
        wind=values,
    )


def _design_day(
    raw_model,
    *,
    name: str,
    dry_bulb: float,
    dry_bulb_range: float,
    wet_bulb: float,
    month: int,
    day_type: str,
    sky_clearness: float,
    conditions: dict,
    wind: dict,
):
    day = openstudio.model.DesignDay(raw_model)
    day.setName(name)
    day.setMaximumDryBulbTemperature(dry_bulb)
    day.setDailyDryBulbTemperatureRange(dry_bulb_range)
    day.setHumidityConditionType("WetBulb")
    day.setWetBulbOrDewPointAtMaximumDryBulb(wet_bulb)
    day.setBarometricPressure(_barometric_pressure(conditions["elevation"]))
    day.setWindSpeed(wind.get("wind_speed") or _DEFAULT_WIND_SPEED)
    day.setWindDirection(
        _DEFAULT_WIND_DIRECTION
        if wind.get("wind_direction") is None
        else wind["wind_direction"]
    )
    day.setDayOfMonth(21)
    day.setMonth(int(month))
    day.setDayType(day_type)
    day.setSolarModelIndicator("ASHRAEClearSky")
    day.setSkyClearness(sky_clearness)
    return day


def _block(fields: list[str], keyword: str, offsets: dict, epw_path: Path) -> dict:
    try:
        start = fields.index(keyword)
    except ValueError:
        raise ValueError(
            f"'{keyword}' block missing from the DESIGN CONDITIONS line of "
            f"'{epw_path}'. Import design days from the matching .ddy file instead."
        ) from None

    values = {}
    for key, offset in offsets.items():
        index = start + offset
        values[key] = _number(fields[index]) if index < len(fields) else None

    required = [key for key in offsets if not key.startswith("wind")]
    missing = [key for key in required if values[key] is None]
    if missing:
        raise ValueError(
            f"The {keyword.lower()} design conditions in '{epw_path}' are missing "
            f"{', '.join(missing)}. Import design days from the matching .ddy file "
            "instead."
        )
    return values


def _design_conditions_line(epw_path: Path) -> str:
    with open(epw_path, "r", encoding="latin-1") as epw:
        # The header is the first eight lines; DESIGN CONDITIONS is normally
        # second, but read a few in case a file carries extra comment rows.
        for _, line in zip(range(8), epw):
            if line.startswith("DESIGN CONDITIONS"):
                return line.strip()
    raise ValueError(
        f"'{epw_path}' has no DESIGN CONDITIONS header line, so design days "
        "can't be derived from it. Import them from a .ddy file instead."
    )


def _resolve_epw_path(model, epw_path) -> Path:
    if epw_path is not None:
        path = Path(epw_path)
        if not path.is_file():
            raise ValueError(f"Weather file not found: '{path}'.")
        return path

    weather_file = getattr(model, "weather_file", None)
    path = getattr(weather_file, "path", None) if weather_file is not None else None
    if path is None or not Path(path).is_file():
        raise ValueError(
            "This model has no readable weather file, so pass the EPW explicitly: "
            "model.add_design_days(epw_path)."
        )
    return Path(path)


def _location(epw_path: Path) -> tuple[str, float]:
    """City and elevation from the EPW LOCATION line.

    Read here rather than through ``EpwFile`` so a header this module can still
    make sense of isn't lost to the SDK refusing the file as a whole.
    """
    with open(epw_path, "r", encoding="latin-1") as epw:
        for line in epw:
            if not line.startswith("LOCATION"):
                continue
            fields = [field.strip() for field in line.split(",")]
            city = fields[1] if len(fields) > 1 and fields[1] else epw_path.stem
            elevation = _number(fields[9]) if len(fields) > 9 else None
            return city, elevation or 0.0
    return epw_path.stem, 0.0


def _barometric_pressure(elevation: float) -> float:
    """Site pressure in Pa from elevation (ASHRAE Fundamentals ch.1 eq.3)."""
    return 101325.0 * (1.0 - 2.25577e-5 * float(elevation)) ** 5.2559


def _number(field: str) -> float | None:
    try:
        return float(field)
    except (TypeError, ValueError):
        return None
