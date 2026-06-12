"""Interactive 2D floor-plan viewer for a Jupyter notebook.

``Model.floor_plan()`` renders this: a top-down plan of the building's spaces,
one selectable level at a time.

Layout: a searchable space list down the left (grouped by level, selection
synced both ways with the plan — clicking a row focuses the camera on that
space; clicking a space scrolls its row into view), the plan in the middle
with pan/zoom and an auto-fit camera, and a right panel holding the selected
space's properties plus the color legend. A "Color By" selector switches
coloring between Space Type, Thermal Zone, Heating Plant, Cooling Plant,
Construction Set, and any Space Additional Property. Dark theme by default;
pass ``theme="light"`` for the light variant. Self-contained inline
HTML/SVG/JS — no dependencies.
"""

from __future__ import annotations

import html
import json
import uuid
from dataclasses import dataclass, field

_PALETTE = [
    "#5B8DEF", "#34C39A", "#F5B83D", "#EE6C6C", "#9B7BF2",
    "#39C3DD", "#F2924C", "#EC74B5", "#9CCF3F", "#8E9DB3",
    "#3DC9B4", "#BB7DEB", "#E3C53C", "#6BD493", "#E58E8E",
    "#5CC8E8", "#C99BEF", "#52CFA6",
]
_NONE_COLOR_LIGHT = "#cfd6df"
_NONE_COLOR_DARK = "#3b4a63"
M2_TO_FT2 = 10.7639

# Theme tokens formatted into the CSS template. "icon" is the hex (no '#') of
# the search magnifier stroke, URL-encoded into an inline SVG background.
THEMES = {
    "dark": {
        "shell_bg": "#0b1220", "shell_border": "#22304a",
        "panel": "#101a2c", "panel2": "#0d1626",
        "border": "#1e2c44", "border2": "#27395a",
        "input_bg": "#0b1424", "hover": "#1a2740",
        "text": "#e6edf6", "text2": "#dbe5f1",
        "muted": "#8fa3bd", "faint": "#5f7390",
        "accent": "#60a5fa", "accent_strong": "#7ab5ff",
        "accent_soft": "#152a47", "accent_border": "#2f4d79",
        "chip_bg": "#16233a", "chip_active": "#1e2f4d",
        "stage": "#0d1422",
        "sp_stroke": "#0a101d",
        "lbl_fill": "#e6edf6", "lbl_stroke": "#0b1220",
        "shadow": "rgba(0,0,0,.5)",
        "scroll_thumb": "#2c3d5c", "scroll_thumb_hover": "#3d5278",
        "icon": "8fa3bd",
        "none_color": _NONE_COLOR_DARK,
        "sel_glow": "rgba(96,165,250,.55)",
    },
    "light": {
        "shell_bg": "#f1f5f9", "shell_border": "#dbe2ea",
        "panel": "#ffffff", "panel2": "#fbfcfe",
        "border": "#e5eaf0", "border2": "#e2e8f0",
        "input_bg": "#f8fafc", "hover": "#f1f5f9",
        "text": "#0f172a", "text2": "#1e293b",
        "muted": "#64748b", "faint": "#94a3b8",
        "accent": "#2563eb", "accent_strong": "#1d4ed8",
        "accent_soft": "#e8f0fe", "accent_border": "#bfd3f8",
        "chip_bg": "#f1f5f9", "chip_active": "#ffffff",
        "stage": "#e9eef4",
        "sp_stroke": "#41506b",
        "lbl_fill": "#1e293b", "lbl_stroke": "#ffffff",
        "shadow": "rgba(15,23,42,.12)",
        "scroll_thumb": "#cbd5e1", "scroll_thumb_hover": "#94a3b8",
        "icon": "94a3b8",
        "none_color": _NONE_COLOR_LIGHT,
        "sel_glow": "rgba(37,99,235,.55)",
    },
}


def _esc(text: str) -> str:
    return html.escape(str(text), quote=True)


# --------------------------------------------------------------------------- #
# Extraction
# --------------------------------------------------------------------------- #


@dataclass
class SpaceShape:
    cid: str
    name: str
    level: str
    space_type: str
    zone: str
    area_m2: float
    polygons: list[list[tuple[float, float]]]  # building-coordinate rings
    heating_plant: str = ""
    cooling_plant: str = ""
    construction_set: str = ""
    additional_props: dict = field(default_factory=dict)


@dataclass
class FloorPlanModel:
    levels: list[str]                     # ordered bottom -> top
    spaces: list[SpaceShape]
    space_types: list[str]                # distinct, for the legend/colors
    additional_prop_names: list[str] = field(default_factory=list)


def _safe(fn, default=None):
    try:
        return fn()
    except (AttributeError, Exception):
        return default


def _opt(value):
    if value is None:
        return None
    if hasattr(value, "is_initialized"):
        return value.get() if value.is_initialized() else None
    return value


def _space_floor_polygons(space) -> tuple[list[list[tuple[float, float]]], float]:
    """Return floor polygons in building (x, y) coords and a representative z."""
    transform = _safe(lambda: space.transformation())
    polygons: list[list[tuple[float, float]]] = []
    zs: list[float] = []
    for surface in _safe(lambda: list(space.surfaces()), []) or []:
        if (_safe(lambda: surface.surfaceType(), "") or "").strip().lower() != "floor":
            continue
        verts = _safe(lambda: surface.vertices(), []) or []
        if transform is not None:
            verts = _safe(lambda: transform * verts, verts) or verts
        ring = [(float(p.x()), float(p.y())) for p in verts]
        zs.extend(float(p.z()) for p in verts)
        if len(ring) >= 3:
            polygons.append(ring)
    return polygons, (min(zs) if zs else 0.0)


