"""A "model at a glance" dashboard for a Jupyter notebook.

``Model.show()`` renders this: a self-contained HTML/SVG panel with an
"Overview" tab (headline KPIs, a space-type-by-area donut and internal-loads
table, a zone-equipment bar chart, and compact cards for the plant loops, air
loops, and building envelope), plus Schedules / Zones / Air Loops / Plants
tabs that embed the same interactive galleries as calling
``model.schedule_constants.show()`` etc. directly. No external dependencies;
the markup is inline so it travels with the notebook.
"""

from __future__ import annotations

import html
import math
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from .mermaid import _idd_type, _type_label

M2_TO_FT2 = 10.7639
M3S_TO_CFM = 2118.88


def _esc(text: str) -> str:
    return html.escape(str(text), quote=True)


# A categorical palette for the donut + legend (kept distinct and legible).
_PALETTE = [
    "#2563eb", "#0891b2", "#16a34a", "#d97706", "#dc2626",
    "#7c3aed", "#0d9488", "#db2777", "#65a30d", "#475569",
]

# Plant-loop type -> (label, accent color).
_LOOP_TYPE = {
    "Heating": ("Heating", "#dc2626"),
    "Cooling": ("Cooling", "#0284c7"),
    "Condenser": ("Condenser", "#475569"),
}


# --------------------------------------------------------------------------- #
# Extraction
# --------------------------------------------------------------------------- #


@dataclass
class LoopInfo:
    name: str
    kind: str          # plant: Heating/Cooling/Condenser; air: ""
    accent: str
    detail: str        # short equipment summary
    extra: str = ""    # right-aligned metric (e.g. exit temp, # zones)


@dataclass
class SpaceTypeLoadRow:
    """Internal loads for one space type, area-weighted across its spaces."""

    name: str
    area_m2: float
    lpd_w_m2: float                    # lighting power density
    lpd_uniform: bool                  # same LPD on every space of this type
    epd_w_m2: float                    # electric equipment power density
    epd_uniform: bool
    occ_m2_per_person: float | None    # None when the group has no occupants
    occ_uniform: bool                  # same occupant density on every space
    oa_cfm_per_ft2: float              # design outdoor air, total flow / area


@dataclass
class ModelSummary:
    building: str
    floor_area_m2: float
    conditioned_m2: float
    n_spaces: int
    n_zones: int
    n_conditioned_zones: int
    n_space_types: int
    n_stories: int
    n_air_loops: int
    n_plant_loops: int
    n_zone_hvac: int
    space_type_areas: list[tuple[str, float]]
    internal_loads: list[SpaceTypeLoadRow]
    zone_equipment: list[tuple[str, int]]
    plant_loops: list[LoopInfo]
    air_loops: list[LoopInfo]
    envelope: list[tuple[str, str]] = field(default_factory=list)


def _safe(fn, default=None):
    try:
        return fn()
    except (AttributeError, Exception):
        return default


def _zone_is_conditioned(zone) -> bool:
    if _safe(lambda: zone.thermostatSetpointDualSetpoint().is_initialized(), False):
        return True
    if _safe(lambda: len(list(zone.equipment())) > 0, False):
        return True
    if _safe(lambda: len(list(zone.airLoopHVACs())) > 0, False):
        return True
    return False


def _plant_loop_info(loop) -> LoopInfo:
    kind = _safe(lambda: loop.sizingPlant().loopType(), "") or ""
    label, accent = _LOOP_TYPE.get(kind, (kind or "Loop", "#4f46e5"))
    # Supply equipment names, nodes/pumps aside, for a one-line summary.
    names: list[str] = []
    for comp in _safe(lambda: list(loop.supplyComponents()), []) or []:
        idd = _idd_type(comp)
        if idd == "OS:Node" or "Splitter" in idd or "Mixer" in idd or "Pipe" in idd:
            continue
        names.append(_type_label(comp))
    seen: list[str] = []
    for nm in names:
        if nm not in seen:
            seen.append(nm)
    exit_t = _safe(lambda: loop.sizingPlant().designLoopExitTemperature())
    delta = _safe(lambda: loop.sizingPlant().loopDesignTemperatureDifference())
    extra = ""
    if exit_t is not None:
        extra = f"{exit_t:g}°C"
        if delta is not None:
            extra += f" Δ{delta:g}"
    return LoopInfo(
        name=loop.nameString().strip() or "Plant Loop",
        kind=label,
        accent=accent,
        detail=" · ".join(seen[:4]) or "—",
        extra=extra,
    )


