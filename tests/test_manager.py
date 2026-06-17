import osmosis as osmo
from osmosis.manager import ComponentManager


class FakeWrapper:
    def __init__(self, raw):
        self.raw = raw


class FakeConnectorSetter:
    def __init__(self, raw_model):
        self.raw_model = raw_model

    def setNumberofPeopleSchedule(self, value):
        self.number_of_people_schedule = value

    def setAllOutdoorAirinCooling(self, value):
        self.all_outdoor_air_in_cooling = value


def test_component_manager_create_supports_autosize_kwargs():
    model = osmo.Model.new()

    controller = model.controller_outdoor_air.create(
        name="OA Controller",
        minimum_outdoor_air_flow_rate="Autosize",
        maximum_outdoor_air_flow_rate="autosize",
    )

    assert controller.raw.isMinimumOutdoorAirFlowRateAutosized()
    assert controller.raw.isMaximumOutdoorAirFlowRateAutosized()


def test_component_manager_create_matches_lowercase_connector_setters():
    # The SDK setters keep connector words lowercase with no derivable rule:
    # setFractionofInputConvertedtoRadiantEnergy ("of"/"to") and
    # setFractionofRadiantEnergyIncidentonPeople ("of"/"on"). Normalized
    # matching resolves both without a hardcoded connector list.
    model = osmo.Model.new()

    rad = model.zone_hvac_high_temperature_radiant.create(
        name="Radiant",
        maximum_power_input=24000,
        fuel_type="Electricity",
        fraction_of_input_converted_to_radiant_energy=0.7,
        fraction_of_radiant_energy_incident_on_people=0.2,
        temperature_control_type="MeanAirTemperature",
    )

    assert rad.raw.fractionofInputConvertedtoRadiantEnergy() == 0.7
    assert rad.raw.fractionofRadiantEnergyIncidentonPeople() == 0.2


def test_component_manager_create_keeps_numeric_setter_kwargs():
    model = osmo.Model.new()

    controller = model.controller_outdoor_air.create(
        name="OA Controller",
        minimum_outdoor_air_flow_rate=0.25,
        maximum_outdoor_air_flow_rate=1.5,
    )

    assert controller.raw.minimumOutdoorAirFlowRate().get() == 0.25
    assert controller.raw.maximumOutdoorAirFlowRate().get() == 1.5


def test_controller_outdoor_air_can_configure_fixed_minimum_oa_and_dcv():
    model = osmo.Model.new()

    controller = model.controller_outdoor_air.create(
        name="OA Controller",
        economizer_minimum_limit_dry_bulb_temperature=10.0,
        economizer_maximum_limit_dry_bulb_temperature=20.0,
        economizer_maximum_limit_enthalpy=30000.0,
    )
    mech_vent = model.controller_mechanical_ventilation.create(name="MV Controller")
    controller.raw.setControllerMechanicalVentilation(mech_vent.raw)

    returned = controller.configure_fixed_minimum_outdoor_air()
    controller.set_demand_controlled_ventilation(True)

    assert returned is controller
    assert controller.minimum_limit_type == "FixedMinimum"
    assert not controller.raw.getEconomizerMinimumLimitDryBulbTemperature().is_initialized()
    assert not controller.raw.getEconomizerMaximumLimitDryBulbTemperature().is_initialized()
    assert not controller.raw.getEconomizerMaximumLimitEnthalpy().is_initialized()
    assert (
        controller.raw.minimumFractionofOutdoorAirSchedule().get().handle()
        == model.raw.alwaysOnDiscreteSchedule().handle()
    )
    assert (
        controller.raw.controllerMechanicalVentilation().demandControlledVentilation()
        is True
    )


def test_component_manager_create_uses_always_on_schedule_constructor_fallback():
    model = osmo.Model.new()

    terminal = model.air_terminal_single_duct_vav_no_reheat.create(
        name="VAV Terminal"
    )

    assert terminal.name == "VAV Terminal"
    assert terminal.raw.iddObjectType().valueDescription() == (
        "OS:AirTerminal:SingleDuct:VAV:NoReheat"
    )
    assert terminal.raw.availabilitySchedule().nameString() == "Always On Discrete"


