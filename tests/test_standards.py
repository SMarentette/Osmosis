import osmosis as osmo
from osmosis import (
    Standards,
    SpaceTemplates,
    ScheduleTemplates,
    VentilationStandard,
    VentilationTemplate,
)
from osmosis.convert import Convert


def test_enums_generated_from_databases():
    # Standards is the fixed code/version list.
    assert Standards.NECB_2020.source == "NECB"
    assert Standards.NECB_2020.version == "2020"
    assert Standards.ASHRAE_90_1_2019.source == "ASHRAE"

    # SpaceTemplates / ScheduleTemplates come from the catalogs.
    assert len(list(SpaceTemplates)) > 50
    # NECB schedule members keep their NECB- prefix (no double "NECB").
    assert hasattr(ScheduleTemplates, "NECB_A_OCCUPANCY")
    assert ScheduleTemplates.NECB_A_OCCUPANCY.value == ("NECB", "NECB-A-Occupancy")


def test_load_necb_space_template_builds_loads():
    model = osmo.Model.new()
    st = model.load_space_template(
        Standards.NECB_2020, SpaceTemplates.STORAGE_ROOM_5_M2
    )
    raw = st.raw

    assert st.name == "Storage room < 5 m2"
    assert raw.standardsSpaceType().get() == "Storage room < 5 m2"

    # 0.510967 W/ft2 -> ~5.5 W/m2
    lpd = raw.lights()[0].lightsDefinition().wattsperSpaceFloorArea().get()
    assert abs(lpd - 5.5) < 0.05
    assert len(raw.people()) == 1
    assert len(raw.electricEquipment()) == 1


def test_necb_dhw_load_stored_as_additional_property():
    model = osmo.Model.new()
    st = model.load_space_template(
        Standards.NECB_2020, SpaceTemplates.STORAGE_ROOM_5_M2_100_M2
    )
    # NECB dhw_w_per_occ for this template is 300 W/person
    assert st.dhw_load == 300.0
    assert "dhw_w_per_person" in st.additional_properties
    # represented as metadata, not a HotWaterEquipment load object
    assert len(model.raw.getHotWaterEquipments()) == 0

    st.dhw_load = None
    assert st.dhw_load is None


def test_dhw_load_setter_and_getter_standalone():
    model = osmo.Model.new()
    st = model.add_space_type(name="Custom")
    assert st.dhw_load is None
    st.dhw_load = 42.0
    assert st.dhw_load == 42.0


def test_sb10_overrides_lighting_for_necb():
    model = osmo.Model.new()
    plain = model.load_space_template(
        Standards.NECB_2020, SpaceTemplates.STORAGE_ROOM_5_M2, name="plain"
    )
    sb10 = model.load_space_template(
        Standards.NECB_2020, SpaceTemplates.STORAGE_ROOM_5_M2,
        sb_10=True, name="sb10",
    )
    plain_lpd = plain.raw.lights()[0].lightsDefinition().wattsperSpaceFloorArea().get()
    sb10_lpd = sb10.raw.lights()[0].lightsDefinition().wattsperSpaceFloorArea().get()
    assert sb10_lpd != plain_lpd


def test_ashrae_lighting_is_version_sensitive():
    older_model = osmo.Model.new()
    newer_model = osmo.Model.new()
    older = older_model.load_space_template(
        Standards.ASHRAE_90_1_2004, SpaceTemplates.CONFERENCE_MEETING_MULTIPURPOSE
    )
    newer = newer_model.load_space_template(
        Standards.ASHRAE_90_1_2019, SpaceTemplates.CONFERENCE_MEETING_MULTIPURPOSE
    )
    older_lpd = older.raw.lights()[0].lightsDefinition().wattsperSpaceFloorArea().get()
    newer_lpd = newer.raw.lights()[0].lightsDefinition().wattsperSpaceFloorArea().get()
    # 90.1 lighting allowances tightened over time.
    assert older_lpd > newer_lpd


def test_create_schedule_set_assigns_by_category():
    model = osmo.Model.new()
    schedule_set = model.create_schedule_set(
        name="NECB A",
        schedules=[
            ScheduleTemplates.NECB_A_OCCUPANCY,
            ScheduleTemplates.NECB_A_LIGHTING,
            ScheduleTemplates.NECB_A_FAN,
        ],
    )
    raw = schedule_set.raw
    assert raw.numberofPeopleSchedule().get().name().get() == "NECB-A-Occupancy"
    assert raw.lightingSchedule().get().name().get() == "NECB-A-Lighting"
    # Fan has no DefaultScheduleSet slot, but the ruleset is still built.
    assert model.schedule_ruleset.get_by_name("NECB-A-Fan") is not None


def test_occupancy_schedule_has_rules_and_hourly_default():
    model = osmo.Model.new()
    model.create_schedule_set(
        name="x", schedules=[ScheduleTemplates.NECB_A_OCCUPANCY]
    )
    ruleset = model.schedule_ruleset.get_by_name("NECB-A-Occupancy").raw
    assert len(ruleset.scheduleRules()) >= 1
    assert len(ruleset.defaultDaySchedule().values()) == 24


