import openstudio
import osmosis as osmo


def test_model_plant_loops_returns_wrapped_plant_loops():
    model = osmo.Model.new()
    raw_plant_loop = openstudio.model.PlantLoop(model.raw)
    raw_plant_loop.setName("Heating Loop")

    plant_loop = model.plant_loops[0]

    assert type(plant_loop).__name__ == "PlantLoop"
    assert plant_loop.name == "Heating Loop"


def test_model_get_plant_loop_by_name_returns_matching_loop():
    model = osmo.Model.new()
    model.plant_loop.create(name="Low Temp Heating Loop")
    target_loop = model.plant_loop.create(name="High Temp Heating Loop")

    result = model.get_plant_loop_by_name("High Temp Heating Loop")

    assert result is not None
    assert result.handle == target_loop.handle


def test_model_get_by_name_accepts_type_names_and_collections():
    model = osmo.Model.new()
    target_loop = model.plant_loop.create(name="High Temp Heating Loop")
    target_schedule = model.schedule_ruleset.create("NECB-A-Fan")

    assert (
        model.get_by_name("plant_loop", "High Temp Heating Loop").handle
        == target_loop.handle
    )
    assert (
        model.get_by_name("PlantLoop", "High Temp Heating Loop").handle
        == target_loop.handle
    )
    assert (
        model.get_by_name(model.schedule_rulesets, "NECB-A-Fan").handle
        == target_schedule.handle
    )


def test_model_get_by_name_supports_case_insensitive_match():
    model = osmo.Model.new()
    target_loop = model.plant_loop.create(name="High Temp Heating Loop")

    result = model.get_by_name(
        "plant_loop",
        "high temp heating loop",
        case_sensitive=False,
    )

    assert result is not None
    assert result.handle == target_loop.handle


def test_model_require_by_name_raises_when_missing():
    model = osmo.Model.new()
    model.plant_loop.create(name="Heating Loop")

    try:
        model.require_by_name("plant_loop", "Cooling Loop")
    except KeyError as exc:
        assert "Cooling Loop" in str(exc)
    else:
        raise AssertionError("Expected KeyError")


def _model_with_named_surface(name):
    """A model holding one surface, which has no Osmosis collection manager."""
    model = osmo.Model.new()
    space = openstudio.model.Space(model.raw)
    vertices = openstudio.Point3dVector([
        openstudio.Point3d(0, 0, 0),
        openstudio.Point3d(0, 3, 0),
        openstudio.Point3d(3, 3, 0),
        openstudio.Point3d(3, 0, 0),
    ])
    surface = openstudio.model.Surface(vertices, model.raw)
    surface.setSpace(space)
    surface.setName(name)
    return model, surface


def test_model_get_by_name_finds_any_type_with_osm_object_wildcard():
    name = "109-POOL_SURFACE_-_SlabOnGrade_-_Down"
    model, surface = _model_with_named_surface(name)

    result = model.require_by_name(osmo.OsmObject, name)

    assert result.raw.handle() == surface.handle()
    assert type(result).__name__ == "Surface"
    assert model.get_by_name("*", name).raw.handle() == surface.handle()


def test_model_get_by_name_accepts_sdk_type_without_a_manager():
    name = "109-POOL_SURFACE_-_SlabOnGrade_-_Down"
    model, surface = _model_with_named_surface(name)

    for object_type in ("Surface", "OS:Surface", "surface", "surfaces"):
        result = model.get_by_name(object_type, name)
        assert result is not None, object_type
        assert result.raw.handle() == surface.handle(), object_type


def test_model_wildcard_lookup_reports_missing_name_without_a_type():
    model, _ = _model_with_named_surface("Slab")

    try:
        model.require_by_name(osmo.OsmObject, "No Such Object")
    except KeyError as exc:
        assert "No Such Object" in str(exc)
    else:
        raise AssertionError("Expected KeyError")


def test_model_get_by_name_still_rejects_unknown_types():
    model = osmo.Model.new()

    try:
        model.get_by_name("NotARealType", "anything")
    except AttributeError as exc:
        assert "NotARealType" in str(exc)
    else:
        raise AssertionError("Expected AttributeError")


def test_model_get_plant_loop_by_name_returns_none_when_missing():
    model = osmo.Model.new()
    model.plant_loop.create(name="Heating Loop")

    assert model.get_plant_loop_by_name("Cooling Loop") is None


def test_plant_loop_adds_supply_demand_and_manager_components():
    model = osmo.Model.new()
    loop = model.plant_loop.create(name="Heating Loop")
    pump = model.pump_variable_speed.create(name="Heating Pump")
    boiler = model.boiler_hot_water.create(name="Heating Boiler")
    coil = model.coil_heating_water.create(name="AHU Heating Coil")
    manager = model.setpoint_manager_outdoor_air_reset.create(name="HW Reset")

    result = loop.add_supply(pump, boiler).add_demand(coil).add_manager(manager)

    assert result is loop
    assert any(component.name == "Heating Pump" for component in loop.supply_components)
    assert any(component.name == "Heating Boiler" for component in loop.supply_components)
    assert any(component.name == "AHU Heating Coil" for component in loop.demand_components)
    assert [manager.name for manager in loop.setpoint_managers] == ["HW Reset"]


def test_plant_loop_mermaid_shows_supply_managers_and_demand():
    model = osmo.Model.new()
    loop = model.plant_loop.create(name="Heating Loop")
    loop.add_supply(model.pump_variable_speed.create(name="Heating Pump"))
    loop.add_demand(model.coil_heating_water.create(name="AHU Heating Coil"))
    loop.add_manager(
        model.setpoint_manager_outdoor_air_reset.create(name="HW Reset")
    )

    diagram = loop._build_mermaid()

    assert "graph LR" in diagram
    assert 'subgraph SUPPLY ["Supply Side"]' in diagram
    assert 'subgraph MGRS ["Managers"]' in diagram
    assert 'subgraph DEMAND ["Demand Side"]' in diagram
    assert "Pump Variable Speed<br/>Heating Pump" in diagram
    assert "Coil Heating Water<br/>AHU Heating Coil" in diagram
    assert "Setpoint Manager Outdoor Air Reset<br/>HW Reset" in diagram
    assert "SO --> DI" in diagram
    assert "DO -. return .-> SI" in diagram
