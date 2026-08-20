import pytest

import osmosis as osmo


def test_create_uses_a_caller_supplied_temperature_schedule_as_constructor_arg():
    # CoilHeatingLowTempRadiantVarFlow takes (Model, Schedule) and rejects the
    # always-on schedule: its control temperature field wants Temperature limits.
    model = osmo.Model.new()
    control = model.create_constant_schedule(
        "Radiant Heating Control", 20.0, unit_type="Temperature"
    )

    coil = model.coil_heating_low_temp_radiant_var_flow.create(
        name="Radiant Heating Coil",
        heating_control_temperature_schedule=control,
    )

    assert coil.name == "Radiant Heating Coil"
    assert coil.heating_control_temperature_schedule.handle == control.handle


def test_create_ignores_none_schedule_kwargs_when_probing_constructors():
    model = osmo.Model.new()

    controller = model.controller_outdoor_air.create(
        name="OA Controller",
        minimum_outdoor_air_flow_rate=0.25,
    )

    assert controller.name == "OA Controller"


def test_create_reports_what_it_tried_when_no_constructor_fits():
    # WaterUseEquipment needs a definition; nothing in the fallback chain fits.
    model = osmo.Model.new()

    with pytest.raises(TypeError, match="could not be constructed") as exc:
        model.water_use_equipment.create(name="No Definition")

    assert "tried:" in str(exc.value)
