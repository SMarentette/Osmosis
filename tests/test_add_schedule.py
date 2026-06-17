import os

import osmosis as osmo
from osmosis.standards.enums import ScheduleTemplates


def _model():
    path = os.path.join(os.path.dirname(__file__), "data", "Model.osm")
    return osmo.Model.load(path)


def _count(model, name):
    return sum(1 for s in model.raw.getScheduleRulesets() if s.nameString() == name)


def test_add_schedule_builds_ruleset():
    m = _model()
    sched = ScheduleTemplates.NECB_A_SERVICE_WATER_HEATING
    name = sched.value[1]

    r = m.add_schedule(sched)

    assert r.name == name
    assert _count(m, name) == 1


def test_add_schedule_idempotent_on_rerun():
    m = _model()
    sched = ScheduleTemplates.NECB_A_SERVICE_WATER_HEATING
    name = sched.value[1]

    r1 = m.add_schedule(sched)
    r2 = m.add_schedule(sched)   # re-run cell

    assert _count(m, name) == 1
    assert r1.raw.handle() == r2.raw.handle()
    # No OpenStudio "… 1" duplicate.
    assert not any(
        s.nameString().startswith(name + " ") and s.nameString() != name
        for s in m.raw.getScheduleRulesets()
    )


def test_add_schedule_reuses_schedule_from_schedule_set():
    m = _model()
    sched = ScheduleTemplates.NECB_A_SERVICE_WATER_HEATING
    name = sched.value[1]
    # The NECB A group already pulls in the service-water-heating schedule.
    m.create_schedule_set(name="NECB A", schedules=ScheduleTemplates.necb_group("A"))
    assert _count(m, name) == 1

    m.add_schedule(sched)

    assert _count(m, name) == 1   # reused, not duplicated


def test_add_schedule_list_form():
    m = _model()
    result = m.add_schedule(
        [ScheduleTemplates.NECB_A_LIGHTING, ScheduleTemplates.NECB_A_OCCUPANCY]
    )
    assert isinstance(result, list)
    assert len(result) == 2