def _air_loop_info(loop) -> LoopInfo:
    n_zones = _safe(lambda: len(list(loop.thermalZones())), 0) or 0
    has_oa = _safe(
        lambda: loop.airLoopHVACOutdoorAirSystem().is_initialized(), False
    )
    names: list[str] = []
    for comp in _safe(lambda: list(loop.supplyComponents()), []) or []:
        idd = _idd_type(comp)
        if idd == "OS:Node" or "Splitter" in idd or "Mixer" in idd:
            continue
        names.append(_type_label(comp))
    seen: list[str] = []
    for nm in names:
        if nm not in seen:
            seen.append(nm)
    detail = " · ".join(seen[:4]) or "—"
    if has_oa and "OA System" not in detail:
        detail = "OA · " + detail
    return LoopInfo(
        name=loop.nameString().strip() or "Air Loop",
        kind="",
        accent="#1e40af",
        detail=detail,
        extra=f"{n_zones} zone" + ("s" if n_zones != 1 else ""),
    )


def _space_oa_flow_m3s(space, area_m2: float, people: float) -> float:
    """Design outdoor-air flow for one space, in m3/s.

    Sums every DesignSpecification:OutdoorAir component (per-area, per-person,
    flat flow, air-changes) regardless of the object's own ``outdoorAirMethod``
    ("Sum" vs "Maximum") — an approximation for the rare "Maximum" case, exact
    for "Sum" (the method this repo's factories always use).
    ``Space.designSpecificationOutdoorAir()`` already resolves the normal
    space -> space-type inheritance, so no separate space-type fallback here.
    """
    dsoa_opt = _safe(lambda: space.designSpecificationOutdoorAir())
    if dsoa_opt is None or not _safe(lambda: dsoa_opt.is_initialized(), False):
        return 0.0
    dsoa = dsoa_opt.get()
    per_area = _safe(lambda: dsoa.outdoorAirFlowperFloorArea(), 0.0) or 0.0
    per_person = _safe(lambda: dsoa.outdoorAirFlowperPerson(), 0.0) or 0.0
    flow = _safe(lambda: dsoa.outdoorAirFlowRate(), 0.0) or 0.0
    ach = _safe(lambda: dsoa.outdoorAirFlowAirChangesperHour(), 0.0) or 0.0
    volume = _safe(lambda: space.volume(), 0.0) or 0.0
    return per_area * area_m2 + per_person * people + flow + ach * volume / 3600.0


def _values_uniform(values: list[float]) -> bool:
    """True when every value is within tolerance of the group's range.

    A relative + absolute tolerance (rather than exact float equality) so
    that a shared space-type-level load — which should compute identically on
    every space — isn't flagged as "different" by floating-point noise, while
    a load that genuinely varies space to space (e.g. a per-space process load
    layered on a shared space-type equipment definition) still reads as mixed.
    """
    if len(values) <= 1:
        return True
    lo, hi = min(values), max(values)
    tol = max(1e-6, 1e-4 * max(abs(lo), abs(hi)))
    return (hi - lo) <= tol


def _space_type_load_row(name: str, rows: list[tuple[float, float, float, float, float]]) -> SpaceTypeLoadRow:
    """Aggregate one space type's per-space (area, lpd, epd, people, oa_m3s) rows."""
    total_area = sum(r[0] for r in rows)
    total_people = sum(r[3] for r in rows)
    total_oa_m3s = sum(r[4] for r in rows)

    lpd_avg = sum(r[0] * r[1] for r in rows) / total_area if total_area else 0.0
    epd_avg = sum(r[0] * r[2] for r in rows) / total_area if total_area else 0.0
    occ_m2_per_person = (total_area / total_people) if total_people > 0 else None
    oa_cfm_per_ft2 = (
        (total_oa_m3s * M3S_TO_CFM) / (total_area * M2_TO_FT2) if total_area else 0.0
    )

    # Occupancy uniformity is checked on density (people/m2), not the derived
    # m2/person, so an unoccupied space reads as "0", not an undefined ratio.
    occ_density = [(r[3] / r[0]) if r[0] > 0 else 0.0 for r in rows]

    return SpaceTypeLoadRow(
        name=name,
        area_m2=total_area,
        lpd_w_m2=lpd_avg,
        lpd_uniform=_values_uniform([r[1] for r in rows]),
        epd_w_m2=epd_avg,
        epd_uniform=_values_uniform([r[2] for r in rows]),
        occ_m2_per_person=occ_m2_per_person,
        occ_uniform=_values_uniform(occ_density),
        oa_cfm_per_ft2=oa_cfm_per_ft2,
    )