def test_necb_group_collects_set_schedules():
    group = ScheduleTemplates.necb_group("A")
    names = {m.value[1] for m in group}
    assert names == {
        "NECB-A-Occupancy",
        "NECB-A-Lighting",
        "NECB-A-Electric-Equipment",
        "NECB-A-Service Water Heating",
    }
    # accepts prefixed forms too
    assert ScheduleTemplates.necb_group("NECB-A") == group
    assert ScheduleTemplates.necb_group("NECB_A") == group


def test_create_schedule_set_from_group_fills_all_slots():
    model = osmo.Model.new()
    ss = model.create_schedule_set("NECB A", ScheduleTemplates.necb_group("A")).raw
    assert ss.numberofPeopleSchedule().get().name().get() == "NECB-A-Occupancy"
    assert ss.lightingSchedule().get().name().get() == "NECB-A-Lighting"
    assert ss.electricEquipmentSchedule().get().name().get() == "NECB-A-Electric-Equipment"
    assert ss.hotWaterEquipmentSchedule().get().name().get() == "NECB-A-Service Water Heating"


def test_later_schedule_overrides_same_slot():
    model = osmo.Model.new()
    ss = model.create_schedule_set(
        "NECB A",
        [*ScheduleTemplates.necb_group("A"), ScheduleTemplates.NECB_B_LIGHTING],
    ).raw
    assert ss.lightingSchedule().get().name().get() == "NECB-B-Lighting"
    # the overridden NECB-A lighting is dropped, not built
    built = [
        s for s in model.raw.getScheduleRulesets()
        if s.name().get() == "NECB-A-Lighting"
    ]
    assert built == []


def test_load_space_template_list_and_schedule_set():
    model = osmo.Model.new()
    schedule_set = model.create_schedule_set(
        "NECB A", ScheduleTemplates.necb_group("A")
    )
    result = model.load_space_template(
        Standards.NECB_2020,
        templates=[
            SpaceTemplates.STORAGE_GARAGE_INTERIOR,
            SpaceTemplates.STORAGE_ROOM_5_M2,
        ],
        schedule_set=schedule_set,
    )
    assert isinstance(result, list) and len(result) == 2
    for st in result:
        dss = st.raw.defaultScheduleSet()
        assert dss.is_initialized()
        assert dss.get().name().get() == "NECB A"

    # a single template still returns a single SpaceType
    one = model.load_space_template(
        Standards.NECB_2020, SpaceTemplates.STORAGE_ROOM_5_M2,
        schedule_set=schedule_set, name="Solo",
    )
    assert not isinstance(one, list)
    assert one.raw.defaultScheduleSet().get().name().get() == "NECB A"


def test_ventilation_standard_enum_years():
    years = [s.year for s in VentilationStandard]
    assert years == ["1999", "2004", "2007", "2010", "2013", "2016", "2019", "2022"]
    assert VentilationStandard.ASHRAE_62_1_2019.year == "2019"


def test_ventilation_templates_generated():
    assert len(list(VentilationTemplate)) > 100
    assert hasattr(VentilationTemplate, "OFFICES_OFFICE_SPACE")


def test_load_ventilation_template_builds_dsoa():
    model = osmo.Model.new()
    spec = model.load_ventilation_template(
        VentilationStandard.ASHRAE_62_1_2019,
        VentilationTemplate.OFFICES_OFFICE_SPACE,
    )
    raw = spec.raw
    assert raw.outdoorAirMethod() == "Sum"
    # ASHRAE 62.1 office: 5 cfm/person, 0.06 cfm/ft2
    expected_person = 5.0 * Convert.CFM_TO_M3_PER_SECOND
    expected_area = 0.06 * Convert.CFM_FT2_TO_M3_S_M2
    assert abs(raw.outdoorAirFlowperPerson() - expected_person) < 1e-6
    assert abs(raw.outdoorAirFlowperFloorArea() - expected_area) < 1e-6


def test_load_ventilation_template_accepts_string_and_assigns_to_space():
    model = osmo.Model.new()
    spec = model.load_ventilation_template(
        VentilationStandard.ASHRAE_62_1_2022, "Offices - Office space"
    )
    space = model.add_space_type(name="Office")  # SpaceType accepts a DSOA too
    # assignment via the Space wrapper API is exercised through a real space
    import openstudio
    sp = osmo.Space(openstudio.model.Space(model.raw))
    sp.outdoor_air_definition = spec
    assert sp.outdoor_air_definition is not None


def test_load_ventilation_template_unknown_raises():
    model = osmo.Model.new()
    try:
        model.load_ventilation_template(
            VentilationStandard.ASHRAE_62_1_2019, "no such space"
        )
    except KeyError as exc:
        assert "No ventilation template" in str(exc)
    else:
        raise AssertionError("expected KeyError")


def test_schedules_are_reused_by_name():
    model = osmo.Model.new()
    model.create_schedule_set(name="a", schedules=[ScheduleTemplates.NECB_A_LIGHTING])
    model.create_schedule_set(name="b", schedules=[ScheduleTemplates.NECB_A_LIGHTING])
    matches = [
        s for s in model.raw.getScheduleRulesets()
        if s.name().get() == "NECB-A-Lighting"
    ]
    assert len(matches) == 1
