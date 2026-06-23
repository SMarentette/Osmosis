"""Build SpaceTypes and DefaultScheduleSets from the standards catalogs."""
from __future__ import annotations

from typing import TYPE_CHECKING

import openstudio

from ..convert import Convert
from . import _db, _sb10
from .enums import ScheduleTemplates
from .templates import SpaceTemplate, VentilationTemplate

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
# Display-name normalization (shared by both loaders)
# --------------------------------------------------------------------------- #
def _normalize_names(display_names, name, count: int, is_single: bool) -> list:
    """Resolve per-item override names (or ``None`` to use the catalog name)."""
    if display_names is None:
        if name is not None and count == 1:
            return [name]
        return [None] * count
    if isinstance(display_names, str):
        display_names = [display_names]
    else:
        display_names = list(display_names)
    if len(display_names) != count:
        raise ValueError(
            f"display_names has {len(display_names)} entries but "
            f"{count} template(s) were given; lengths must match."
        )
    return display_names


# --------------------------------------------------------------------------- #
# Space templates
# --------------------------------------------------------------------------- #
def load_space_templates(
    model: "Model",
    templates,
    *,
    display_names=None,
    sb_10: bool = False,
    name: str | None = None,
    schedule_set: "DefaultScheduleSet | None" = None,
) -> "SpaceType | list[SpaceType]":
    """Create one or more SpaceTypes from standard-scoped space templates.

    Builds People, Lights, ElectricEquipment (and, where the catalog provides
    them, GasEquipment and service-hot-water) loads from each template's power
    densities and attaches them to a new SpaceType.

    Idempotent by name: if a SpaceType with the target name already exists it is
    reused (and its schedule set updated when one is given) rather than creating
    a duplicate — so re-running a load cell won't pile up "… 1", "… 2" copies.

    Args:
        model: Target Osmosis model.
        templates: A :class:`~osmosis.standards.templates.SpaceTemplate`
            (e.g. ``SpaceTemplateStandards.NECB_2020.DWELLING_UNIT``) or a list
            of them. Each template carries its own standard.
        display_names: Optional name(s) for the created SpaceType(s) — a single
            string or a list parallel to ``templates``. When omitted, each
            SpaceType is named after its catalog template.
        sb_10: NECB only — override lighting power density with the SB-10 table
            when a fuzzy match scores above threshold. Ignored for ASHRAE.
        name: Convenience alias for ``display_names`` when loading a single
            template.
        schedule_set: A :class:`~osmosis.DefaultScheduleSet` to set as each new
            SpaceType's default schedule set.

    Returns:
        The created :class:`~osmosis.SpaceType`, or a list of them when a list
        of templates was supplied.
    """
    if templates is None:
        raise TypeError("load_space_templates requires a template or templates")

    is_single = isinstance(templates, SpaceTemplate)
    sequence = [templates] if is_single else list(templates)
    names = _normalize_names(display_names, name, len(sequence), is_single)

    built = [
        _build_space_type(
            model, tmpl, sb_10=sb_10, name=names[i], schedule_set=schedule_set
        )
        for i, tmpl in enumerate(sequence)
    ]
    return built[0] if is_single else built


def _build_space_type(
    model: "Model",
    template: SpaceTemplate,
    *,
    sb_10: bool,
    name: str | None,
    schedule_set: "DefaultScheduleSet | None",
) -> "SpaceType":
    if not isinstance(template, SpaceTemplate):
        raise TypeError(
            "load_space_templates expects SpaceTemplate values, e.g. "
            "SpaceTemplateStandards.NECB_2020.DWELLING_UNIT; "
            f"got {type(template).__name__}."
        )
    rec = template.record
    raw_model = model.raw
    target_name = name or rec.name

    # Idempotent: re-running the load cell should not pile up duplicate
    # SpaceTypes (OpenStudio would otherwise append " 1", " 2", …). If one
    # already exists by this name, reuse it instead of building a second.
    existing = raw_model.getSpaceTypeByName(target_name)
    if existing.is_initialized():
        from ..registry import wrap

        raw_st = existing.get()
        if schedule_set is not None:
            from ..base import OsmObject

            raw_st.setDefaultScheduleSet(OsmObject.unwrap(schedule_set))
        return wrap(raw_st)

    st = model.add_space_type(name=target_name)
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
def load_ventilation_templates(
    model: "Model",
    templates,
    *,
    display_names=None,
    name: str | None = None,
):
    """Create DesignSpecificationOutdoorAir spec(s) from ASHRAE 62.1 rates.

    Builds an outdoor-air spec with the per-person and per-area ventilation
    rates for each template's edition and space type, using the ``Sum`` method
    (the 62.1 breathing-zone combination). Assign the result to a Space or
    SpaceType via ``space.outdoor_air_definition = spec``.

    Idempotent by name: an existing spec with the target name is reused rather
    than duplicated, so re-running a load cell won't create "… 1", "… 2" copies.

    Args:
        model: Target model.
        templates: A :class:`~osmosis.standards.templates.VentilationTemplate`
            (e.g. ``VentilationStandard.ASHRAE_62_1_2019.OFFICES_OFFICE_SPACE``)
            or a list of them. Each template carries its own 62.1 edition.
        display_names: Optional name(s) for the created spec(s) — a single
            string or a list parallel to ``templates``. When omitted, each spec
            is named after its catalog template.
        name: Convenience alias for ``display_names`` when loading a single
            template.

    Returns:
        The created ``DesignSpecificationOutdoorAir``, or a list of them when a
        list of templates was supplied.
    """
    if templates is None:
        raise TypeError(
            "load_ventilation_templates requires a template or templates"
        )

    is_single = isinstance(templates, VentilationTemplate)
    sequence = [templates] if is_single else list(templates)
    names = _normalize_names(display_names, name, len(sequence), is_single)
    built = [
        _build_ventilation_spec(model, tmpl, name=names[i])
        for i, tmpl in enumerate(sequence)
    ]
    return built[0] if is_single else built