def _envelope(model) -> list[tuple[str, str]]:
    """Best-effort envelope metrics; any that fail are simply omitted."""
    rows: list[tuple[str, str]] = []
    wall = 0.0
    window = 0.0
    for space in _safe(lambda: list(model.getSpaces()), []) or []:
        wall += _safe(lambda: space.exteriorWallArea(), 0.0) or 0.0
    for sub in _safe(lambda: list(model.getSubSurfaces()), []) or []:
        kind = (_safe(lambda: sub.subSurfaceType(), "") or "").lower()
        if "window" in kind or "glass" in kind:
            window += _safe(lambda: sub.grossArea(), 0.0) or 0.0
    if wall > 0:
        rows.append(("Exterior Wall Area", _area_str(wall)))
    if window > 0:
        rows.append(("Window Area", _area_str(window)))
        if wall > 0:
            rows.append(("Window-to-Wall Ratio", f"{window / wall * 100:.0f}%"))
    return rows


def extract_model_summary(model) -> ModelSummary:
    spaces = _safe(lambda: list(model.getSpaces()), []) or []
    zones = _safe(lambda: list(model.getThermalZones()), []) or []
    air_loops = _safe(lambda: list(model.getAirLoopHVACs()), []) or []
    plant_loops = _safe(lambda: list(model.getPlantLoops()), []) or []
    space_types = _safe(lambda: list(model.getSpaceTypes()), []) or []
    stories = _safe(lambda: list(model.getBuildingStorys()), []) or []
    zone_hvac = _safe(lambda: list(model.getZoneHVACComponents()), []) or []

    conditioned_zone_ids = {
        str(_safe(lambda: z.handle()))
        for z in zones
        if _zone_is_conditioned(z)
    }

    floor_area = 0.0
    conditioned = 0.0
    type_areas: dict[str, float] = defaultdict(float)
    # Per space type: (area, lpd, epd, people, oa_m3s) for every space of that
    # type, feeding the internal-loads table (space-type-uniformity check).
    type_loads: dict[str, list[tuple[float, float, float, float, float]]] = defaultdict(list)
    for space in spaces:
        area = _safe(lambda: space.floorArea(), 0.0) or 0.0
        floor_area += area
        st = _safe(lambda: space.spaceType())
        st_name = (
            st.get().nameString().strip()
            if st is not None and st.is_initialized()
            else "(Unassigned)"
        )
        type_areas[st_name] += area
        zone = _safe(lambda: space.thermalZone())
        if zone is not None and zone.is_initialized():
            if str(zone.get().handle()) in conditioned_zone_ids:
                conditioned += area

        if area > 0:
            lpd = _safe(lambda: space.lightingPowerPerFloorArea(), 0.0) or 0.0
            epd = _safe(lambda: space.electricEquipmentPowerPerFloorArea(), 0.0) or 0.0
            people = _safe(lambda: space.numberOfPeople(), 0.0) or 0.0
            oa_m3s = _space_oa_flow_m3s(space, area, people)
            type_loads[st_name].append((area, lpd, epd, people, oa_m3s))

    space_type_areas = sorted(
        type_areas.items(), key=lambda kv: kv[1], reverse=True
    )
    internal_loads = [
        _space_type_load_row(name, type_loads.get(name, []))
        for name, _ in space_type_areas
    ]

    equip_counts = Counter(_type_label(z) for z in zone_hvac)
    zone_equipment = sorted(
        equip_counts.items(), key=lambda kv: kv[1], reverse=True
    )

    return ModelSummary(
        building=_safe(lambda: model.getBuilding().nameString().strip(), "") or "Model",
        floor_area_m2=floor_area,
        conditioned_m2=conditioned,
        n_spaces=len(spaces),
        n_zones=len(zones),
        n_conditioned_zones=len(conditioned_zone_ids),
        n_space_types=len(space_types),
        n_stories=len(stories),
        n_air_loops=len(air_loops),
        n_plant_loops=len(plant_loops),
        n_zone_hvac=len(zone_hvac),
        space_type_areas=space_type_areas,
        internal_loads=internal_loads,
        zone_equipment=zone_equipment,
        plant_loops=[_plant_loop_info(p) for p in plant_loops],
        air_loops=[_air_loop_info(a) for a in air_loops],
        envelope=_envelope(model),
    )


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #


def _area_str(m2: float) -> str:
    return f"{m2:,.0f} m²"


