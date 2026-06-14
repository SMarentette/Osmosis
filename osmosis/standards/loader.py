"""Build SpaceTypes and DefaultScheduleSets from the standards catalogs."""
from __future__ import annotations

from typing import TYPE_CHECKING

import openstudio

from ..convert import Convert
from . import _db, _sb10
from .enums import (
    ScheduleTemplates,
    SpaceTemplates,
    Standards,
    VentilationStandard,
    VentilationTemplate,
)

if TYPE_CHECKING:
    from ..model import Model
    from ..space_type import SpaceType
    from ..default_schedule_set import DefaultScheduleSet
    from ..schedule_ruleset import ScheduleRuleset

_FT2_PER_M2 = Convert.M2_TO_FT2

# NECB DefaultScheduleSet category -> assignment method.  Fan / Thermostat /
# Processes schedules have no slot here; they are still built but left for HVAC.
_CATEGORY_SLOT = {
    "Occupancy": "setNumberofPeopleSchedule",
    "Lighting": "setLightingSchedule",
    "Equipment": "setElectricEquipmentSchedule",
    "Service Water Heating": "setHotWaterEquipmentSchedule",
    "Activity": "setPeopleActivityLevelSchedule",
}


# --------------------------------------------------------------------------- #
# Space templates
# --------------------------------------------------------------------------- #
def _resolve_space_record(standard: Standards, template) -> _db.SpaceRecord:
    slug = (
        template.value
        if isinstance(template, SpaceTemplates)
        else _db.slugify(str(template))
    )
    records = _db.space_records(standard.source, standard.version)
    index = {_db.slugify(rec.name): rec for rec in records}
    rec = index.get(slug)
    if rec is None:
        hint = ", ".join(sorted(index)[:8])
        raise KeyError(
            f"No space type matching {slug!r} in {standard.name}. "
            f"Available slugs include: {hint}, ..."
        )
    return rec


def load_space_template(
    model: "Model",
    standard: Standards,
    template=None,
    *,
    templates=None,
    sb_10: bool = False,
    name: str | None = None,
    schedule_set: "DefaultScheduleSet | None" = None,
) -> "SpaceType | list[SpaceType]":
    """Create one or more SpaceTypes pre-loaded from a standards catalog.

    Builds People, Lights, ElectricEquipment (and, where the catalog provides
    them, GasEquipment and service-hot-water) loads from the catalog's power
    densities and attaches them to a new SpaceType.  A ``schedule_set`` may be
    attached as the SpaceType's default; otherwise schedules are left to
    :func:`create_schedule_set`.

    Args:
        model: Target Osmosis model.
        standard: A :class:`Standards` member (selects DB + version).
        template: A :class:`SpaceTemplates` member or a space-type name/slug.
            May also be a list to build several space types that share a
            ``schedule_set``.  ``templates`` is accepted as an alias.
        templates: Alias for ``template`` (often reads better with a list).
        sb_10: NECB only — override lighting power density with the SB-10 table
            when a fuzzy match scores above threshold.  Ignored for ASHRAE.
        name: Name for the new SpaceType; defaults to the catalog name. Ignored
            when building a list (catalog names are used instead).
        schedule_set: A :class:`~osmosis.DefaultScheduleSet` to set as each new
            SpaceType's default schedule set.

    Returns:
        The created :class:`~osmosis.SpaceType`, or a list of them when a list
        of templates was supplied.
    """
    items = templates if templates is not None else template
    if items is None:
        raise TypeError("load_space_template requires a template or templates")

    is_single = isinstance(items, (str, SpaceTemplates))
    sequence = [items] if is_single else list(items)

    built = [
        _build_space_type(
            model,
            standard,
            tmpl,
            sb_10=sb_10,
            name=name if is_single else None,
            schedule_set=schedule_set,
        )
        for tmpl in sequence
    ]
    return built[0] if is_single else built


