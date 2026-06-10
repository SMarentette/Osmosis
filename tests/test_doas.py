import openstudio
import pytest

import osmosis as osmo
from osmosis.loop_diagram import (
    _ellipsize,
    _wrap_label,
    extract_air_loop,
    extract_doas,
    render_doas,
)


def _add_loop_with_oa(model, name):
    loop = model.air_loop.create(name=name)
    controller_oa = openstudio.model.ControllerOutdoorAir(model.raw)
    controller_mv = openstudio.model.ControllerMechanicalVentilation(model.raw)
    oa_system = openstudio.model.AirLoopHVACOutdoorAirSystem(model.raw)
    loop.add_outdoor_air(oa_system, controller_oa, controller_mv)
    return loop


def test_doas_create_builds_named_backing_oa_system():
    model = osmo.Model.new()

    doas = model.doas.create(name="DOAS-1")

    assert type(doas).__name__ == "AirLoopHVACDedicatedOutdoorAirSystem"
    assert doas.name == "DOAS-1"
    assert doas.oa_system.name == "DOAS-1 OA System"
    assert doas.supply_inlet_node is not None
    assert doas.supply_outlet_node is not None
    assert doas.relief_outlet_node is not None


def test_doas_create_accepts_existing_oa_system():
    model = osmo.Model.new()
    controller = openstudio.model.ControllerOutdoorAir(model.raw)
    oa_system = openstudio.model.AirLoopHVACOutdoorAirSystem(model.raw, controller)
    oa_system.setName("Custom OA System")

    doas = model.doas.create(name="DOAS-1", oa_system=oa_system)

    assert doas.oa_system.name == "Custom OA System"


def test_doas_reachable_through_full_snake_name():
    model = osmo.Model.new()

    doas = model.air_loop_hvac_dedicated_outdoor_air_system.create(name="DOAS-2")

    assert doas.name == "DOAS-2"
    assert model.doas.get_by_name("DOAS-2") is not None


def test_add_to_supply_orders_components_from_outdoor_air():
    model = osmo.Model.new()
    doas = model.doas.create(name="DOAS-1")
    clg = model.coil_cooling_dx_single_speed.create(name="Clg")
    htg = model.coil_heating_electric.create(name="Htg")
    fan = model.fan_system_model.create(name="Fan")

    result = doas.add_to_supply(clg, htg, fan)

    assert result is doas
    equipment = [
        str(comp.name)
        for comp in doas.supply_components
        if type(comp).__name__ != "Node"
    ]
    assert equipment == ["Clg", "Htg", "Fan"]
    assert [str(coil.name) for coil in doas.coils] == ["Clg", "Htg"]
    assert [str(fan_.name) for fan_ in doas.fans] == ["Fan"]


def test_add_air_loop_and_reverse_lookup_from_loop():
    model = osmo.Model.new()
    doas = model.doas.create(name="DOAS-1")
    loop_a = _add_loop_with_oa(model, "RTU-1")
    loop_b = _add_loop_with_oa(model, "RTU-2")

    doas.add_air_loop(loop_a, loop_b)

    assert [str(loop.name) for loop in doas.air_loops] == ["RTU-1", "RTU-2"]
    assert loop_a.dedicated_outdoor_air_system.name == "DOAS-1"
    assert loop_b.doas.name == "DOAS-1"


def test_add_air_loop_without_oa_system_raises():
    model = osmo.Model.new()
    doas = model.doas.create(name="DOAS-1")
    bare_loop = model.air_loop.create(name="No OA")

    with pytest.raises(ValueError, match="No OA"):
        doas.add_air_loop(bare_loop)


def test_remove_air_loop():
    model = osmo.Model.new()
    doas = model.doas.create(name="DOAS-1")
    loop = _add_loop_with_oa(model, "RTU-1")
    doas.add_air_loop(loop)

    doas.remove_air_loop(loop)

    assert doas.air_loops == []
    assert loop.doas is None


def test_doas_add_erv_attaches_heat_exchanger_without_pretreat_spm():
    model = osmo.Model.new()
    doas = model.doas.create(name="DOAS-1")

    erv = doas.add_erv(0.75, 0.60)

    assert type(erv).__name__ == "HeatExchangerAirToAirSensibleAndLatent"
    assert erv.name == "DOAS-1 ERV"
    chain = [type(comp).__name__ for comp in doas.supply_components]
    assert "HeatExchangerAirToAirSensibleAndLatent" in chain
    # No mixed/return air streams exist on a standalone OA system, so the
    # outdoor-air pretreat SPM must be skipped rather than crash.
    assert list(model.raw.getObjectsByType(
        openstudio.IddObjectType("OS:SetpointManager:OutdoorAirPretreat")
    )) == []