def _fmt(m2: float) -> str:
    return f"{m2:,.0f}"


def _donut_svg(slices: list[tuple[str, float, str]], total: float) -> str:
    """A donut chart; *slices* is (label, value, color), drawn clockwise."""
    cx = cy = 92.0
    r_out, r_in = 84.0, 50.0
    if total <= 0:
        return (
            f'<svg viewBox="0 0 184 184" width="184" height="184">'
            f'<circle cx="{cx}" cy="{cy}" r="{r_out}" fill="#e5e8ec"/></svg>'
        )
    parts = [f'<svg viewBox="0 0 184 184" width="184" height="184">']
    angle = -90.0
    for _label, value, color in slices:
        frac = value / total
        if frac <= 0:
            continue
        sweep = frac * 360.0
        a1 = angle + sweep
        if frac >= 0.9999:
            parts.append(f'<circle cx="{cx}" cy="{cy}" r="{r_out}" fill="{color}"/>')
        else:
            x0 = cx + r_out * math.cos(math.radians(angle))
            y0 = cy + r_out * math.sin(math.radians(angle))
            x1 = cx + r_out * math.cos(math.radians(a1))
            y1 = cy + r_out * math.sin(math.radians(a1))
            large = 1 if sweep > 180 else 0
            parts.append(
                f'<path d="M {cx:.2f} {cy:.2f} L {x0:.2f} {y0:.2f} '
                f'A {r_out} {r_out} 0 {large} 1 {x1:.2f} {y1:.2f} Z" '
                f'fill="{color}"/>'
            )
        angle = a1
    parts.append(f'<circle cx="{cx}" cy="{cy}" r="{r_in}" fill="#ffffff"/>')
    parts.append(
        f'<text x="{cx}" y="{cy - 4}" text-anchor="middle" '
        f'font-size="20" font-weight="700" fill="#1f2933">{_fmt(total)}</text>'
        f'<text x="{cx}" y="{cy + 14}" text-anchor="middle" '
        f'font-size="11" fill="#64748b">m² total</text>'
    )
    parts.append("</svg>")
    return "".join(parts)


def _kpi(label: str, value: str, sub: str = "") -> str:
    sub_html = f'<div class="kpi-sub">{_esc(sub)}</div>' if sub else ""
    return (
        f'<div class="kpi"><div class="kpi-val">{_esc(value)}</div>'
        f'<div class="kpi-lbl">{_esc(label)}</div>{sub_html}</div>'
    )


def _legend_rows(slices: list[tuple[str, float, str]], total: float) -> str:
    rows = []
    for label, value, color in slices:
        pct = (value / total * 100) if total else 0
        rows.append(
            f'<div class="lg-row"><span class="sw" style="background:{color}"></span>'
            f'<span class="lg-name" title="{_esc(label)}">{_esc(label)}</span>'
            f'<span class="lg-val">{_fmt(value)} m²</span>'
            f'<span class="lg-pct">{pct:.0f}%</span></div>'
        )
    return "".join(rows)


def _il_cls(uniform: bool) -> str:
    return "il-ok" if uniform else "il-mixed"


def _internal_loads_table(rows: list[SpaceTypeLoadRow]) -> str:
    """Space-type internal-loads table: LPD, EPD, occupancy, outdoor air.

    LPD/EPD/occupancy cells are colored green when every space of that type
    computes the same value (a shared space-type-level load, unmodified per
    space) and yellow when they differ (a per-space override or additional
    load). Outdoor air is left uncolored — a per-person OA component varies
    with occupancy by design, so "different" there is not itself a finding.
    """
    if not rows:
        body = '<tr><td colspan="6" class="empty">No spaces.</td></tr>'
    else:
        trs = []
        for r in rows:
            occ = f"{r.occ_m2_per_person:.1f}" if r.occ_m2_per_person else "—"
            trs.append(
                f'<tr>'
                f'<td class="il-name" title="{_esc(r.name)}">{_esc(r.name)}</td>'
                f'<td class="il-num">{_fmt(r.area_m2)}</td>'
                f'<td class="il-num {_il_cls(r.lpd_uniform)}">{r.lpd_w_m2:.1f}</td>'
                f'<td class="il-num {_il_cls(r.epd_uniform)}">{r.epd_w_m2:.1f}</td>'
                f'<td class="il-num {_il_cls(r.occ_uniform)}">{occ}</td>'
                f'<td class="il-num">{r.oa_cfm_per_ft2:.2f}</td>'
                f'</tr>'
            )
        body = "".join(trs)
    return (
        '<table class="il-table"><thead><tr>'
        "<th>Space Type</th><th>Area<br>m²</th><th>LPD<br>W/m²</th>"
        "<th>EPD<br>W/m²</th><th>Occ.<br>m²/p</th><th>OA<br>cfm/ft²</th>"
        f"</tr></thead><tbody>{body}</tbody></table>"
        '<div class="il-note">'
        '<span class="il-dot il-dot-ok"></span>uniform across space type'
        '<span class="il-dot il-dot-mixed"></span>varies by space'
        "</div>"
    )