def _zone_plants(zone) -> tuple[str, str]:
    """Return (heating_plant_name, cooling_plant_name) for a thermal zone."""
    heating = ""
    cooling = ""
    if zone is None:
        return heating, cooling

    def _plant_name(comp):
        pl = _safe(lambda: comp.plantLoop())
        if pl is None:
            return ""
        if not _safe(lambda: pl.is_initialized(), False):
            return ""
        return _safe(lambda: pl.get().nameString().strip(), "") or ""

    # Air loops connected to the zone
    for al in _safe(lambda: list(zone.airLoopHVACs()), []) or []:
        for comp in _safe(lambda: list(al.components()), []) or []:
            idd = (_safe(lambda: comp.iddObjectType().valueName(), "") or "").lower()
            if "water" not in idd:
                continue
            name = _plant_name(comp)
            if not name:
                continue
            if "heating" in idd and not heating:
                heating = name
            elif "cooling" in idd and not cooling:
                cooling = name

    # Zone HVAC equipment (ZoneHVAC:* objects and their nested coils)
    for equip in _safe(lambda: list(zone.equipment()), []) or []:
        idd = (_safe(lambda: equip.iddObjectType().valueName(), "") or "").lower()
        name = _plant_name(equip)
        if name:
            if "heating" in idd and not heating:
                heating = name
            elif "cooling" in idd and not cooling:
                cooling = name
        # Try nested coil accessors (FCU, PTAC, PTHP, etc.)
        for attr in ("heatingCoil", "coolingCoil"):
            coil_opt = _safe(lambda: getattr(equip, attr, lambda: None)())
            if coil_opt is None:
                continue
            if not _safe(lambda: coil_opt.is_initialized(), False):
                continue
            coil = _safe(lambda: coil_opt.get())
            if coil is None:
                continue
            coil_idd = (_safe(lambda: coil.iddObjectType().valueName(), "") or "").lower()
            coil_name = _plant_name(coil)
            if coil_name:
                if "heating" in coil_idd and not heating:
                    heating = coil_name
                elif "cooling" in coil_idd and not cooling:
                    cooling = coil_name

    return heating, cooling


def _space_construction_set_name(space) -> str:
    cs = _opt(_safe(lambda: space.defaultConstructionSet()))
    return (cs.nameString().strip() if cs is not None else "") or ""


def _space_additional_props(space) -> dict[str, str]:
    ap = _safe(lambda: space.additionalProperties())
    if ap is None:
        return {}
    props: dict[str, str] = {}
    for feat_name in _safe(lambda: list(ap.featureNames()), []) or []:
        for getter in ("getFeatureAsString", "getFeatureAsDouble", "getFeatureAsBoolean"):
            val = _safe(lambda: getattr(ap, getter)(feat_name))
            if val is not None and _safe(lambda: val.is_initialized(), False):
                props[feat_name] = str(_safe(lambda: val.get(), ""))
                break
    return props


def extract_floor_plan(model) -> FloorPlanModel:
    spaces: list[SpaceShape] = []
    level_z: dict[str, float] = {}
    type_order: list[str] = []
    all_prop_names: list[str] = []

    for space in _safe(lambda: list(model.getSpaces()), []) or []:
        polygons, z = _space_floor_polygons(space)
        if not polygons:
            continue

        story = _opt(_safe(lambda: space.buildingStory()))
        level = (
            (story.nameString().strip() if story is not None else "") or "Unassigned"
        )
        level_z[level] = min(level_z.get(level, z), z)

        st = _opt(_safe(lambda: space.spaceType()))
        st_name = (st.nameString().strip() if st is not None else "") or "(Unassigned)"
        if st_name not in type_order:
            type_order.append(st_name)

        zone_raw = _opt(_safe(lambda: space.thermalZone()))
        zone_name = zone_raw.nameString().strip() if zone_raw is not None else ""

        heating, cooling = _zone_plants(zone_raw)
        cs_name = _space_construction_set_name(space)
        add_props = _space_additional_props(space)

        for pname in add_props:
            if pname not in all_prop_names:
                all_prop_names.append(pname)

        spaces.append(SpaceShape(
            cid="sp" + uuid.uuid4().hex[:10],
            name=space.nameString().strip() or "Space",
            level=level,
            space_type=st_name,
            zone=zone_name,
            area_m2=_safe(lambda: space.floorArea(), 0.0) or 0.0,
            polygons=polygons,
            heating_plant=heating,
            cooling_plant=cooling,
            construction_set=cs_name,
            additional_props=add_props,
        ))

    levels = sorted(level_z, key=lambda name: (level_z[name], name))
    return FloorPlanModel(
        levels=levels,
        spaces=spaces,
        space_types=sorted(type_order),
        additional_prop_names=sorted(all_prop_names),
    )


# --------------------------------------------------------------------------- #
# Geometry helpers
# --------------------------------------------------------------------------- #


def _centroid(ring: list[tuple[float, float]]) -> tuple[float, float]:
    n = len(ring)
    return (sum(x for x, _ in ring) / n, sum(y for _, y in ring) / n)


def _bounds(spaces: list[SpaceShape]) -> tuple[float, float, float, float]:
    xs: list[float] = []
    ys: list[float] = []
    for sp in spaces:
        for ring in sp.polygons:
            for x, y in ring:
                xs.append(x)
                ys.append(y)
    if not xs:
        return 0.0, 0.0, 1.0, 1.0
    return min(xs), min(ys), max(xs), max(ys)


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #

