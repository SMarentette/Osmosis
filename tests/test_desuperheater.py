import pytest

import osmosis as osmo


def _model_with_dx():
    model = osmo.Model.new()
    dx = model.coil_cooling_dx_single_speed.create(name="DX Coil", rated_cop=3.0)
    return model, dx


def test_create_builds_its_own_temperature_setpoint_schedule():
    # The SDK constructor needs a Temperature-limited schedule; the always-on
    # schedule the manager falls back to for other types is rejected outright.
    model, dx = _model_with_dx()

    coil = model.coil_water_heating_desuperheater.create(
        name="Pool Desuperheater",
        heating_source=dx,
    )

    assert isinstance(coil, osmo.CoilWaterHeatingDesuperheater)
    assert coil.name == "Pool Desuperheater"
    assert coil.setpoint_temperature == pytest.approx(
        osmo.CoilWaterHeatingDesuperheater.DEFAULT_SETPOINT_TEMPERATURE
    )
    limits = coil.raw.setpointTemperatureSchedule().scheduleTypeLimits().get()
    assert limits.unitType() == "Temperature"
    assert coil.heating_source.handle == dx.handle


def test_create_accepts_setpoint_temperature_and_heat_rejection_target():
    model, dx = _model_with_dx()
    tank = model.water_heater_mixed.create(name="Pool Tank")

    coil = model.coil_water_heating_desuperheater.create(
        name="Pool Desuperheater",
        heating_source=dx,
        heat_rejection_target=tank,
        setpoint_temperature=30.0,
        rated_heat_reclaim_recovery_efficiency=0.25,
    )

    assert coil.setpoint_temperature == pytest.approx(30.0)
    assert coil.heat_rejection_target.handle == tank.handle
    assert coil.rated_heat_reclaim_recovery_efficiency == pytest.approx(0.25)


def test_setpoint_temperature_setter_updates_the_schedule():
    model, dx = _model_with_dx()
    coil = model.coil_water_heating_desuperheater.create(name="D", heating_source=dx)

    coil.setpoint_temperature = 35.0

    assert coil.setpoint_temperature == pytest.approx(35.0)
    assert coil.raw.setpointTemperatureSchedule().to_ScheduleConstant().get().value() == (
        pytest.approx(35.0)
    )


def test_create_rejects_a_schedule_with_wrong_type_limits():
    model, dx = _model_with_dx()

    with pytest.raises(ValueError, match="Temperature type limits"):
        model.coil_water_heating_desuperheater.create(
            name="D",
            heating_source=dx,
            setpoint_temperature_schedule=model.raw.alwaysOnDiscreteSchedule(),
        )


def test_plant_loop_rejection_points_at_the_water_heater_route():
    model, dx = _model_with_dx()
    loop = model.plant_loop.create(name="Pool Water Loop")
    coil = model.coil_water_heating_desuperheater.create(name="D", heating_source=dx)

    with pytest.raises(ValueError, match="rejects heat into a water heater"):
        loop.add_demand(coil)


def test_create_warns_when_the_tank_setpoint_would_disable_reclaim():
    # E+ reclaims only below the cut-in (setpoint - dead band); a tank held at or
    # above it silently disables the coil for the whole run.
    model, dx = _model_with_dx()
    tank = model.water_heater_mixed.create(
        name="Pool Tank",
        setpoint_temperature_schedule=model.create_constant_schedule(
            "Tank Setpoint", 27.0, unit_type="Temperature"
        ),
    )

    with pytest.warns(UserWarning, match="cut-in temperature"):
        model.coil_water_heating_desuperheater.create(
            name="Too Low",
            heating_source=dx,
            heat_rejection_target=tank,
            setpoint_temperature=30.0,
        )


def test_create_stays_quiet_when_the_cut_in_clears_the_tank_setpoint(recwarn):
    model, dx = _model_with_dx()
    tank = model.water_heater_mixed.create(
        name="Pool Tank",
        setpoint_temperature_schedule=model.create_constant_schedule(
            "Tank Setpoint", 27.0, unit_type="Temperature"
        ),
    )

    # setpoint 35 - dead band 5 = cut-in 30, above the tank's 27.
    model.coil_water_heating_desuperheater.create(
        name="OK", heating_source=dx, heat_rejection_target=tank, setpoint_temperature=35.0
    )
    # ...and a tighter dead band buys the same clearance from a lower setpoint.
    model.coil_water_heating_desuperheater.create(
        name="Tight Band",
        heating_source=dx,
        heat_rejection_target=tank,
        setpoint_temperature=30.0,
        dead_band_temperature_difference=2.0,
    )

    assert [w for w in recwarn if "cut-in" in str(w.message)] == []


def test_add_to_heat_rejection_target_chains_and_validates():
    model, dx = _model_with_dx()
    tank = model.water_heater_mixed.create(name="Pool Tank")
    coil = model.coil_water_heating_desuperheater.create(name="D", heating_source=dx)

    returned = coil.add_to_heat_rejection_target(tank)

    assert returned is coil
    assert coil.heat_rejection_target.handle == tank.handle

    with pytest.raises(ValueError, match="must be a water heater"):
        coil.add_to_heat_rejection_target(dx)