def _bar_rows(items: list[tuple[str, int]]) -> str:
    if not items:
        return '<div class="empty">No zone HVAC equipment in this model.</div>'
    top = max(v for _, v in items)
    rows = []
    for label, value in items:
        w = max(4.0, value / top * 100.0)
        rows.append(
            f'<div class="bar-row"><span class="bar-lbl" title="{_esc(label)}">'
            f'{_esc(label)}</span>'
            f'<span class="bar-track"><span class="bar-fill" '
            f'style="width:{w:.1f}%"></span></span>'
            f'<span class="bar-val">{value}</span></div>'
        )
    return "".join(rows)


def _loop_rows(loops: list[LoopInfo], empty: str) -> str:
    if not loops:
        return f'<div class="empty">{_esc(empty)}</div>'
    rows = []
    for lp in loops:
        badge = (
            f'<span class="badge" style="background:{lp.accent}">{_esc(lp.kind)}</span>'
            if lp.kind
            else ""
        )
        extra = f'<span class="loop-extra">{_esc(lp.extra)}</span>' if lp.extra else ""
        rows.append(
            f'<div class="loop-row" style="border-left-color:{lp.accent}">'
            f'<div class="loop-head">{badge}'
            f'<span class="loop-name" title="{_esc(lp.name)}">{_esc(lp.name)}</span>'
            f'{extra}</div>'
            f'<div class="loop-detail">{_esc(lp.detail)}</div></div>'
        )
    return "".join(rows)


def _metric_rows(rows: list[tuple[str, str]]) -> str:
    if not rows:
        return '<div class="empty">No envelope data.</div>'
    return "".join(
        f'<div class="mx-row"><span class="mx-k">{_esc(k)}</span>'
        f'<span class="mx-v">{_esc(v)}</span></div>'
        for k, v in rows
    )