_CSS = """
#{wid} {{ box-sizing: border-box; background: {shell_bg};
  border: 1px solid {shell_border}; border-radius: 14px; padding: 0;
  overflow: hidden; color: {text};
  font: 13px/1.45 "Segoe UI", "Inter", Arial, sans-serif; }}
#{wid} * {{ box-sizing: border-box; }}
#{wid} button, #{wid} input, #{wid} select {{ font: inherit; color: inherit; }}

/* ---- slim themed scrollbars ---- */
#{wid} .fp-scroll {{ scrollbar-width: thin;
  scrollbar-color: {scroll_thumb} transparent; }}
#{wid} .fp-scroll::-webkit-scrollbar {{ width: 8px; height: 8px; }}
#{wid} .fp-scroll::-webkit-scrollbar-track {{ background: transparent; }}
#{wid} .fp-scroll::-webkit-scrollbar-thumb {{ background: {scroll_thumb};
  border-radius: 8px; border: 2px solid transparent; background-clip: content-box; }}
#{wid} .fp-scroll::-webkit-scrollbar-thumb:hover {{
  background: {scroll_thumb_hover}; background-clip: content-box; }}

/* ---- top toolbar ---- */
#{wid} .fp-top {{ display: flex; align-items: center; gap: 14px; flex-wrap: wrap;
  background: {panel}; border-bottom: 1px solid {border}; padding: 10px 16px; }}
#{wid} .fp-title {{ font-weight: 700; font-size: 15px; letter-spacing: -.01em;
  white-space: nowrap; color: {text}; }}
#{wid} .fp-count {{ font-size: 11.5px; color: {muted}; background: {chip_bg};
  border: 1px solid {border2}; border-radius: 999px; padding: 1px 9px;
  margin-left: 8px; font-weight: 600; }}
#{wid} .fp-levels {{ display: flex; gap: 2px; background: {chip_bg};
  border: 1px solid {border2}; border-radius: 9px; padding: 3px; }}
#{wid} .fp-levels button {{ cursor: pointer; border: none; border-radius: 7px;
  padding: 4px 13px; background: transparent; color: {muted}; font-weight: 600;
  font-size: 12.5px; transition: all .12s; }}
#{wid} .fp-levels button:hover {{ color: {text}; }}
#{wid} .fp-levels button.active {{ background: {chip_active}; color: {accent};
  box-shadow: 0 1px 3px {shadow}; }}
#{wid} .fp-spacer {{ flex: 1 1 auto; }}
#{wid} .fp-ctl {{ display: flex; align-items: center; gap: 7px; font-size: 12px;
  color: {muted}; white-space: nowrap; }}
#{wid} .fp-ctl select {{ border: 1px solid {border2}; border-radius: 8px;
  padding: 5px 8px; background: {input_bg}; cursor: pointer; font-size: 12.5px;
  color: {text}; }}
#{wid} .fp-ctl select:hover {{ border-color: {accent_border}; }}
#{wid} .fp-switch {{ display: inline-flex; align-items: center; gap: 6px;
  cursor: pointer; user-select: none; font-size: 12px; color: {muted}; }}
#{wid} .fp-zoom {{ display: flex; gap: 2px; background: {chip_bg};
  border: 1px solid {border2}; border-radius: 9px; padding: 3px; }}
#{wid} .fp-zoom button {{ cursor: pointer; border: none; border-radius: 7px;
  padding: 3px 10px; background: transparent; color: {muted}; font-weight: 600; }}
#{wid} .fp-zoom button:hover {{ background: {chip_active}; color: {accent};
  box-shadow: 0 1px 3px {shadow}; }}

/* ---- body: list | stage | properties ---- */
#{wid} .fp-body {{ display: flex; gap: 0; height: 580px; }}

/* ---- left sidebar ---- */
#{wid} .fp-side {{ width: 248px; flex: none; display: flex; flex-direction: column;
  background: {panel}; border-right: 1px solid {border}; }}
#{wid} .fp-search-wrap {{ padding: 10px 12px 8px; }}
#{wid} .fp-search {{ width: 100%; border: 1px solid {border2}; border-radius: 9px;
  padding: 7px 11px 7px 30px; background: {input_bg}
    url('data:image/svg+xml;utf8,<svg xmlns="http://www.w3.org/2000/svg" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="%23{icon}" stroke-width="2.4" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><line x1="21" y1="21" x2="16.5" y2="16.5"/></svg>')
    no-repeat 10px center; font-size: 12.5px; outline: none; transition: all .12s;
  color: {text}; }}
#{wid} .fp-search::placeholder {{ color: {faint}; }}
#{wid} .fp-search:focus {{ border-color: {accent}; background-color: {panel};
  box-shadow: 0 0 0 3px {accent_soft}; }}
#{wid} .fp-list {{ flex: 1 1 auto; overflow-y: auto; padding: 0 8px 8px; }}
#{wid} .fp-lvl-head {{ position: sticky; top: 0; z-index: 2; background: {panel};
  font-size: 10.5px; font-weight: 700; letter-spacing: .08em;
  text-transform: uppercase; color: {faint}; padding: 10px 6px 4px;
  display: flex; align-items: center; gap: 6px; cursor: pointer; }}
#{wid} .fp-lvl-head:hover {{ color: {accent}; }}
#{wid} .fp-lvl-head .n {{ font-weight: 600; opacity: .6; }}
#{wid} .fp-row {{ display: flex; align-items: center; gap: 9px; padding: 6px 8px;
  border-radius: 8px; cursor: pointer; transition: background .1s; }}
#{wid} .fp-row:hover {{ background: {hover}; }}
#{wid} .fp-row.sel {{ background: {accent_soft};
  box-shadow: inset 0 0 0 1px {accent_border}; }}
#{wid} .fp-row.hide {{ display: none; }}
#{wid} .fp-row .sw {{ width: 11px; height: 11px; border-radius: 3.5px; flex: none;
  border: 1px solid {sp_stroke}; }}
#{wid} .fp-row .meta {{ min-width: 0; flex: 1 1 auto; display: flex;
  flex-direction: column; }}
#{wid} .fp-row .nm {{ display: block; font-size: 12.5px; font-weight: 600;
  color: {text2}; overflow: hidden; text-overflow: ellipsis;
  white-space: nowrap; }}
#{wid} .fp-row.sel .nm {{ color: {accent_strong}; }}
#{wid} .fp-row .sub {{ display: block; font-size: 10.5px; color: {faint};
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
#{wid} .fp-noresults {{ color: {faint}; font-size: 12px; text-align: center;
  padding: 18px 8px; display: none; }}

/* ---- stage ---- */
#{wid} .fp-stage {{ position: relative; flex: 1 1 auto; min-width: 0;
  background: {stage}; overflow: hidden; }}
#{wid} svg.fp-svg {{ display: block; width: 100%; height: 100%; cursor: grab;
  touch-action: none; }}
#{wid} svg.fp-svg.grabbing {{ cursor: grabbing; }}
#{wid} .sp {{ stroke: {sp_stroke}; stroke-width: 1.1;
  vector-effect: non-scaling-stroke; cursor: pointer; fill-opacity: .88;
  transition: fill-opacity .12s; }}
#{wid} .sp:hover {{ fill-opacity: 1; stroke: {accent}; stroke-width: 2; }}
#{wid} .sp.sel {{ stroke: {accent}; stroke-width: 2.6; fill-opacity: 1;
  filter: drop-shadow(0 0 6px {sel_glow}); }}
#{wid} .sp.dim {{ fill-opacity: .10; stroke-opacity: .25; }}
#{wid} .sp.off {{ display: none; }}
#{wid} .sp-lbl {{ fill: {lbl_fill}; pointer-events: none; text-anchor: middle;
  paint-order: stroke; stroke: {lbl_stroke}; stroke-width: 3px;
  vector-effect: non-scaling-stroke; stroke-linejoin: round; font-weight: 600; }}
#{wid} .sp-lbl.hidden {{ display: none; }}

/* ---- right panel: properties + legend ---- */
#{wid} .fp-right {{ width: 240px; flex: none; display: flex;
  flex-direction: column; background: {panel};
  border-left: 1px solid {border}; }}
#{wid} .fp-sec-head {{ flex: none; font-size: 10.5px; font-weight: 700;
  letter-spacing: .08em; text-transform: uppercase; color: {faint};
  padding: 11px 14px 6px; display: flex; align-items: center; gap: 6px; }}
#{wid} .fp-inspect {{ flex: 1 1 55%; min-height: 0; overflow-y: auto;
  padding: 0 14px 10px; }}
#{wid} .fp-inspect h4 {{ margin: 0 0 7px; font-size: 13.5px; color: {text};
  letter-spacing: -.01em; }}
#{wid} .fp-inspect .muted {{ color: {faint}; font-size: 12px; }}
#{wid} .fp-kv {{ display: flex; justify-content: space-between; gap: 10px;
  padding: 4px 0; border-bottom: 1px solid {border}; font-size: 12px; }}
#{wid} .fp-kv:last-child {{ border-bottom: none; }}
#{wid} .fp-kv .k {{ color: {muted}; flex: none; }}
#{wid} .fp-kv .v {{ font-weight: 600; color: {text2}; text-align: right;
  word-break: break-word; min-width: 0; }}
#{wid} .fp-legend-sec {{ flex: 1 1 45%; min-height: 0; display: flex;
  flex-direction: column; border-top: 1px solid {border}; }}
#{wid} .fp-legend-body {{ flex: 1 1 auto; min-height: 0; overflow-y: auto;
  padding: 0 8px 8px; }}
#{wid} .lg-item {{ display: flex; align-items: center; gap: 8px; padding: 4px 7px;
  border-radius: 6px; cursor: pointer; font-size: 12px; color: {text2}; }}
#{wid} .lg-item:hover {{ background: {hover}; }}
#{wid} .lg-item.off {{ opacity: .35; }}
#{wid} .lg-item .sw {{ width: 11px; height: 11px; border-radius: 3.5px; flex: none;
  border: 1px solid {sp_stroke}; }}
#{wid} .lg-item .nm {{ overflow: hidden; text-overflow: ellipsis;
  white-space: nowrap; }}

/* ---- empty state ---- */
#{wid} .fp-empty {{ padding: 40px; color: {muted}; text-align: center; }}
"""