def _build_space_type(
    model: "Model",
    standard: Standards,
    template,
    *,
    sb_10: bool,
    name: str | None,
    schedule_set: "DefaultScheduleSet | None",
) -> "SpaceType":
    rec = _resolve_space_record(standard, template)
    raw_model = model.raw
    st = model.add_space_type(name=name or rec.name)
    raw_st = st.raw

    if schedule_set is not None:
        from ..base import OsmObject

        raw_st.setDefaultScheduleSet(OsmObject.unwrap(schedule_set))

    # Standards metadata (informational; mirrors what the catalog row came from)
    template_label = (
        f"NECB {rec.version}" if rec.source == "NECB" else rec.version
    )
    try:
        raw_st.setStandardsTemplate(template_label)
        raw_st.setStandardsSpaceType(rec.name)
    except Exception:
        pass

    base = name or rec.name

    # Lighting (with optional SB-10 override for NECB)
    lighting = rec.lighting_w_ft2
    if sb_10 and rec.source == "NECB":
        override = _sb10.lpd_w_ft2(rec.name)
        if override is not None:
            lighting = override
    if lighting:
        defn = openstudio.model.LightsDefinition(raw_model)
        defn.setName(f"{base} Lights Def")
        defn.setWattsperSpaceFloorArea(lighting * _FT2_PER_M2)
        inst = openstudio.model.Lights(defn)
        inst.setName(f"{base} Lights")
        inst.setSpaceType(raw_st)

    # Plug / electric equipment
    if rec.plug_w_ft2:
        defn = openstudio.model.ElectricEquipmentDefinition(raw_model)
        defn.setName(f"{base} Electric Equipment Def")
        defn.setWattsperSpaceFloorArea(rec.plug_w_ft2 * _FT2_PER_M2)
        inst = openstudio.model.ElectricEquipment(defn)
        inst.setName(f"{base} Electric Equipment")
        inst.setSpaceType(raw_st)

    # Gas equipment (ASHRAE catalogs provide this for some space types)
    if rec.gas_w_ft2:
        defn = openstudio.model.GasEquipmentDefinition(raw_model)
        defn.setName(f"{base} Gas Equipment Def")
        defn.setWattsperSpaceFloorArea(rec.gas_w_ft2 * _FT2_PER_M2)
        inst = openstudio.model.GasEquipment(defn)
        inst.setName(f"{base} Gas Equipment")
        inst.setSpaceType(raw_st)

    # People
    if rec.people_per_1000ft2:
        people_per_m2 = rec.people_per_1000ft2 / 1000.0 * _FT2_PER_M2
        defn = openstudio.model.PeopleDefinition(raw_model)
        defn.setName(f"{base} People Def")
        defn.setPeopleperSpaceFloorArea(people_per_m2)
        inst = openstudio.model.People(defn)
        inst.setName(f"{base} People")
        inst.setSpaceType(raw_st)

    # Service hot water (NECB: W per occupant) is stored as metadata on the
    # SpaceType and read back via ``SpaceType.dhw_load`` — it is a per-occupant
    # design value, not a space equipment load object.
    if rec.dhw_w_per_person:
        st.dhw_load = rec.dhw_w_per_person

    return st