_CSS = """
#{wid} {{ box-sizing: border-box; background: #eef1f5; border: 1px solid #c2c7cf;
  border-radius: 10px; padding: 14px; font: 13px "Segoe UI", Arial, sans-serif;
  color: #1f2933; }}
#{wid} * {{ box-sizing: border-box; }}
#{wid} .dash-head {{ display: flex; align-items: baseline; gap: 12px;
  margin-bottom: 12px; }}
#{wid} .dash-head .t {{ font-size: 18px; font-weight: 700; }}
#{wid} .dash-head .s {{ color: #64748b; font-size: 12px; }}
#{wid} .kpi-row {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px;
  margin-bottom: 12px; }}
#{wid} .kpi {{ background: #fff; border: 1px solid #d7dce3; border-radius: 8px;
  padding: 10px 12px; }}
#{wid} .kpi-val {{ font-size: 22px; font-weight: 700; line-height: 1.1; }}
#{wid} .kpi-lbl {{ color: #5b6470; font-size: 11px; text-transform: uppercase;
  letter-spacing: .03em; margin-top: 2px; }}
#{wid} .kpi-sub {{ color: #94a3b8; font-size: 11px; margin-top: 1px; }}
#{wid} .grid {{ display: grid; grid-template-columns: 1.4fr 1fr; gap: 12px; }}
#{wid} .card {{ background: #fff; border: 1px solid #d7dce3; border-radius: 8px;
  padding: 12px 14px; }}
#{wid} .card h3 {{ margin: 0 0 10px; font-size: 13px; font-weight: 700;
  color: #334155; }}
#{wid} .card.full {{ grid-column: 1 / -1; }}
#{wid} .il-wrap {{ display: flex; gap: 20px; align-items: flex-start; flex-wrap: wrap; }}
#{wid} .pie-wrap {{ display: flex; gap: 16px; align-items: center; flex: none; }}
#{wid} .legend {{ flex: 1 1 auto; min-width: 0; }}
#{wid} .il-table-wrap {{ flex: 1 1 360px; min-width: 300px; overflow-x: auto; }}
#{wid} .il-table {{ border-collapse: collapse; width: 100%; font-size: 11px; }}
#{wid} .il-table th {{ text-align: right; color: #5b6470; font-weight: 600;
  font-size: 9px; text-transform: uppercase; letter-spacing: .02em;
  line-height: 1.3; padding: 3px 6px; border-bottom: 1px solid #d7dce3; }}
#{wid} .il-table th:first-child {{ text-align: left; }}
#{wid} .il-table td {{ padding: 3px 6px; border-bottom: 1px solid #eef1f5; }}
#{wid} .il-table td.il-num {{ text-align: right; font-variant-numeric: tabular-nums; }}
#{wid} .il-name {{ max-width: 150px; overflow: hidden; text-overflow: ellipsis;
  white-space: nowrap; }}
#{wid} .il-ok {{ background: #dcfce7; color: #166534; border-radius: 4px;
  font-weight: 600; }}
#{wid} .il-mixed {{ background: #fef9c3; color: #854d0e; border-radius: 4px;
  font-weight: 600; }}
#{wid} .il-note {{ margin-top: 6px; font-size: 10px; color: #64748b; }}
#{wid} .il-dot {{ display: inline-block; width: 9px; height: 9px; border-radius: 2px;
  margin: 0 5px 0 10px; vertical-align: middle; }}
#{wid} .il-dot:first-child {{ margin-left: 0; }}
#{wid} .il-dot-ok {{ background: #4ade80; }}
#{wid} .il-dot-mixed {{ background: #facc15; }}
#{wid} .lg-row {{ display: flex; align-items: center; gap: 8px; padding: 2px 0;
  font-size: 12px; }}
#{wid} .sw {{ width: 11px; height: 11px; border-radius: 3px; flex: none; }}
#{wid} .lg-name {{ flex: 1 1 auto; overflow: hidden; text-overflow: ellipsis;
  white-space: nowrap; }}
#{wid} .lg-val {{ color: #475569; flex: none; }}
#{wid} .lg-pct {{ color: #94a3b8; width: 34px; text-align: right; flex: none; }}
#{wid} .bar-row {{ display: flex; align-items: center; gap: 8px; padding: 3px 0;
  font-size: 12px; }}
#{wid} .bar-lbl {{ width: 38%; overflow: hidden; text-overflow: ellipsis;
  white-space: nowrap; }}
#{wid} .bar-track {{ flex: 1 1 auto; background: #eef2f7; border-radius: 4px;
  height: 14px; overflow: hidden; }}
#{wid} .bar-fill {{ display: block; height: 100%; background: #2563eb;
  border-radius: 4px; }}
#{wid} .bar-val {{ width: 26px; text-align: right; color: #475569; flex: none; }}
#{wid} .loop-row {{ border: 1px solid #e2e6eb; border-left-width: 4px;
  border-radius: 6px; padding: 7px 10px; margin-bottom: 7px; }}
#{wid} .loop-head {{ display: flex; align-items: center; gap: 7px; }}
#{wid} .badge {{ color: #fff; font-size: 10px; font-weight: 700; padding: 1px 7px;
  border-radius: 10px; flex: none; }}
#{wid} .loop-name {{ font-weight: 600; flex: 1 1 auto; overflow: hidden;
  text-overflow: ellipsis; white-space: nowrap; }}
#{wid} .loop-extra {{ color: #475569; font-size: 11px; flex: none; }}
#{wid} .loop-detail {{ color: #64748b; font-size: 11px; margin-top: 2px;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
#{wid} .mx-row {{ display: flex; justify-content: space-between; padding: 4px 0;
  border-bottom: 1px solid #eef1f5; font-size: 12px; }}
#{wid} .mx-k {{ color: #5b6470; }}
#{wid} .mx-v {{ font-weight: 600; }}
#{wid} .empty {{ color: #94a3b8; font-style: italic; font-size: 12px;
  padding: 6px 0; }}
#{wid} .tab-strip {{ display: flex; gap: 4px; border-bottom: 1px solid #d7dce3;
  margin-bottom: 12px; flex-wrap: wrap; }}
#{wid} .tab-btn {{ cursor: pointer; border: 1px solid transparent;
  border-bottom: none; border-radius: 6px 6px 0 0; padding: 7px 14px;
  margin-bottom: -1px; background: transparent; color: #5b6470; font: inherit;
  font-weight: 600; font-size: 13px; }}
#{wid} .tab-btn:hover {{ color: #1f2933; }}
#{wid} .tab-btn.active {{ color: #1f2933; background: #fff;
  border-color: #d7dce3 #d7dce3 #fff; }}
#{wid} .tab-panel {{ display: none; }}
#{wid} .tab-panel.active {{ display: block; }}
#{wid} .tab-strip.sub {{ border-bottom: none; margin-bottom: 10px; gap: 6px; }}
#{wid} .tab-strip.sub .tab-btn {{ border: 1px solid #d7dce3; border-radius: 999px;
  padding: 4px 12px; margin-bottom: 0; font-size: 12px; background: #fff; }}
#{wid} .tab-strip.sub .tab-btn.active {{ background: #2563eb; color: #fff;
  border-color: #2563eb; }}
"""