_JS = r"""
(function() {{
  var root = document.getElementById("{wid}");
  if (!root) return;
  var data = JSON.parse(root.querySelector('script.fp-data').textContent);
  var meta = JSON.parse(root.querySelector('script.fp-meta').textContent);
  var stage = root.querySelector('.fp-stage');
  var svg = root.querySelector('svg.fp-svg');
  var vp = root.querySelector('.fp-vp');
  var inspect = root.querySelector('.fp-inspect');
  var legendTitle = root.querySelector('.fp-legend-title');
  var legendBody = root.querySelector('.fp-legend-body');
  var listEl = root.querySelector('.fp-list');
  var PALETTE = {palette_json};
  var NONE_COLOR = "{none_color}";
  var selCid = null;
  var colorMap = {{}};
  var cbKey = 'type', cbProp = '';
  var hiddenVals = {{}};

  function esc(s) {{ var d = document.createElement('div'); d.textContent = s; return d.innerHTML; }}

  // ---------- camera ----------
  // The viewBox is sized to the stage's pixel aspect at init, so fitting the
  // level's content leaves no letterbox dead space. Geometry stays in building
  // coords inside the vp group; the camera is the vp transform.
  var scale = 1, tx = 0, ty = 0;
  function apply() {{ vp.setAttribute('transform', 'translate(' + tx + ' ' + ty + ') scale(' + scale + ')'); }}
  function vbSize() {{
    var vb = svg.viewBox.baseVal;
    return {{ w: vb.width, h: vb.height }};
  }}
  function toSvg(evt) {{
    var p = svg.createSVGPoint(); p.x = evt.clientX; p.y = evt.clientY;
    return p.matrixTransform(svg.getScreenCTM().inverse());
  }}
  function zoomAt(factor, sx, sy) {{
    var X = (sx - tx) / scale, Y = (sy - ty) / scale;
    scale = Math.max(0.05, Math.min(500, scale * factor));
    tx = sx - scale * X; ty = sy - scale * Y; apply();
  }}
  function animateTo(s1, tx1, ty1, ms) {{
    var s0 = scale, tx0 = tx, ty0 = ty, t0 = performance.now();
    function step(t) {{
      var k = Math.min(1, (t - t0) / ms);
      var e = 1 - Math.pow(1 - k, 3);
      scale = s0 + (s1 - s0) * e; tx = tx0 + (tx1 - tx0) * e; ty = ty0 + (ty1 - ty0) * e;
      apply();
      if (k < 1) requestAnimationFrame(step);
    }}
    requestAnimationFrame(step);
  }}
  function focusBox(bx, by, bw, bh, frac, animate) {{
    var vb = vbSize();
    var s = Math.min(vb.w / Math.max(bw, 0.01), vb.h / Math.max(bh, 0.01)) * frac;
    s = Math.max(0.05, Math.min(500, s));
    var tx1 = vb.w / 2 - s * (bx + bw / 2);
    var ty1 = vb.h / 2 - s * (by + bh / 2);
    if (animate) animateTo(s, tx1, ty1, 260);
    else {{ scale = s; tx = tx1; ty = ty1; apply(); }}
  }}
  function visibleLevelGroup() {{
    var g = null;
    root.querySelectorAll('.fp-level').forEach(function(el) {{
      if (el.style.display !== 'none') g = g || el;
    }});
    return g;
  }}
  function fitContent(animate) {{
    var g = visibleLevelGroup();
    if (!g) return;
    var b;
    try {{ b = g.getBBox(); }} catch (e) {{ return; }}
    if (!b || !b.width || !b.height) return;
    focusBox(b.x, b.y, b.width, b.height, 0.92, !!animate);
  }}

  // ---------- levels ----------
  function setLevel(lv, opts) {{
    opts = opts || {{}};
    root.querySelectorAll('.fp-levels button').forEach(function(b) {{
      b.classList.toggle('active', b.getAttribute('data-lv') === lv);
    }});
    root.querySelectorAll('.fp-level').forEach(function(g) {{
      g.style.display = (g.getAttribute('data-lv') === lv) ? '' : 'none';
    }});
    if (opts.fit !== false) fitContent(true);
  }}
  function currentLevel() {{
    var b = root.querySelector('.fp-levels button.active');
    return b ? b.getAttribute('data-lv') : '';
  }}
  root.querySelectorAll('.fp-levels button').forEach(function(b) {{
    b.onclick = function() {{ setLevel(b.getAttribute('data-lv')); }};
  }});

  // ---------- inspector ----------
  function kv(k, v) {{
    return '<div class="fp-kv"><span class="k">' + esc(k)
      + '</span><span class="v">' + esc(v || '—') + '</span></div>';
  }}
  function showInspect(info) {{
    var ft2 = info.area * 10.7639;
    var h = '<h4>' + esc(info.name) + '</h4>'
      + kv('Level', info.level)
      + kv('Space Type', info.type)
      + kv('Thermal Zone', info.zone)
      + kv('Floor Area', info.area.toFixed(1) + ' m² · ' + ft2.toFixed(0) + ' ft²');
    if (info.heating_plant) h += kv('Heating Plant', info.heating_plant);
    if (info.cooling_plant) h += kv('Cooling Plant', info.cooling_plant);
    if (info.construction_set) h += kv('Construction Set', info.construction_set);
    var ap = info.additional_props || {{}};
    Object.keys(ap).sort().forEach(function(k) {{ h += kv(k, ap[k]); }});
    inspect.innerHTML = h;
  }}

  // ---------- selection (two-way) ----------
  function select(cid, opts) {{
    opts = opts || {{}};
    if (selCid) {{
      root.querySelectorAll('.sp[data-cid="' + selCid + '"]').forEach(function(el) {{ el.classList.remove('sel'); }});
      var prow = listEl.querySelector('.fp-row[data-cid="' + selCid + '"]');
      if (prow) prow.classList.remove('sel');
    }}
    selCid = cid;
    var info = data[cid];
    if (!info) return;
    if (info.level !== currentLevel()) setLevel(info.level, {{ fit: false }});
    var polys = root.querySelectorAll('.sp[data-cid="' + cid + '"]');
    polys.forEach(function(el) {{ el.classList.add('sel'); }});
    var row = listEl.querySelector('.fp-row[data-cid="' + cid + '"]');
    if (row) {{
      row.classList.add('sel');
      if (opts.scrollList) row.scrollIntoView({{ block: 'nearest' }});
    }}
    showInspect(info);
    if (opts.focus && polys.length) {{
      var bx = Infinity, by = Infinity, bX = -Infinity, bY = -Infinity;
      polys.forEach(function(el) {{
        var b = el.getBBox();
        bx = Math.min(bx, b.x); by = Math.min(by, b.y);
        bX = Math.max(bX, b.x + b.width); bY = Math.max(bY, b.y + b.height);
      }});
      focusBox(bx, by, bX - bx, bY - by, 0.30, true);
    }}
  }}

  root.querySelectorAll('.sp').forEach(function(el) {{
    var cid = el.getAttribute('data-cid');
    el.addEventListener('click', function(e) {{
      e.stopPropagation();
      select(cid, {{ scrollList: true }});
    }});
    var info = data[cid];
    var t = document.createElementNS('http://www.w3.org/2000/svg', 'title');
    t.textContent = info.name + '  ·  ' + info.area.toFixed(1) + ' m²';
    el.appendChild(t);
  }});

  listEl.querySelectorAll('.fp-row').forEach(function(row) {{
    row.addEventListener('click', function() {{
      select(row.getAttribute('data-cid'), {{ focus: true }});
    }});
  }});
  listEl.querySelectorAll('.fp-lvl-head').forEach(function(h) {{
    h.addEventListener('click', function() {{ setLevel(h.getAttribute('data-lv')); }});
  }});

  // ---------- color by ----------
  function getVal(info, key, prop) {{
    if (key === 'type') return info.type || '(None)';
    if (key === 'zone') return info.zone || '(None)';
    if (key === 'heating_plant') return info.heating_plant || '(None)';
    if (key === 'cooling_plant') return info.cooling_plant || '(None)';
    if (key === 'construction_set') return info.construction_set || '(None)';
    if (key === 'additional_props') {{
      var ap = info.additional_props || {{}};
      return ap[prop] || '(None)';
    }}
    return '(None)';
  }}
  function buildColorMap(key, prop) {{
    var vals = [];
    Object.keys(data).forEach(function(cid) {{
      var v = getVal(data[cid], key, prop);
      if (vals.indexOf(v) < 0) vals.push(v);
    }});
    vals.sort(function(a, b) {{
      if (a === '(None)') return 1;
      if (b === '(None)') return -1;
      return a.localeCompare(b, undefined, {{ numeric: true }});
    }});
    var cm = {{}}; var pi = 0;
    vals.forEach(function(v) {{
      cm[v] = (v === '(None)') ? NONE_COLOR : PALETTE[pi++ % PALETTE.length];
    }});
    return cm;
  }}
  function applyColors() {{
    root.querySelectorAll('.sp').forEach(function(el) {{
      var v = getVal(data[el.getAttribute('data-cid')], cbKey, cbProp);
      el.style.fill = colorMap[v] || NONE_COLOR;
      el.classList.toggle('off', !!hiddenVals[v]);
    }});
    listEl.querySelectorAll('.fp-row').forEach(function(row) {{
      var v = getVal(data[row.getAttribute('data-cid')], cbKey, cbProp);
      row.querySelector('.sw').style.background = colorMap[v] || NONE_COLOR;
    }});
  }}
  function legendLabel(key, prop) {{
    if (key === 'type') return 'Space Types';
    if (key === 'zone') return 'Thermal Zones';
    if (key === 'heating_plant') return 'Heating Plants';
    if (key === 'cooling_plant') return 'Cooling Plants';
    if (key === 'construction_set') return 'Construction Sets';
    if (key === 'additional_props') return prop || 'Property';
    return 'Legend';
  }}
  function buildLegend() {{
    hiddenVals = {{}};
    legendTitle.textContent = legendLabel(cbKey, cbProp);
    var body = '';
    Object.keys(colorMap).forEach(function(v) {{
      body += '<div class="lg-item" data-val="' + esc(v) + '">'
        + '<span class="sw" style="background:' + colorMap[v] + '"></span>'
        + '<span class="nm" title="' + esc(v) + '">' + esc(v) + '</span></div>';
    }});
    legendBody.innerHTML = body;
    legendBody.querySelectorAll('.lg-item').forEach(function(item) {{
      item.onclick = function() {{
        var v = item.getAttribute('data-val');
        hiddenVals[v] = item.classList.toggle('off');
        applyColors();
      }};
    }});
  }}
  function recolor(key, prop) {{
    cbKey = key; cbProp = prop || '';
    colorMap = buildColorMap(cbKey, cbProp);
    buildLegend();
    applyColors();
  }}

  var cbSelect = root.querySelector('.fp-cb-select');
  var propSelect = root.querySelector('.fp-prop-select');
  (meta.additional_prop_names || []).forEach(function(p) {{
    var opt = document.createElement('option');
    opt.value = p; opt.textContent = p;
    propSelect.appendChild(opt);
  }});
  cbSelect.addEventListener('change', function() {{
    var key = cbSelect.value;
    var isProp = key === 'additional_props';
    propSelect.style.display = isProp ? '' : 'none';
    recolor(key, isProp ? propSelect.value : '');
  }});
  propSelect.addEventListener('change', function() {{
    recolor('additional_props', propSelect.value);
  }});

  // ---------- search ----------
  var search = root.querySelector('.fp-search');
  var noRes = root.querySelector('.fp-noresults');
  search.addEventListener('input', function() {{
    var q = search.value.trim().toLowerCase();
    var hits = 0;
    listEl.querySelectorAll('.fp-row').forEach(function(row) {{
      var info = data[row.getAttribute('data-cid')];
      var hay = (info.name + ' ' + (info.type || '') + ' ' + (info.zone || '')).toLowerCase();
      var hit = !q || hay.indexOf(q) >= 0;
      row.classList.toggle('hide', !hit);
      if (hit) hits++;
    }});
    // Hide level headers whose rows are all filtered out.
    listEl.querySelectorAll('.fp-lvl-head').forEach(function(h) {{
      var lv = h.getAttribute('data-lv');
      var any = listEl.querySelector('.fp-row[data-lv="' + (window.CSS && CSS.escape ? CSS.escape(lv) : lv) + '"]:not(.hide)');
      h.style.display = any ? '' : 'none';
    }});
    if (noRes) noRes.style.display = (q && !hits) ? 'block' : 'none';
    root.querySelectorAll('.sp').forEach(function(el) {{
      var info = data[el.getAttribute('data-cid')];
      var hay = (info.name + ' ' + (info.type || '') + ' ' + (info.zone || '')).toLowerCase();
      el.classList.toggle('dim', !!q && hay.indexOf(q) < 0);
    }});
  }});

  // ---------- labels ----------
  var lblChk = root.querySelector('.fp-labels');
  lblChk.addEventListener('change', function() {{
    root.querySelectorAll('.sp-lbl').forEach(function(t) {{
      t.classList.toggle('hidden', !lblChk.checked);
    }});
  }});

  // ---------- pan / zoom ----------
  svg.addEventListener('wheel', function(e) {{
    e.preventDefault();
    var p = toSvg(e);
    zoomAt(e.deltaY < 0 ? 1.15 : 1 / 1.15, p.x, p.y);
  }}, {{ passive: false }});
  var drag = null;
  svg.addEventListener('mousedown', function(e) {{
    drag = {{ x: e.clientX, y: e.clientY, tx: tx, ty: ty }};
    svg.classList.add('grabbing');
  }});
  window.addEventListener('mousemove', function(e) {{
    if (!drag) return;
    var m = svg.getScreenCTM();
    tx = drag.tx + (e.clientX - drag.x) / m.a;
    ty = drag.ty + (e.clientY - drag.y) / m.d;
    apply();
  }});
  window.addEventListener('mouseup', function() {{ drag = null; svg.classList.remove('grabbing'); }});
  root.querySelector('[data-z="in"]').onclick = function() {{ var v = vbSize(); zoomAt(1.25, v.w / 2, v.h / 2); }};
  root.querySelector('[data-z="out"]').onclick = function() {{ var v = vbSize(); zoomAt(1 / 1.25, v.w / 2, v.h / 2); }};
  root.querySelector('[data-z="fit"]').onclick = function() {{ fitContent(true); }};

  // ---------- init ----------
  // Match the viewBox to the stage's real pixel aspect, then fit the first
  // level. requestAnimationFrame so the layout has settled and clientWidth is
  // accurate inside notebook output cells.
  function init() {{
    var w = stage.clientWidth || 900, h = stage.clientHeight || 580;
    svg.setAttribute('viewBox', '0 0 ' + w + ' ' + h);
    var first = root.querySelector('.fp-levels button');
    setLevel(first ? first.getAttribute('data-lv') : '', {{ fit: false }});
    recolor('type', '');
    fitContent(false);
  }}
  if (stage.clientWidth) init();
  else requestAnimationFrame(init);
}})();
"""