# --------------------------------------------------------------------------- #
# Ventilation templates (ASHRAE 62.1)
# --------------------------------------------------------------------------- #
def load_ventilation_template(
    model: "Model",
    standard: VentilationStandard,
    template,
    *,
    name: str | None = None,
):
    """Create a DesignSpecificationOutdoorAir from an ASHRAE 62.1 rate.

    Builds an outdoor-air spec with the per-person and per-area ventilation
    rates for the chosen edition and space type, using the ``Sum`` method (the
    62.1 breathing-zone combination).  Assign the result to a Space or SpaceType
    via ``space.outdoor_air_definition = spec``.

    Args:
        model: Target model.
        standard: A :class:`VentilationStandard` member (the 62.1 edition).
        template: A :class:`VentilationTemplate` member or a
            ``"Primary - Secondary"`` name/slug.
        name: Name for the spec; defaults to the catalog name.

    Returns:
        The created ``DesignSpecificationOutdoorAir`` (wrapped).
    """
    if isinstance(template, VentilationTemplate):
        primary, secondary = template.value
    else:  # "Primary - Secondary" or just a secondary room name
        text = str(template)
        primary, _, secondary = text.partition(" - ")
        if not secondary:
            primary, secondary = "", text

    records = _db.ventilation_records(standard.year)
    by_full = {_db.slugify(rec.name): rec for rec in records}
    rec = by_full.get(_db.slugify(f"{primary} - {secondary}"))
    if rec is None:
        # Primary category names drift across editions; the secondary room
        # type is stable, so fall back to it when it identifies one row.
        sec_slug = _db.slugify(secondary)
        matches = [r for r in records if _db.slugify(r.secondary) == sec_slug]
        if len(matches) == 1:
            rec = matches[0]
        elif len(matches) > 1:
            options = ", ".join(sorted(m.primary for m in matches))
            raise KeyError(
                f"{secondary!r} is ambiguous in ASHRAE 62.1-{standard.year}; "
                f"it appears under: {options}. Pass a more specific template."
            )
    if rec is None:
        hint = ", ".join(sorted(by_full)[:6])
        raise KeyError(
            f"No ventilation template matching "
            f"{_db.slugify(f'{primary} - {secondary}')!r} in "
            f"ASHRAE 62.1-{standard.year}. Available include: {hint}, ..."
        )

    spec = openstudio.model.DesignSpecificationOutdoorAir(model.raw)
    spec.setName(name or f"{rec.name} Ventilation")
    spec.setOutdoorAirMethod("Sum")

    if rec.rate_per_person_cfm:
        spec.setOutdoorAirFlowperPerson(
            rec.rate_per_person_cfm * Convert.CFM_TO_M3_PER_SECOND
        )
    if rec.rate_per_area:
        unit = (rec.rate_per_area_unit or "").lower()
        if "room" in unit:  # cfm/room -> a per-zone flow (m3/s)
            spec.setOutdoorAirFlowRate(
                rec.rate_per_area * Convert.CFM_TO_M3_PER_SECOND
            )
        else:  # cfm/ft2 -> m3/s.m2
            spec.setOutdoorAirFlowperFloorArea(
                rec.rate_per_area * Convert.CFM_FT2_TO_M3_S_M2
            )

    from ..registry import wrap

    return wrap(spec)


# --------------------------------------------------------------------------- #
# Schedules
# --------------------------------------------------------------------------- #
def _apply_values(day_schedule, values: list[float]) -> None:
    day_schedule.clearValues()
    if len(values) == 1:
        day_schedule.addValue(openstudio.Time(0, 24, 0, 0), float(values[0]))
        return
    for hour, value in enumerate(values, start=1):
        day_schedule.addValue(openstudio.Time(0, hour, 0, 0), float(value))


def _make_type_limits(raw_model, name, units, max_value):
    tl = openstudio.model.ScheduleTypeLimits(raw_model)
    tl.setName(f"{name} Type Limits")
    u = (units or "").upper()
    if u == "TEMPERATURE" or (not u and max_value > 1.5):
        tl.setUnitType("Temperature")
        tl.setNumericType("Continuous")
    elif u in ("FRACTION", "ON_OFF", ""):
        tl.setLowerLimitValue(0.0)
        tl.setUpperLimitValue(1.0)
        tl.setNumericType("Discrete" if u == "ON_OFF" else "Continuous")
        tl.setUnitType("Dimensionless")
    else:  # W or anything else: leave unbounded
        tl.setNumericType("Continuous")
    return tl


def _apply_day_applicability(rule, tokens: frozenset[str]) -> None:
    if "Wkdy" in tokens:
        rule.setApplyWeekdays(True)
    if "Sat" in tokens:
        rule.setApplySaturday(True)
    # No holiday setter on ScheduleRule; fold holidays into Sunday.
    if "Sun" in tokens or "Hol" in tokens:
        rule.setApplySunday(True)


