import os

import osmosis as osmo
from osmosis.floor_plan import extract_floor_plan
from osmosis.standards.enums import (
    ScheduleTemplates,
    SpaceTemplateStandards,
    VentilationStandard,
)


def _model():
    path = os.path.join(os.path.dirname(__file__), "data", "Model.osm")
    return osmo.Model.load(path)


def test_space_templates_no_duplicate_on_rerun():
    m = _model()
    tmpls = [
        SpaceTemplateStandards.NECB_2020.ATRIUM_HEIGHT_6M,
        SpaceTemplateStandards.NECB_2020.ATRIUM_HEIGHT_12M,
    ]
    names = ["Atrium Height 6m", "Atrium Height 12m"]

    m.load_space_templates(templates=tmpls, display_names=names)
    after_first = sorted(st.nameString() for st in m.raw.getSpaceTypes())
    m.load_space_templates(templates=tmpls, display_names=names)   # re-run cell
    after_second = sorted(st.nameString() for st in m.raw.getSpaceTypes())

    assert after_first == after_second
    for n in names:
        assert n in after_second
        assert f"{n} 1" not in after_second   # no trailing-number duplicate


def test_loaded_space_types_show_in_floor_plan():
    m = _model()
    m.load_space_templates(
        templates=SpaceTemplateStandards.NECB_2020.ATRIUM_HEIGHT_6M,
        name="Atrium Height 6m",
    )
    fp = extract_floor_plan(m.raw)
    # Even though no space uses it yet, it's an assignable target.
    assert "Atrium Height 6m" in fp.space_types


def test_ventilation_templates_no_duplicate_on_rerun():
    m = _model()
    tmpl = next(
        getattr(VentilationStandard.ASHRAE_62_1_2019, a)
        for a in dir(VentilationStandard.ASHRAE_62_1_2019)
        if a.isupper()
    )

    m.load_ventilation_templates(templates=tmpl, name="My OA")
    m.load_ventilation_templates(templates=tmpl, name="My OA")   # re-run cell

    specs = [d.nameString() for d in m.raw.getDesignSpecificationOutdoorAirs()]
    assert specs.count("My OA") == 1
    assert "My OA 1" not in specs


def test_schedule_set_no_duplicate_on_rerun():
    m = _model()
    scheds = ScheduleTemplates.necb_group("A")

    m.create_schedule_set(name="NECB A", schedules=scheds)
    m.create_schedule_set(name="NECB A", schedules=scheds)       # re-run cell

    names = [s.nameString() for s in m.raw.getDefaultScheduleSets()]
    assert names.count("NECB A") == 1
    assert "NECB A 1" not in names