class FloorPlan2D:
    """IPython-displayable interactive 2D floor plan."""

    def __init__(
        self,
        model: FloorPlanModel,
        title: str = "Floor Plan",
        theme: str = "dark",
    ):
        self.model = model
        self.title = title
        self.theme = theme if theme in THEMES else "dark"

    def _repr_mimebundle_(self, include=None, exclude=None):
        return {"text/html": self._repr_html_()}

    def _svg(self) -> tuple[str, dict]:
        m = self.model
        minx, miny, maxx, maxy = _bounds(m.spaces)
        w = maxx - minx or 1.0
        h = maxy - miny or 1.0
        font = max(w, h) * 0.016

        # Building Y points up; SVG y points down. Flip about maxy. The camera
        # (JS vp transform) handles all fitting, so no padding is baked in.
        def tx(x: float) -> float:
            return x - minx

        def ty(y: float) -> float:
            return maxy - y

        info: dict[str, dict] = {}
        groups: dict[str, list[str]] = {lv: [] for lv in m.levels}
        for sp in m.spaces:
            info[sp.cid] = {
                "name": sp.name,
                "type": sp.space_type,
                "zone": sp.zone,
                "level": sp.level,
                "area": round(sp.area_m2, 4),
                "heating_plant": sp.heating_plant,
                "cooling_plant": sp.cooling_plant,
                "construction_set": sp.construction_set,
                "additional_props": sp.additional_props,
            }
            parts: list[str] = []
            for ring in sp.polygons:
                pts = " ".join(f"{tx(x):.3f},{ty(y):.3f}" for x, y in ring)
                parts.append(
                    f'<polygon class="sp" data-cid="{sp.cid}" points="{pts}" '
                    f'fill="#94a3b8"/>'
                )
            # Label at the largest ring's centroid.
            big = max(sp.polygons, key=lambda r: len(r))
            cx, cy = _centroid(big)
            label = sp.name if len(sp.name) <= 22 else sp.name[:21] + "…"
            parts.append(
                f'<text class="sp-lbl hidden" x="{tx(cx):.2f}" y="{ty(cy):.2f}" '
                f'font-size="{font:.3f}" dy="{font * 0.35:.3f}">{_esc(label)}</text>'
            )
            groups.setdefault(sp.level, []).append("".join(parts))

        level_gs = "".join(
            f'<g class="fp-level" data-lv="{_esc(lv)}">{"".join(groups.get(lv, []))}</g>'
            for lv in m.levels
        )
        svg = (
            f'<svg class="fp-svg" viewBox="0 0 {w:.3f} {h:.3f}" '
            f'preserveAspectRatio="xMidYMid meet" '
            f'xmlns="http://www.w3.org/2000/svg">'
            f'<g class="fp-vp">{level_gs}</g></svg>'
        )
        return svg, info

    def _space_list(self) -> str:
        """The left sidebar's space rows, grouped by level."""
        m = self.model
        by_level: dict[str, list[SpaceShape]] = {lv: [] for lv in m.levels}
        for sp in m.spaces:
            by_level.setdefault(sp.level, []).append(sp)

        parts: list[str] = []
        for lv in m.levels:
            rows = sorted(by_level.get(lv, []), key=lambda s: s.name.lower())
            if not rows:
                continue
            parts.append(
                f'<div class="fp-lvl-head" data-lv="{_esc(lv)}">{_esc(lv)} '
                f'<span class="n">· {len(rows)}</span></div>'
            )
            for sp in rows:
                sub = f"{sp.area_m2:.0f} m²"
                if sp.zone:
                    sub += f" · {sp.zone}"
                parts.append(
                    f'<div class="fp-row" data-cid="{sp.cid}" data-lv="{_esc(lv)}">'
                    f'<span class="sw"></span>'
                    f'<span class="meta"><span class="nm" title="{_esc(sp.name)}">'
                    f'{_esc(sp.name)}</span>'
                    f'<span class="sub">{_esc(sub)}</span></span></div>'
                )
        parts.append('<div class="fp-noresults">No spaces match.</div>')
        return "".join(parts)

    def _repr_html_(self) -> str:
        m = self.model
        wid = "osm-fp-" + uuid.uuid4().hex
        tokens = THEMES[self.theme]
        css = _CSS.format(wid=wid, **tokens)
        js = _JS.format(
            wid=wid,
            palette_json=json.dumps(_PALETTE),
            none_color=tokens["none_color"],
        )

        if not m.spaces:
            return (
                f'<div id="{wid}"><style>{css}</style>'
                f'<div class="fp-empty">No spaces with floor geometry were '
                f'found in this model.</div></div>'
            )

        svg, info = self._svg()
        payload = json.dumps(info, ensure_ascii=False).replace("</", "<\\/")
        meta_payload = json.dumps(
            {"additional_prop_names": m.additional_prop_names},
            ensure_ascii=False,
        ).replace("</", "<\\/")

        level_btns = "".join(
            f'<button data-lv="{_esc(lv)}">{_esc(lv)}</button>' for lv in m.levels
        )
        prop_select_style = "" if m.additional_prop_names else ' style="display:none"'
        n = len(m.spaces)

        return f"""
<div id="{wid}">
  <style>{css}</style>
  <div class="fp-top">
    <span class="fp-title">{_esc(self.title)}<span class="fp-count">{n} space{'s' if n != 1 else ''}</span></span>
    <div class="fp-levels">{level_btns}</div>
    <span class="fp-spacer"></span>
    <span class="fp-ctl">Color by
      <select class="fp-cb-select">
        <option value="type">Space Type</option>
        <option value="heating_plant">Heating Plant</option>
        <option value="cooling_plant">Cooling Plant</option>
        <option value="construction_set">Construction Set</option>
        <option value="additional_props">Additional Property</option>
        <option value="zone">Thermal Zone</option>
      </select>
      <select class="fp-prop-select"{prop_select_style}></select>
    </span>
    <label class="fp-switch"><input type="checkbox" class="fp-labels"> Labels</label>
    <span class="fp-zoom">
      <button data-z="out" title="Zoom out">−</button><button data-z="fit" title="Fit view">Fit</button><button data-z="in" title="Zoom in">+</button>
    </span>
  </div>
  <div class="fp-body">
    <div class="fp-side">
      <div class="fp-search-wrap">
        <input class="fp-search" type="search" placeholder="Search spaces…">
      </div>
      <div class="fp-list fp-scroll">{self._space_list()}</div>
    </div>
    <div class="fp-stage">{svg}</div>
    <div class="fp-right">
      <div class="fp-sec-head">Properties</div>
      <div class="fp-inspect fp-scroll">
        <span class="muted">Select a space in the list or plan to inspect it.</span>
      </div>
      <div class="fp-legend-sec">
        <div class="fp-sec-head"><span class="fp-legend-title">Space Types</span></div>
        <div class="fp-legend-body fp-scroll"></div>
      </div>
    </div>
  </div>
  <script class="fp-data" type="application/json">{payload}</script>
  <script class="fp-meta" type="application/json">{meta_payload}</script>
  <script>{js}</script>
</div>
"""


def render_floor_plan(
    model, title: str = "Floor Plan", theme: str = "dark",
) -> FloorPlan2D:
    return FloorPlan2D(extract_floor_plan(model), title=title, theme=theme)
