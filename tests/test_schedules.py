import pytest
import osmosis as osmo
from osmosis.base import OsmObject


def test_schedule_wrappers_use_base_getters_and_setters():
    model = osmo.Model.new()

    limits = model.schedule_type_limits.create("Fraction")
    limits.lower_limit_value = 0.0
    limits.upper_limit_value = 1.0
    limits.numeric_type = "Continuous"
    limits.unit_type = "Dimensionless"

    assert limits.lower_limit_value == 0.0
    assert limits.upper_limit_value == 1.0
    assert limits.numeric_type == "Continuous"
    assert limits.unit_type == "Dimensionless"

    constant = model.schedule_constant.create("Always On")
    constant.schedule_type_limits = limits
    constant.value = 1.0

    assert isinstance(constant.schedule_type_limits, OsmObject)
    assert constant.schedule_type_limits.handle == limits.handle
    assert constant.value == 1.0

    ruleset = model.schedule_ruleset.create("Office")
    ruleset.schedule_type_limits = limits

    assert isinstance(ruleset.default_day_schedule, OsmObject)
    assert ruleset.schedule_type_limits.handle == limits.handle

    rule = ruleset.add_rule("Weekdays")
    rule.apply_monday = True
    rule.apply_tuesday = True

    assert isinstance(rule.day_schedule, OsmObject)
    assert rule.apply_monday is True
    assert rule.apply_tuesday is True

    rule.day_schedule.schedule_type_limits = limits
    assert rule.day_schedule.schedule_type_limits.handle == limits.handle


def test_model_can_create_constant_temperature_schedule():
    model = osmo.Model.new()

    schedule = model.create_constant_schedule(
        "HW Setpoint",
        60.0,
        unit_type="Temperature",
    )

    assert schedule.name == "HW Setpoint"
    assert schedule.value == 60.0
    assert schedule.schedule_type_limits.unit_type == "Temperature"
    assert schedule.schedule_type_limits.numeric_type == "Continuous"


def _occupancy_ruleset(model):
    ruleset = model.schedule_ruleset.create("Occupancy")
    default = ruleset.default_day_schedule
    default.clear_values()
    default.add_value(8, 0, 0.1)
    default.add_value(18, 0, 0.9)
    default.add_value(24, 0, 0.2)
    weekend = ruleset.add_rule("Weekend")
    weekend.apply_saturday = True
    weekend.apply_sunday = True
    weekend.day_schedule.clear_values()
    weekend.day_schedule.add_value(24, 0, 0.0)
    return ruleset


def test_schedule_set_collects_and_shows_assigned_schedules():
    model = osmo.Model.new()
    occ = _occupancy_ruleset(model)
    lights = model.schedule_ruleset.create("Lights")

    schedule_set = osmo.DefaultScheduleSet(
        __import__("openstudio").model.DefaultScheduleSet(model.raw)
    )
    schedule_set.set_number_of_people_schedule(occ)
    schedule_set.set_lighting_schedule(lights)

    names = {s.name for s in schedule_set.assigned_schedules()}
    assert names == {"Occupancy", "Lights"}


def test_create_daily_schedule_accepts_a_whole_number_float():
    # Hours often arrive as 24.0 from a config value or an expression.
    model = osmo.Model.new()

    schedule = model.create_daily_schedule(name="Pump Schedule", hours=24.0)

    assert schedule.name == "Pump Schedule"


def test_create_daily_schedule_still_rejects_part_hours():
    model = osmo.Model.new()

    with pytest.raises(TypeError, match="part-hour"):
        model.create_daily_schedule(name="Half Hour", hours=22.5)


def test_model_collections_are_plain_lists_of_wrappers():
    from osmosis import Model, ScheduleRuleset, ThermalZone

    model = Model.new()
    model.create_ruleset_schedule("Occ")
    model.thermal_zone.create(name="Core")

    assert type(model.schedule_rulesets) is list
    assert isinstance(model.schedule_rulesets[0], ScheduleRuleset)
    assert isinstance(model.thermal_zones[0], ThermalZone)
    assert model.air_loops == model.plant_loops == model.schedule_constants == []
