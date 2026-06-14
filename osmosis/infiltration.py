"""Infiltration standards — apply a code's air-leakage rate to every space.

Ported from the OSheets infiltration service.  An :class:`InfiltrationStandard`
carries the code defaults (flow exponent, whether roofs count toward the leakage
area, and either a normalized @75 Pa rate ``I75`` or an average ``IAWG`` rate).
:func:`set_infiltration_standard` resolves the missing rate from the model
geometry, computes the OpenStudio design flow rate, and assigns a
``SpaceInfiltrationDesignFlowRate`` to every space — returning a summary dict
with the headline quantities (``A``, ``S``, ``IAWG``, ``I75``, …).

Rates are in L/s·m² internally (the spreadsheet's metric unit); the returned
dict reports both L/s·m² and cfm/ft².
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

import openstudio

from .base import OsmObject
from .convert import Convert

if TYPE_CHECKING:
    from .model import Model

# Unit conversions (named to match the source service)
_SQ_M_TO_SQ_FT = Convert.M2_TO_FT2
_LPS_PER_M2_TO_CFM_PER_FT2 = Convert.L_S_M2_TO_CFM_FT2
_LPS_TO_M3_PER_S = 1.0 / 1000.0

_METHOD_SURFACE = "Flow/ExteriorSurfaceArea"
_METHOD_WALL = "Flow/ExteriorWallArea"


@dataclass(frozen=True)
class _Defaults:
    label: str
    flow_exponent: float
    # ``include_roofs`` is the single source of truth for the leakage area: when
    # True the design rate is applied per exterior *surface* area (walls+roofs),
    # otherwise per exterior *wall* area. (See ``_method_for`` in the loader.)
    include_roofs: bool
    normalized_air_leakage_rate: float | None = None  # I75 @ 75 Pa, L/s·m²
    adjusted_air_leakage_rate: float | None = None     # IAWG, L/s·m²


class InfiltrationStandard(Enum):
    """Air-leakage code presets used by :func:`set_infiltration_standard`."""

    STEP_CODE_COV_V2 = _Defaults(
        "Step Code - CoV V2", 0.112, False, adjusted_air_leakage_rate=0.20,
    )
    STEP_CODE_COV_V3 = _Defaults(
        "Step Code - CoV V3", 0.112, False, normalized_air_leakage_rate=1.5,
    )
    CAGBC_ZCB_V2 = _Defaults(
        "CaGBC ZCBv2", 0.197, False, normalized_air_leakage_rate=1.5,
    )
    CAGBC_ZCB_V3 = _Defaults(
        "CaGBC ZCBv3", 0.197, False, adjusted_air_leakage_rate=0.25,
    )
    NECB_2017 = _Defaults(
        "NECB 2017", 0.197, True, adjusted_air_leakage_rate=0.25,
    )
    # NECB 2020 normalizes leakage over the whole above-grade envelope, so roofs
    # are included and the rate applies per exterior surface area.
    NECB_2020 = _Defaults(
        "NECB 2020", 0.197, True, normalized_air_leakage_rate=1.5,
    )
    ASHRAE_62_2_2013 = _Defaults(
        "ASHRAE 62.2-2013", 0.112, False, normalized_air_leakage_rate=2.0,
    )

    @property
    def label(self) -> str:
        """Human-readable standard name (e.g. ``"NECB 2020"``)."""
        return self.value.label

    @property
    def flow_exponent(self) -> float:
        return self.value.flow_exponent

    @property
    def include_roofs(self) -> bool:
        return self.value.include_roofs


# --------------------------------------------------------------------------- #
# Geometry collection
# --------------------------------------------------------------------------- #
@dataclass
class _SpaceData:
    space: object  # osmosis Space wrapper
    name: str
    floor_name: str
    activity: str
    multiplier: float
    area_m2: float
    wall_area_m2: float
    roof_area_m2: float
    exterior_surface_area_m2: float   # outdoor walls + roofs (above grade)
    envelope_area_m2: float           # outdoor + ground (whole envelope)


def _multiplier(raw_space) -> float:
    try:
        m = float(raw_space.multiplier())
    except Exception:
        m = 1.0
    return m if m > 0 else 1.0


def _activity_function(space) -> str:
    space_type = space.space_type
    if space_type is None:
        return "Not Set"
    raw = OsmObject._optional_value(space_type.raw.standardsSpaceType())
    if raw and str(raw).strip():
        return str(raw).strip()
    return (space_type.name or "Not Set")


def _floor_name(raw_space) -> str:
    story = OsmObject._optional_value(raw_space.buildingStory())
    if story is None:
        return "Unassigned"
    name = story.nameString().strip()
    return name or "Unassigned"


def _collect_space(space) -> _SpaceData | None:
    raw = space.raw
    handle = space.handle
    if not handle:
        return None

    mult = _multiplier(raw)
    wall = roof = exterior = envelope = 0.0
    for surface in raw.surfaces():
        bc = (surface.outsideBoundaryCondition() or "").strip().casefold()
        stype = (surface.surfaceType() or "").strip().casefold()
        area = float(surface.grossArea()) * mult
        if bc == "outdoors":
            envelope += area
            exterior += area
            if stype == "wall":
                wall += area
            elif stype == "roofceiling":
                roof += area
        elif bc == "ground":
            envelope += area

    area_m2 = float(raw.floorArea()) * mult
    return _SpaceData(
        space=space,
        name=space.name or handle,
        floor_name=_floor_name(raw),
        activity=_activity_function(space),
        multiplier=mult,
        area_m2=area_m2 if area_m2 > 0 else 1.0,
        wall_area_m2=wall,
        roof_area_m2=roof,
        exterior_surface_area_m2=exterior,
        envelope_area_m2=envelope,
    )


def _select_ground_floor(spaces: list[_SpaceData], requested: str | None) -> str:
    floors = sorted({s.floor_name for s in spaces})
    if requested and requested in floors:
        return requested
    for floor in floors:
        if "ground" in floor.lower():
            return floor
    return floors[0] if floors else "Unassigned"


def _ground_floor_area(spaces: list[_SpaceData], floor: str) -> float:
    return sum(
        s.area_m2
        for s in spaces
        if s.floor_name == floor and "VOID" not in s.activity.upper()
    )


# --------------------------------------------------------------------------- #
# Rate conversions
# --------------------------------------------------------------------------- #
def _adjusted_from_normalized(normalized, n, envelope, wall) -> float:
    if n <= 0 or envelope <= 0 or wall <= 0:
        return 0.0
    return n * normalized * envelope / wall


def _normalized_from_adjusted(adjusted, n, envelope, wall) -> float:
    if n <= 0 or envelope <= 0 or wall <= 0:
        return 0.0
    return adjusted / n / envelope * wall


def _design_rate_lps_per_m2(
    standard, normalized, adjusted, n, model_envelope, model_above_grade
) -> float:
    if standard is InfiltrationStandard.NECB_2020:
        if n <= 0 or model_envelope <= 0 or model_above_grade <= 0:
            return 0.0
        return normalized * n * model_envelope / model_above_grade
    return adjusted


def _to_cfm_per_ft2(lps_per_m2: float) -> float:
    return lps_per_m2 * _LPS_PER_M2_TO_CFM_PER_FT2


def _both_units(lps_per_m2: float) -> dict[str, float]:
    return {
        "lps_per_m2": lps_per_m2,
        "cfm_per_ft2": _to_cfm_per_ft2(lps_per_m2),
    }


# --------------------------------------------------------------------------- #
# Apply
# --------------------------------------------------------------------------- #
def _remove_existing(model: "Model") -> None:
    for space_type in model.space_types:
        for inf in list(space_type.raw.spaceInfiltrationDesignFlowRates()):
            inf.remove()
    for space in model.spaces:
        for inf in list(space.raw.spaceInfiltrationDesignFlowRates()):
            inf.remove()


def _existing_schedule(space, raw_model):
    for inf in list(space.raw.spaceInfiltrationDesignFlowRates()):
        sched = OsmObject._optional_value(inf.schedule())
        if sched is not None:
            return sched
    space_type = space.space_type
    if space_type is not None:
        for inf in list(space_type.raw.spaceInfiltrationDesignFlowRates()):
            sched = OsmObject._optional_value(inf.schedule())
            if sched is not None:
                return sched
    return raw_model.alwaysOnDiscreteSchedule()


def set_infiltration_standard(
    model: "Model",
    standard: InfiltrationStandard,
    *,
    include_roofs: bool | None = None,
    ground_floor: str | None = None,
) -> dict:
    """Apply an :class:`InfiltrationStandard` to every space in the model.

    Resolves the standard's air-leakage rate against the model geometry, sets a
    ``SpaceInfiltrationDesignFlowRate`` on each space (replacing any existing
    infiltration objects), and returns a summary dict.

    Args:
        model: Target model.
        standard: The :class:`InfiltrationStandard` to apply.
        include_roofs: Override whether roofs count toward the leakage area
            (and thus the OpenStudio method); defaults to the standard's value.
        ground_floor: Building-story name to treat as the ground floor; auto
            -detected when omitted.

    Returns:
        A dict with the standard label, flow exponent, the resolved rates
        (``IAWG`` adjusted and ``I75`` normalized, each in L/s·m² and cfm/ft²),
        the envelope area ``S`` and above-grade area ``A`` (m²), the OpenStudio
        design rate/method, and a per-space breakdown.
    """
    defaults = standard.value
    n = defaults.flow_exponent
    roofs = defaults.include_roofs if include_roofs is None else include_roofs

    spaces = [d for s in model.spaces if (d := _collect_space(s)) is not None]

    selected_floor = _select_ground_floor(spaces, ground_floor)
    wall_total = sum(s.wall_area_m2 for s in spaces)
    roof_total = sum(s.roof_area_m2 for s in spaces)
    floor_total = _ground_floor_area(spaces, selected_floor)
    envelope_total = wall_total + roof_total + floor_total  # "S" (spreadsheet)
    model_envelope = sum(s.envelope_area_m2 for s in spaces)
    model_above_grade = sum(s.exterior_surface_area_m2 for s in spaces)  # "A"

    normalized = defaults.normalized_air_leakage_rate
    adjusted = defaults.adjusted_air_leakage_rate
    if adjusted is None and normalized is not None:
        adjusted = _adjusted_from_normalized(
            normalized, n, envelope_total, wall_total
        )
    if normalized is None and adjusted is not None:
        normalized = _normalized_from_adjusted(
            adjusted, n, envelope_total, wall_total
        )
    adjusted = adjusted or 0.0
    normalized = normalized or 0.0

    method = _METHOD_SURFACE if roofs else _METHOD_WALL
    design_lps_per_m2 = _design_rate_lps_per_m2(
        standard, normalized, adjusted, n, model_envelope, model_above_grade
    )
    design_m3_per_s_per_m2 = design_lps_per_m2 * _LPS_TO_M3_PER_S

    # --- mutate the model ---
    raw_model = model.raw
    schedules = {s.space.handle: _existing_schedule(s.space, raw_model) for s in spaces}
    _remove_existing(model)

    space_rows = []
    updated = 0
    for data in spaces:
        applicable_area = (
            data.exterior_surface_area_m2
            if method == _METHOD_SURFACE
            else data.wall_area_m2
        )
        flow_per_floor = 0.0
        if data.area_m2 > 0:
            exposed = data.wall_area_m2 + (data.roof_area_m2 if roofs else 0.0)
            flow_per_floor = exposed * adjusted / data.area_m2

        if applicable_area > 0:
            inf = openstudio.model.SpaceInfiltrationDesignFlowRate(raw_model)
            inf.setName(f"{data.name} Infiltration")
            if method == _METHOD_SURFACE:
                inf.setFlowperExteriorSurfaceArea(design_m3_per_s_per_m2)
            else:
                inf.setFlowperExteriorWallArea(design_m3_per_s_per_m2)
            inf.setSchedule(schedules.get(data.space.handle) or raw_model.alwaysOnDiscreteSchedule())
            inf.setConstantTermCoefficient(1.0)
            inf.setTemperatureTermCoefficient(0.0)
            inf.setVelocityTermCoefficient(0.0)
            inf.setVelocitySquaredTermCoefficient(0.0)
            inf.setSpace(data.space.raw)
            updated += 1

        space_rows.append({
            "space": data.name,
            "floor": data.floor_name,
            "activity": data.activity,
            "area_m2": data.area_m2,
            "wall_area_m2": data.wall_area_m2,
            "roof_area_m2": data.roof_area_m2,
            "infiltration_flow_per_floor_area": _both_units(flow_per_floor),
        })

    return {
        "standard": defaults.label,
        "flow_exponent": n,
        "include_roofs": roofs,
        "openstudio_method": method,
        "openstudio_design_rate_m3_per_s_per_m2": design_m3_per_s_per_m2,
        "selected_ground_floor": selected_floor,
        # Headline quantities
        "IAWG": _both_units(adjusted),       # average / adjusted leakage rate
        "I75": _both_units(normalized),      # normalized @ 75 Pa
        "S": model_envelope,                 # total envelope area, m²
        "A": model_above_grade,              # above-grade exterior area, m²
        "areas_m2": {
            "wall_total": wall_total,
            "roof_total": roof_total,
            "floor_total": floor_total,
            "envelope_total": envelope_total,
            "model_envelope": model_envelope,
            "model_above_grade": model_above_grade,
        },
        "spaces_updated": updated,
        "spaces": space_rows,
    }