def _build_schedule_ruleset(
    model: "Model", source: str, name: str
) -> "ScheduleRuleset":
    """Build (or reuse) a ScheduleRuleset for a catalog schedule name."""
    existing = model.schedule_ruleset.get_by_name(name)
    if existing is not None:
        return existing

    days = _db.schedule_days(source, name)
    if not days:
        raise KeyError(f"No schedule rows found for {name!r} in {source}.")

    raw_model = model.raw
    max_value = max((max(d.values) for d in days if d.values), default=1.0)
    type_limits = _make_type_limits(raw_model, name, days[0].units, max_value)

    ruleset = openstudio.model.ScheduleRuleset(raw_model)
    ruleset.setName(name)
    ruleset.setScheduleTypeLimits(type_limits)

    default_day = next(
        (d for d in days if "Default" in d.day_types), days[0]
    )

    def set_design_days(day):
        if "WntrDsn" in day.day_types:
            sd = openstudio.model.ScheduleDay(raw_model, type_limits)
            _apply_values(sd, day.values)
            ruleset.setWinterDesignDaySchedule(sd)
        if "SmrDsn" in day.day_types:
            sd = openstudio.model.ScheduleDay(raw_model, type_limits)
            _apply_values(sd, day.values)
            ruleset.setSummerDesignDaySchedule(sd)

    _apply_values(ruleset.defaultDaySchedule(), default_day.values)
    set_design_days(default_day)

    for day in days:
        if day is default_day:
            continue
        set_design_days(day)
        calendar = day.day_types - {"Default", "WntrDsn", "SmrDsn"}
        if not calendar:
            continue
        rule = openstudio.model.ScheduleRule(ruleset)
        rule.setName(f"{name} {'/'.join(sorted(calendar))}")
        _apply_day_applicability(rule, day.day_types)
        _apply_values(rule.daySchedule(), day.values)

    from ..registry import wrap

    return wrap(ruleset)


def _schedule_source_name(schedule) -> tuple[str, str]:
    if isinstance(schedule, ScheduleTemplates):
        return schedule.value  # (source, name)
    raise TypeError(
        "schedules must be ScheduleTemplates members; "
        f"got {type(schedule).__name__}"
    )


def create_schedule_set(
    model: "Model",
    name: str,
    schedules,
) -> "DefaultScheduleSet":
    """Create a DefaultScheduleSet from a list of schedule templates.

    Each schedule is built (or reused, by name) and assigned to the matching
    DefaultScheduleSet slot based on its catalog category (Occupancy, Lighting,
    Equipment, Activity, Service Water Heating).

    **Override by order:** when two schedules map to the same slot, the *last*
    one wins (the earlier one is dropped, not built).  So a base group can be
    customised inline::

        model.create_schedule_set(
            "NECB A",
            [*ScheduleTemplates.necb_group("A"), ScheduleTemplates.NECB_B_LIGHTING],
        )  # uses NECB-B lighting, NECB-A everything else

    Schedules without a slot (Fan, Thermostat Setpoint, Processes) are still
    created in the model but left unassigned.

    Args:
        model: Target Osmosis model.
        name: Name for the DefaultScheduleSet.
        schedules: Iterable of :class:`ScheduleTemplates` members (e.g. from
            :meth:`ScheduleTemplates.necb_group`).

    Returns:
        The created :class:`~osmosis.DefaultScheduleSet`.
    """
    categories = {
        (rec.source, rec.name): rec.category for rec in _db.schedule_records()
    }

    # Resolve each schedule to (source, name, slot), then drop any slotted
    # schedule that a later one overrides so it is not needlessly built.
    resolved = []
    for schedule in schedules:
        source, sched_name = _schedule_source_name(schedule)
        slot = _CATEGORY_SLOT.get(categories.get((source, sched_name)))
        resolved.append((source, sched_name, slot))

    last_for_slot: dict[str, int] = {}
    for index, (_, _, slot) in enumerate(resolved):
        if slot is not None:
            last_for_slot[slot] = index

    schedule_set = openstudio.model.DefaultScheduleSet(model.raw)
    schedule_set.setName(name)

    for index, (source, sched_name, slot) in enumerate(resolved):
        if slot is not None and last_for_slot[slot] != index:
            continue  # overridden by a later schedule in the same slot
        ruleset = _build_schedule_ruleset(model, source, sched_name)
        if slot is not None:
            getattr(schedule_set, slot)(ruleset.raw)

    from ..registry import wrap

    return wrap(schedule_set)