# Scoped to #{wid} so several dashboards can sit on one page without cross-
# talk. Each ``.tab-strip`` toggles only its own next-sibling ``.tab-panels``,
# walking that container's *direct* children only (not `querySelectorAll`),
# so a sub-tab strip nested inside one tab's content switches independently
# of the outer strip that contains it.
_TABS_JS = """
(function() {{
  var root = document.getElementById("{wid}");
  if (!root) return;
  Array.prototype.slice.call(root.querySelectorAll('.tab-strip')).forEach(function(strip) {{
    var panels = strip.nextElementSibling;
    if (!panels || !panels.classList.contains('tab-panels')) return;
    Array.prototype.slice.call(strip.querySelectorAll('.tab-btn')).forEach(function(btn) {{
      btn.addEventListener('click', function() {{
        var tid = btn.getAttribute('data-tab');
        Array.prototype.slice.call(strip.querySelectorAll('.tab-btn')).forEach(function(b) {{
          b.classList.toggle('active', b === btn);
        }});
        Array.prototype.slice.call(panels.children).forEach(function(p) {{
          if (!p.classList.contains('tab-panel')) return;
          p.classList.toggle('active', p.getAttribute('data-tab') === tid);
        }});
      }});
    }});
  }});
}})();
"""


def _tabs_html(tabs: list[tuple[str, str]], *, sub: bool = False, active: int = 0) -> str:
    """A client-side tab strip: *tabs* is a list of ``(label, content_html)``.

    Nesting works for free — build a second, ``sub=True`` strip and place it
    inside one tab's own content; the shared ``_TABS_JS`` above only touches
    each strip's own sibling panel container, so the inner strip switches
    without disturbing the outer one.
    """
    strip_cls = "tab-strip sub" if sub else "tab-strip"
    buttons = []
    panels = []
    for i, (label, content) in enumerate(tabs):
        is_active = " active" if i == active else ""
        buttons.append(f'<button class="tab-btn{is_active}" data-tab="{i}">{_esc(label)}</button>')
        panels.append(f'<div class="tab-panel{is_active}" data-tab="{i}">{content}</div>')
    return (
        f'<div class="{strip_cls}">{"".join(buttons)}</div>'
        f'<div class="tab-panels">{"".join(panels)}</div>'
    )


def _tab_or_empty(build) -> str:
    """Run a gallery-building callable, falling back to a quiet empty state.

    A single broken tab (e.g. an SDK edge case in one collection) shouldn't
    take down the rest of the dashboard.
    """
    try:
        return build()
    except Exception as exc:
        return f'<div class="empty">Could not render this tab: {_esc(exc)}</div>'