def _build_ventilation_spec(
    model: "Model",
    template: VentilationTemplate,
    *,
    name: str | None,
):
    if not isinstance(template, VentilationTemplate):
        raise TypeError(
            "load_ventilation_templates expects VentilationTemplate values, "
            "e.g. VentilationStandard.ASHRAE_62_1_2019.OFFICES_OFFICE_SPACE; "
            f"got {type(template).__name__}."
        )
    rec = template.record
    target_name = name or f"{rec.name} Ventilation"

    from ..registry import wrap

    # Idempotent: reuse an existing spec by this name rather than letting
    # OpenStudio create a duplicate with a trailing number on a re-run.
    existing = model.raw.getDesignSpecificationOutdoorAirByName(target_name)
    if existing.is_initialized():
        return wrap(existing.get())

    spec = openstudio.model.DesignSpecificationOutdoorAir(model.raw)
    spec.setName(target_name)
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

    return wrap(spec)


# Singular aliases (a single call still accepts one template or a list).
load_space_template = load_space_templates
load_ventilation_template = load_ventilation_templates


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
    elif u == "W":
        # Watts-per-person activity level (NECB-Activity). The People Activity
        # Level slot rejects a schedule unless its type limits declare the
        # ActivityLevel unit type, so set it explicitly rather than leaving it
        # unbounded/dimensionless.
        tl.setLowerLimitValue(0.0)
        tl.setNumericType("Continuous")
        tl.setUnitType("ActivityLevel")
    else:  # anything else: leave unbounded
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
            sd = openstudio.model.ScheduleDay(raw_model)
            sd.setScheduleTypeLimits(type_limits)
            _apply_values(sd, day.values)
            ruleset.setWinterDesignDaySchedule(sd)
        if "SmrDsn" in day.day_types:
            sd = openstudio.model.ScheduleDay(raw_model)
            sd.setScheduleTypeLimits(type_limits)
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


def add_schedule(model: "Model", schedules):
    """Build ScheduleRuleset(s) from one or more ``ScheduleTemplates``.

    Idempotent by name: a schedule that already exists in the model (e.g. an
    NECB schedule pulled in earlier) is reused rather than rebuilt, so calling
    this twice won't create duplicates.

    Args:
        model: Target Osmosis model.
        schedules: A :class:`ScheduleTemplates` member (e.g.
            ``ScheduleTemplates.NECB_A_SERVICE_WATER_HEATING``) or a list of
            them.

    Returns:
        The created/reused :class:`~osmosis.ScheduleRuleset`, or a list of them
        when a list was supplied.
    """
    if schedules is None:
        raise TypeError("add_schedule requires a ScheduleTemplates value or list")

    is_single = isinstance(schedules, ScheduleTemplates)
    sequence = [schedules] if is_single else list(schedules)
    built = []
    for schedule in sequence:
        source, sched_name = _schedule_source_name(schedule)
        built.append(_build_schedule_ruleset(model, source, sched_name))
    return built[0] if is_single else built


def create_schedule_set(
    model: "Model",
    name: str,
    schedules,
) -> "DefaultScheduleSet":
    """Create a DefaultScheduleSet from a list of schedule templates.

    Each schedule is built (or reused, by name) and assigned to the matching
    DefaultScheduleSet slot based on its catalog category (Occupancy, Lighting,
    Equipment, Activity, Service Water Heating).

    Idempotent by name: if a DefaultScheduleSet with this name already exists it
    is returned unchanged, so re-running the cell won't create a duplicate set.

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
    from ..registry import wrap

    # Idempotent: reuse an existing DefaultScheduleSet by name so re-running the
    # cell that builds it doesn't create "NECB A 1", "NECB A 2", … duplicates.
    existing = model.raw.getDefaultScheduleSetByName(name)
    if existing.is_initialized():
        return wrap(existing.get())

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

    return wrap(schedule_set)
