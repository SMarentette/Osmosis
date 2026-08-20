import openstudio

import osmosis as osmo


def _zone_with_space(model, name):
    zone = model.thermal_zone.create(name=name)
    space = model.space.create(name=f"{name} Space")
    space.thermal_zone = zone
    return zone


def test_condenser_exposes_snake_case_properties_with_no_raw():
    # These fields have no custom wrapper — they go through OsmObject's
    # generic snake_case-to-setter mapping, which this pins down.
    model = osmo.Model.new()

    condenser = model.air_conditioner_variable_refrigerant_flow.create(name="VRF-1")
    condenser.rated_cooling_cop = 3.5
    condenser.rated_heating_cop = 3.2
    condenser.heat_pump_waste_heat_recovery = True
    condenser.minimum_outdoor_temperature_in_heating_mode = -20.0
    condenser.rated_total_cooling_capacity = "autosize"

    assert condenser.raw.ratedCoolingCOP() == 3.5
    assert condenser.raw.ratedHeatingCOP() == 3.2
    assert condenser.raw.heatPumpWasteHeatRecovery() is True
    assert condenser.raw.minimumOutdoorTemperatureinHeatingMode() == -20.0
    assert condenser.raw.isRatedTotalCoolingCapacityAutosized()


def test_condenser_add_terminal_attaches_to_the_refrigerant_circuit():
    model = osmo.Model.new()
    condenser = model.air_conditioner_variable_refrigerant_flow.create(name="VRF-1")
    terminal = model.zone_hvac_terminal_unit_variable_refrigerant_flow.create(
        name="Terminal"
    )

    condenser.add_terminal(terminal)

    assert len(condenser.raw.terminals()) == 1


def test_terminal_create_with_fan_uses_the_given_fan():
    model = osmo.Model.new()
    fan = model.fan_system_model.create(name="Custom Fan")

    terminal = model.zone_hvac_terminal_unit_variable_refrigerant_flow.create(
        name="Terminal", fan=fan
    )

    assert terminal.raw.supplyAirFan().nameString() == "Custom Fan"


def test_terminal_create_without_fan_uses_the_sdk_default():
    model = osmo.Model.new()

    terminal = model.zone_hvac_terminal_unit_variable_refrigerant_flow.create(
        name="Terminal"
    )

    # No fan/coil kwargs given -> plain single-argument constructor, which
    # still gives the terminal a default fan.
    assert terminal.raw.supplyAirFan() is not None


def test_zone_add_equipment_sets_priority_without_raw():
    model = osmo.Model.new()
    zone = _zone_with_space(model, "Z1")
    terminal = model.zone_hvac_terminal_unit_variable_refrigerant_flow.create(
        name="Terminal"
    )

    zone.add_equipment(terminal, cooling_priority=1, heating_priority=1)

    assert len(zone.equipment) == 1
    assert zone.raw.equipmentInCoolingOrder()[0].handle() == terminal.raw.handle()


def test_end_to_end_vrf_translates_cleanly():
    model = osmo.Model.new()
    zone = _zone_with_space(model, "Z1")

    condenser = model.air_conditioner_variable_refrigerant_flow.create(name="VRF-1")
    fan = model.fan_system_model.create(
        name="Z1 Terminal Fan",
        design_power_sizing_method="PowerPerFlow",
        electric_power_per_unit_flow_rate=125.0,
    )
    terminal = model.zone_hvac_terminal_unit_variable_refrigerant_flow.create(
        name="Z1 Terminal", fan=fan
    )
    condenser.add_terminal(terminal)
    zone.add_equipment(terminal, cooling_priority=1, heating_priority=1)

    forward_translator = openstudio.energyplus.ForwardTranslator()
    forward_translator.translateModel(model.raw)

    assert list(forward_translator.errors()) == []