class ModelDashboard:
    """IPython-displayable "model at a glance" dashboard.

    ``model``, when given, is the *wrapped* Osmosis ``Model`` (not the raw SDK
    object ``summary`` was extracted from) — it's what lets ``_repr_html_``
    build the Schedules / Zones / Air Loops / Plants tabs from
    ``model.schedule_constants`` etc., the exact same
    ``DiagramCollection``s those properties normally return. ``None`` (the
    default, for a caller that only has a ``ModelSummary``) renders just the
    Overview content, with no tab strip at all.
    """

    def __init__(self, summary: ModelSummary, model=None):
        self.summary = summary
        self.model = model

    def _repr_mimebundle_(self, include=None, exclude=None):
        return {"text/html": self._repr_html_()}

    def _repr_html_(self) -> str:
        s = self.summary
        wid = "osm-dash-" + uuid.uuid4().hex
        css = _CSS.format(wid=wid)

        cond_pct = (
            f"{s.conditioned_m2 / s.floor_area_m2 * 100:.0f}% conditioned"
            if s.floor_area_m2
            else ""
        )
        ft2 = f"{s.floor_area_m2 * M2_TO_FT2:,.0f} ft²"
        kpis = "".join([
            _kpi("Floor Area", _area_str(s.floor_area_m2), ft2),
            _kpi("Thermal Zones", str(s.n_zones),
                 f"{s.n_conditioned_zones} conditioned"),
            _kpi("Spaces", str(s.n_spaces),
                 f"{s.n_stories} stor" + ("y" if s.n_stories == 1 else "ies")),
            _kpi("Space Types", str(s.n_space_types)),
            _kpi("Air Loops", str(s.n_air_loops)),
            _kpi("Plant Loops", str(s.n_plant_loops)),
            _kpi("Zone HVAC", str(s.n_zone_hvac)),
            _kpi("Conditioned", _area_str(s.conditioned_m2), cond_pct),
        ])

        # Donut: top 8 space types + "Other".
        ranked = s.space_type_areas
        head = ranked[:8]
        tail = ranked[8:]
        slices = [
            (name, area, _PALETTE[i % len(_PALETTE)])
            for i, (name, area) in enumerate(head)
        ]
        if tail:
            slices.append(("Other", sum(a for _, a in tail), "#cbd5e1"))
        total = sum(a for _, a in ranked)
        donut = _donut_svg(slices, total)
        legend = _legend_rows(slices, total) or '<div class="empty">No spaces.</div>'
        loads_table = _internal_loads_table(s.internal_loads)

        overview_html = f"""
  <div class="kpi-row">{kpis}</div>
  <div class="grid">
    <div class="card full">
      <h3>Floor Area &amp; Internal Loads by Space Type</h3>
      <div class="il-wrap">
        <div class="pie-wrap">{donut}<div class="legend">{legend}</div></div>
        <div class="il-table-wrap">{loads_table}</div>
      </div>
    </div>
    <div class="card">
      <h3>Zone Equipment</h3>
      {_bar_rows(s.zone_equipment)}
    </div>
    <div class="card">
      <h3>Building Envelope</h3>
      {_metric_rows(s.envelope)}
    </div>
    <div class="card">
      <h3>Plant Loops</h3>
      {_loop_rows(s.plant_loops, 'No plant loops.')}
    </div>
    <div class="card">
      <h3>Air Loops</h3>
      {_loop_rows(s.air_loops, 'No air loops.')}
    </div>
  </div>
"""

        model = self.model
        if model is not None:
            schedules_html = _tab_or_empty(lambda: _tabs_html(
                [
                    ("Constants", model.schedule_constants._build_gallery()._repr_html_()),
                    ("Rulesets", model.schedule_rulesets._build_gallery(
                        title="Rule-Based Schedules")._repr_html_()),
                ],
                sub=True,
            ))
            zones_html = _tab_or_empty(
                lambda: model.thermal_zones._build_gallery()._repr_html_()
            )
            air_loops_html = _tab_or_empty(lambda: _tabs_html(
                [
                    ("Air Loops", model.air_loops._build_gallery()._repr_html_()),
                    ("Dedicated OA Systems",
                     model.air_loop_hvac_dedicated_outdoor_air_systems._build_gallery()._repr_html_()),
                ],
                sub=True,
            ))
            plants_html = _tab_or_empty(
                lambda: model.plants._build_gallery()._repr_html_()
            )
            body = _tabs_html([
                ("Overview", overview_html),
                ("Schedules", schedules_html),
                ("Zones", zones_html),
                ("Air Loops", air_loops_html),
                ("Plants", plants_html),
            ])
            script = f"<script>{_TABS_JS.format(wid=wid)}</script>"
        else:
            # No wrapped Model to build the other tabs from — Overview only,
            # matching this class's pre-tabs behavior.
            body = overview_html
            script = ""

        return f"""
<div id="{wid}">
  <style>{css}</style>
  <div class="dash-head">
    <span class="t">{_esc(s.building or 'Model')}</span>
    <span class="s">{_area_str(s.floor_area_m2)} · {s.n_zones} zones · {s.n_spaces} spaces · {s.n_space_types} space types</span>
  </div>
  {body}
  {script}
</div>
"""


def render_model(model) -> ModelDashboard:
    """Build the dashboard for ``model``, the *wrapped* Osmosis ``Model``.

    Extraction for the Overview tab still works off the raw SDK object
    (``model.raw``); the wrapped ``model`` itself is kept on the returned
    ``ModelDashboard`` so its ``_repr_html_`` can build the Schedules / Zones
    / Air Loops / Plants tabs from ``model.schedule_constants`` and friends.
    """
    return ModelDashboard(extract_model_summary(model.raw), model)
