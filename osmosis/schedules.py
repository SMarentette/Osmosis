"""Convenience helpers for creating common schedules."""
from __future__ import annotations

from .model import Model
from .schedule_constant import ScheduleConstant
from .schedule_ruleset import ScheduleRuleset

HourWindow = tuple[int, int]


def create_daily_schedule(
    model: Model,
    name: str,
    hours: int,
) -> ScheduleRuleset:
    """Create a fractional daily ScheduleRuleset.

    Args:
        model: Osmosis model wrapper.
        name: Schedule name.
        hours: Whole number of on-hours per day. Schedules start at 06:00,
            wrap after midnight when needed, and are always on for 24+ hours.

    Returns:
        The created Osmosis ``ScheduleRuleset`` wrapper.
    """
    _validate_hours(hours)
    # Normalize 24.0 to 24: the hour boundaries end up in openstudio.Time, which
    # takes ints only.
    hours = int(hours)

    limits = model.schedule_type_limits.create(name=f"{name} Type Limits")
    limits.lower_limit_value = 0.0
    limits.upper_limit_value = 1.0
    limits.numeric_type = "Continuous"
    limits.unit_type = "Dimensionless"

    schedule = model.schedule_ruleset.create(name=name)
    schedule.schedule_type_limits = limits

    day_schedule = schedule.default_day_schedule
    day_schedule.clear_values()

    cursor = 0
    for start, end in _daily_windows(hours):
        if cursor < start:
            day_schedule.add_value(start, 0, 0.0)
        day_schedule.add_value(end, 0, 1.0)
        cursor = end

    if cursor < 24:
        day_schedule.add_value(24, 0, 0.0)

    return schedule


def create_ruleset_schedule(
    model: Model,
    name: str,
    default_value: float = 0.0,
    *,
    unit_type: str | None = None,
    lower_limit_value: float | None = 0.0,
    upper_limit_value: float | None = 1.0,
    numeric_type: str = "Continuous",
) -> ScheduleRuleset:
    """Create a constant-default ScheduleRuleset with optional type limits."""
    schedule = model.schedule_ruleset.create(name=name)
    day_schedule = schedule.default_day_schedule
    day_schedule.clear_values()
    day_schedule.add_value(24, 0, default_value)

    if any(
        item is not None
        for item in (unit_type, lower_limit_value, upper_limit_value, numeric_type)
    ):
        limits = model.schedule_type_limits.create(name=f"{name} Type Limits")
        if lower_limit_value is not None:
            limits.lower_limit_value = lower_limit_value
        if upper_limit_value is not None:
            limits.upper_limit_value = upper_limit_value
        if numeric_type is not None:
            limits.numeric_type = numeric_type
        if unit_type is not None:
            limits.unit_type = unit_type
        schedule.schedule_type_limits = limits

    return schedule


def create_constant_schedule(
    model: Model,
    name: str,
    value: float,
    *,
    unit_type: str | None = None,
    lower_limit_value: float | None = None,
    upper_limit_value: float | None = None,
    numeric_type: str = "Continuous",
) -> ScheduleConstant:
    """Create a constant schedule, optionally with schedule type limits.

    Use ``unit_type="Temperature"`` for schedules passed to
    ``SetpointManagerScheduled``.
    """
    schedule = model.schedule_constant.create(name=name)
    schedule.value = value

    if any(
        item is not None
        for item in (unit_type, lower_limit_value, upper_limit_value, numeric_type)
    ):
        limits = model.schedule_type_limits.create(name=f"{name} Type Limits")
        if lower_limit_value is not None:
            limits.lower_limit_value = lower_limit_value
        if upper_limit_value is not None:
            limits.upper_limit_value = upper_limit_value
        if numeric_type is not None:
            limits.numeric_type = numeric_type
        if unit_type is not None:
            limits.unit_type = unit_type
        schedule.schedule_type_limits = limits

    return schedule


def _validate_hours(hours: int) -> None:
    # A float carrying a whole number — 24.0, or anything that fell out of an
    # arithmetic expression — is a whole number. Reject 22.5, not 24.0.
    if isinstance(hours, bool) or not isinstance(hours, (int, float)):
        raise TypeError(f"hours must be a whole number; got {hours!r}.")
    if isinstance(hours, float) and not hours.is_integer():
        raise TypeError(
            f"hours must be a whole number of hours; got {hours!r}. Build the "
            "schedule day directly if you need part-hour windows."
        )
    if hours < 0:
        raise ValueError(f"hours must be zero or greater; got {hours}.")


def _daily_windows(hours: int, start_hour: int = 6) -> list[HourWindow]:
    if hours == 0:
        return []
    if hours >= 24:
        return [(0, 24)]

    end_hour = start_hour + hours
    if end_hour <= 24:
        return [(start_hour, end_hour)]

    return [(0, end_hour - 24), (start_hour, 24)]