def test_component_manager_create_supports_lowercase_connector_setters():
    model = osmo.Model.new()

    manager = model.setpoint_manager_outdoor_air_reset.create(
        name="HW Reset",
        setpoint_at_outdoor_low_temperature=60.0,
        setpoint_at_outdoor_high_temperature=30.0,
        outdoor_low_temperature=-20.0,
        outdoor_high_temperature=10.0,
    )

    assert manager.raw.setpointatOutdoorLowTemperature() == 60.0
    assert manager.raw.setpointatOutdoorHighTemperature() == 30.0
    assert manager.raw.outdoorLowTemperature() == -20.0
    assert manager.raw.outdoorHighTemperature() == 10.0


def test_component_manager_create_tries_connector_words_generically():
    manager = ComponentManager(object(), FakeConnectorSetter, FakeWrapper)

    wrapped = manager.create(
        number_of_people_schedule="People",
        all_outdoor_air_in_cooling=True,
    )

    assert wrapped.raw.number_of_people_schedule == "People"
    assert wrapped.raw.all_outdoor_air_in_cooling is True


def test_component_manager_resolves_eir_acronym_type_names():
    model = osmo.Model.new()

    chiller = model.chiller_electric_eir.create(
        name="Chiller 1",
        reference_cop=3.0,
        reference_capacity="autosize",
        reference_leaving_chilled_water_temperature=6.0,
        reference_entering_condenser_fluid_temperature=35.0,
    )

    assert type(chiller.raw).__name__ == "ChillerElectricEIR"
    assert chiller.name == "Chiller 1"
    assert chiller.raw.referenceCOP() == 3.0
    assert chiller.raw.isReferenceCapacityAutosized()


def test_component_manager_get_by_name_returns_matching_object():
    model = osmo.Model.new()
    model.schedule_ruleset.create("Unoccupied")
    target = model.schedule_ruleset.create("NECB-A-Fan")

    result = model.schedule_ruleset.get_by_name("NECB-A-Fan")

    assert result is not None
    assert result.handle == target.handle


def test_component_manager_require_by_name_raises_when_missing():
    model = osmo.Model.new()
    model.schedule_ruleset.create("NECB-A-Fan")

    try:
        model.schedule_ruleset.require_by_name("Missing Schedule")
    except KeyError as exc:
        assert "Missing Schedule" in str(exc)
    else:
        raise AssertionError("Expected KeyError")


def test_component_manager_create_uses_definition_kwarg_as_constructor():
    # WaterUseEquipment must be constructed from a WaterUseEquipmentDefinition;
    # a plain `definition=` kwarg (not just `*_definition`) drives that.
    model = osmo.Model.new()
    hw_def = model.water_use_equipment_definition.create(
        name="hw_def", peak_flow_rate=0.001, end_use_subcategory="DomesticHotWater"
    )

    hw_equip = model.water_use_equipment.create(name="hw_equip", definition=hw_def)

    assert hw_equip.name == "hw_equip"
    assert hw_equip.raw.waterUseEquipmentDefinition().handle() == hw_def.raw.handle()


def test_model_get_by_name_returns_concrete_wrapper_and_accepts_class():
    from osmosis import Space

    model = osmo.Model.new()
    space = model.space.create(name="My Space")

    by_str = model.get_by_name("Space", "My Space")
    by_cls = model.get_by_name(Space, "My Space")

    # Concrete Space wrapper either way (not a bare OsmObject).
    assert isinstance(by_str, Space)
    assert isinstance(by_cls, Space)
    assert by_cls.handle == space.handle
    assert model.require_by_name(Space, "My Space").handle == space.handle


def test_component_manager_create_unwraps_wrapped_setter_values():
    # Wrapped Osmosis objects passed as setter kwargs (space=<Space>) are
    # unwrapped to their raw SDK object for the SDK setter.
    model = osmo.Model.new()
    space = model.space.create(name="S1")
    hw_def = model.water_use_equipment_definition.create(name="d", peak_flow_rate=0.001)

    hw_equip = model.water_use_equipment.create(
        name="e", definition=hw_def, space=space
    )

    assert hw_equip.raw.space().is_initialized()
    assert hw_equip.raw.space().get().handle() == space.raw.handle()