def test_air_loop_add_erv_still_attaches_pretreat_spm():
    model = osmo.Model.new()
    loop = _add_loop_with_oa(model, "Main Loop")

    loop.add_erv(0.70, 0.60)

    spms = model.raw.getObjectsByType(
        openstudio.IddObjectType("OS:SetpointManager:OutdoorAirPretreat")
    )
    assert len(spms) == 1


def test_doas_add_manager_targets_supply_outlet_node():
    model = osmo.Model.new()
    doas = model.doas.create(name="DOAS-1")
    # OpenStudio rejects setpoint managers on the outboard OA node itself, so
    # the DOAS needs at least one component for a distinct outlet node.
    doas.add_to_supply(model.fan_system_model.create(name="DOAS Fan"))
    schedule = model.create_constant_schedule(
        "DOAS SAT", 18.0, unit_type="Temperature"
    )
    spm = model.setpoint_manager_scheduled.create(
        name="DOAS SAT SPM", schedule=schedule.raw
    )

    doas.add_manager(spm)

    assert [str(mgr.name) for mgr in doas.setpoint_managers] == ["DOAS SAT SPM"]


def test_extract_doas_builds_supply_chain_and_air_loop_branches():
    model = osmo.Model.new()
    doas = model.doas.create(name="DOAS-1")
    doas.add_erv(0.75, 0.60)
    fan = model.fan_system_model.create(name="DOAS Fan")
    doas.add_to_supply(fan)
    doas.add_air_loop(
        _add_loop_with_oa(model, "RTU-1"),
        _add_loop_with_oa(model, "RTU-2"),
    )

    loop_model = extract_doas(doas.raw)

    assert loop_model.title == "DOAS-1"
    categories = [comp.category for comp in loop_model.supply]
    assert "erv" in categories
    assert "fan" in categories
    branch_cats = [branch[0].category for branch in loop_model.demand_branches]
    assert branch_cats == ["airloop", "airloop"]
    branch_names = [branch[0].name for branch in loop_model.demand_branches]
    assert branch_names == ["RTU-1", "RTU-2"]


def test_render_doas_produces_interactive_svg():
    model = osmo.Model.new()
    doas = model.doas.create(name="DOAS-1")
    doas.add_air_loop(_add_loop_with_oa(model, "RTU-1"))

    diagram = render_doas(doas.raw)
    html = diagram._repr_html_()

    assert "<svg" in str(diagram)
    assert "DOAS-1" in html
    assert "RTU-1" in html
    assert "To Air Loops" in html


def test_air_loop_diagram_shows_doas_at_outdoor_air_inlet():
    model = osmo.Model.new()
    doas = model.doas.create(name="DOAS-1")
    loop = _add_loop_with_oa(model, "RTU-1")
    doas.add_air_loop(loop)

    loop_model = extract_air_loop(loop.raw)

    assert loop_model.oa_node is not None
    assert loop_model.oa_node.category == "doas"
    assert loop_model.oa_node.name == "DOAS-1"
    assert loop_model.oa_node.type_label == "DOAS"


def test_air_loop_diagram_keeps_plain_node_without_doas():
    model = osmo.Model.new()
    loop = _add_loop_with_oa(model, "RTU-1")

    loop_model = extract_air_loop(loop.raw)

    assert loop_model.oa_node is not None
    assert loop_model.oa_node.category == "boundary"


def test_wrap_label_splits_long_words_and_ellipsizes():
    assert _wrap_label("69_ROOM_STORAGE Air Terminal", width=10, max_lines=2) == [
        "69_B107_WA",
        "REHOUSE…",
    ]
    assert _wrap_label("Fan", width=10, max_lines=2) == ["Fan"]
    assert _wrap_label("", width=10) == [""]
    for line in _wrap_label("Coil Cooling DX Single Speed", width=12, max_lines=2):
        assert len(line) <= 12


def test_ellipsize_clamps_to_width():
    assert _ellipsize("Short", 10) == "Short"
    assert _ellipsize("A very long label", 8) == "A very…"
    assert len(_ellipsize("A very long label", 8)) <= 8
