"""A "model at a glance" dashboard for a Jupyter notebook.

``Model.show()`` renders this: a self-contained HTML/SVG panel summarizing the
whole OpenStudio model — headline KPIs (floor area, zone/space/loop counts), a
space-type-by-area donut, a zone-equipment bar chart, and compact cards for the
plant loops, air loops, and building envelope. No external dependencies; the
markup is inline so it travels with the notebook.
"""

from __future__ import annotations

import html
import math
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from .mermaid import _idd_type, _type_label

M2_TO_FT2 = 10.7639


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

    space_type_areas = sorted(
        type_areas.items(), key=lambda kv: kv[1], reverse=True
    )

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
#{wid} .pie-wrap {{ display: flex; gap: 16px; align-items: center; }}
#{wid} .legend {{ flex: 1 1 auto; min-width: 0; }}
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
"""


class ModelDashboard:
    """IPython-displayable "model at a glance" dashboard."""

    def __init__(self, summary: ModelSummary):
        self.summary = summary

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

        return f"""
<div id="{wid}">
  <style>{css}</style>
  <div class="dash-head">
    <span class="t">{_esc(s.building or 'Model')}</span>
    <span class="s">{_area_str(s.floor_area_m2)} · {s.n_zones} zones · {s.n_spaces} spaces · {s.n_space_types} space types</span>
  </div>
  <div class="kpi-row">{kpis}</div>
  <div class="grid">
    <div class="card full">
      <h3>Floor Area by Space Type</h3>
      <div class="pie-wrap">{donut}<div class="legend">{legend}</div></div>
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
</div>
"""


def render_model(model) -> ModelDashboard:
    return ModelDashboard(extract_model_summary(model))
