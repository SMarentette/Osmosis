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

import builtins
import html
import json
import uuid
from dataclasses import dataclass, field


# --------------------------------------------------------------------------- #
# Live assignment bridge
# --------------------------------------------------------------------------- #
# Each rendered viewer registers its model + a {cid: raw Space} map here, keyed
# by the viewer's element id, so edits coming back from the JS panel can be
# resolved to live SDK objects. (Mirrors loop_diagram's _EDIT_STORE.)
_FP_STORE: dict[str, dict] = {}


def _osmosis_fp_apply(msg: dict) -> int:
    """Apply staged Space assignments from the floor-plan panel to the model.

    ``msg`` carries ``viewer_id`` and a ``changes`` list of per-space dicts with
    any of ``space_type``, ``construction_set``, ``props``. When ``save`` is set
    and the model's source path is known, the model is also written back to disk.
    Returns the number of assignments applied. Routed here by ``_bridge``.
    """
    import openstudio

    store = _FP_STORE.get(msg.get("viewer_id", ""))
    if store is None:
        return 0
    os_model = store["model"]
    spaces = store["spaces"]
    path = store.get("path")

    applied = 0
    for ch in msg.get("changes", []) or []:
        sp = spaces.get(ch.get("cid"))
        if sp is None:
            continue
        st_name = ch.get("space_type")
        if st_name:
            opt = _safe(lambda: os_model.getSpaceTypeByName(st_name))
            if opt is not None and opt.is_initialized():
                if _safe(lambda: sp.setSpaceType(opt.get()), False):
                    applied += 1
        cs_name = ch.get("construction_set")
        if cs_name:
            opt = _safe(lambda: os_model.getDefaultConstructionSetByName(cs_name))
            if opt is not None and opt.is_initialized():
                if _safe(lambda: sp.setDefaultConstructionSet(opt.get()), False):
                    applied += 1
        oa_name = ch.get("outdoor_air")
        if oa_name:
            opt = _safe(lambda: os_model.getDesignSpecificationOutdoorAirByName(oa_name))
            if opt is not None and opt.is_initialized():
                if _safe(lambda: sp.setDesignSpecificationOutdoorAir(opt.get()), False):
                    applied += 1
        for key, val in (ch.get("props") or {}).items():
            ap = _safe(lambda: sp.additionalProperties())
            if ap is not None and _safe(lambda: ap.setFeature(key, str(val)), False):
                applied += 1

    if msg.get("save") and path:
        try:
            os_model.save(openstudio.toPath(str(path)), True)
            print(f"osmosis: applied {applied} assignment(s) and saved to {path}")
        except Exception as exc:  # noqa: BLE001
            print(f"osmosis: applied {applied} assignment(s) in memory; "
                  f"save to {path} failed: {exc}")
    else:
        tail = "" if path else " (no source path; call model.save(...) to write a file)"
        print(f"osmosis: applied {applied} assignment(s) to the in-memory model{tail}")
    return applied


# Register globally so the bridge's kernel-side call needs no import.
builtins._osmosis_fp_apply = _osmosis_fp_apply  # type: ignore[attr-defined]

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
    outdoor_air: str = ""
    additional_props: dict = field(default_factory=dict)
    surfaces_3d: list = field(default_factory=list)
    # Each entry: {"t": surface_type_str, "v": [[x,y,z],...], "s": [{"t": ss_type, "v": [[x,y,z],...]}]}
    raw: object = None                    # the SDK Space, for live assignment


@dataclass
class FloorPlanModel:
    levels: list[str]                     # ordered bottom -> top
    spaces: list[SpaceShape]
    space_types: list[str]                # distinct, for the legend/colors
    additional_prop_names: list[str] = field(default_factory=list)
    # Every assignable target in the model (not just those currently used),
    # for the Properties-panel assign dropdowns.
    all_space_types: list[str] = field(default_factory=list)
    all_construction_sets: list[str] = field(default_factory=list)
    all_outdoor_air: list[str] = field(default_factory=list)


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


def _space_outdoor_air_name(space) -> str:
    oa = _opt(_safe(lambda: space.designSpecificationOutdoorAir()))
    return (oa.nameString().strip() if oa is not None else "") or ""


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


def _space_surfaces_3d(space) -> list[dict]:
    """Return all surfaces with 3D world-space vertices and their sub-surfaces."""
    transform = _safe(lambda: space.transformation())
    result = []
    for surface in _safe(lambda: list(space.surfaces()), []) or []:
        stype = (_safe(lambda: surface.surfaceType(), "") or "").strip().lower()
        bc = (_safe(lambda: surface.outsideBoundaryCondition(), "") or "").strip().lower()
        verts = _safe(lambda: surface.vertices(), []) or []
        if transform is not None:
            verts = _safe(lambda: transform * verts, verts) or verts
        pts = [
            [round(float(v.x()), 3), round(float(v.y()), 3), round(float(v.z()), 3)]
            for v in verts
        ]
        if len(pts) < 3:
            continue
        subs = []
        for ss in _safe(lambda: list(surface.subSurfaces()), []) or []:
            sv = _safe(lambda: ss.vertices(), []) or []
            if transform is not None:
                sv = _safe(lambda: transform * sv, sv) or sv
            ss_pts = [
                [round(float(v.x()), 3), round(float(v.y()), 3), round(float(v.z()), 3)]
                for v in sv
            ]
            ss_type = (_safe(lambda: ss.subSurfaceType(), "") or "").strip().lower()
            if len(ss_pts) >= 3:
                subs.append({"t": ss_type, "v": ss_pts})
        result.append({"t": stype, "bc": bc, "v": pts, "s": subs})
    return result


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
        oa_name = _space_outdoor_air_name(space)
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
            outdoor_air=oa_name,
            additional_props=add_props,
            surfaces_3d=_space_surfaces_3d(space),
            raw=space,
        ))

    # Every SpaceType / DefaultConstructionSet in the model — assignment targets.
    all_space_types = sorted(
        (st.nameString().strip() for st in _safe(lambda: list(model.getSpaceTypes()), []) or []
         if st.nameString().strip()),
        key=str.lower,
    )
    all_construction_sets = sorted(
        (cs.nameString().strip()
         for cs in _safe(lambda: list(model.getDefaultConstructionSets()), []) or []
         if cs.nameString().strip()),
        key=str.lower,
    )
    all_outdoor_air = sorted(
        (oa.nameString().strip()
         for oa in _safe(lambda: list(model.getDesignSpecificationOutdoorAirs()), []) or []
         if oa.nameString().strip()),
        key=str.lower,
    )

    levels = sorted(level_z, key=lambda name: (level_z[name], name))
    return FloorPlanModel(
        levels=levels,
        spaces=spaces,
        space_types=sorted(type_order),
        additional_prop_names=sorted(all_prop_names),
        all_space_types=all_space_types,
        all_construction_sets=all_construction_sets,
        all_outdoor_air=all_outdoor_air,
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

/* ---- list-mode toggle (Spaces | Space Types) ---- */
#{wid} .fp-listmode {{ display: flex; gap: 2px; margin: 10px 12px 0;
  background: {chip_bg}; border: 1px solid {border2}; border-radius: 9px;
  padding: 3px; }}
#{wid} .fp-lm-btn {{ flex: 1 1 auto; cursor: pointer; border: none;
  border-radius: 7px; padding: 5px 8px; background: transparent; color: {muted};
  font-weight: 600; font-size: 12px; transition: all .12s; }}
#{wid} .fp-lm-btn:hover {{ color: {text}; }}
#{wid} .fp-lm-btn.active {{ background: {chip_active}; color: {accent};
  box-shadow: 0 1px 3px {shadow}; }}
#{wid} .fp-typelist {{ flex: 1 1 auto; overflow-y: auto; padding: 0 8px 8px; }}
#{wid} .fp-trow.active {{ background: {accent_soft};
  box-shadow: inset 0 0 0 1px {accent_border}; }}
#{wid} .fp-trow.active .nm {{ color: {accent_strong}; }}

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
#{wid} .sp.sel {{ stroke: {accent_strong}; stroke-width: 3.4; fill-opacity: 1;
  filter: drop-shadow(0 0 10px {sel_glow}) drop-shadow(0 0 3px {sel_glow}); }}
/* When anything is selected, fade the rest so the selection pops. */
#{wid}.fp-has-sel .sp:not(.sel) {{ fill-opacity: .20; stroke-opacity: .35; }}
#{wid}.fp-has-sel .sp:not(.sel):hover {{ fill-opacity: 1; stroke-opacity: 1; }}
#{wid} .sp.dim {{ fill-opacity: .10; stroke-opacity: .25; }}
#{wid} .sp.sel.dim {{ fill-opacity: 1; stroke-opacity: 1; }}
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

/* ---- save bar (shown only when assignments are pending) ---- */
#{wid} .fp-savebar {{ display: none; align-items: center; gap: 8px; }}
#{wid} .fp-savebar.show {{ display: inline-flex; }}
#{wid} .fp-pending {{ font-size: 11.5px; font-weight: 600; color: {accent};
  background: {accent_soft}; border: 1px solid {accent_border};
  border-radius: 999px; padding: 1px 9px; }}
#{wid} .fp-save-btn {{ cursor: pointer; border: 1px solid {accent};
  border-radius: 8px; padding: 5px 12px; background: {accent};
  color: #ffffff; font-weight: 700; font-size: 12.5px; transition: all .12s; }}
#{wid} .fp-save-btn:hover {{ background: {accent_strong}; border-color: {accent_strong}; }}
#{wid} .fp-revert-btn {{ cursor: pointer; border: 1px solid {border2};
  border-radius: 8px; padding: 5px 11px; background: {chip_bg}; color: {muted};
  font-weight: 600; font-size: 12.5px; transition: all .12s; }}
#{wid} .fp-revert-btn:hover {{ color: {text}; border-color: {accent_border}; }}

/* ---- assign panel ---- */
#{wid} .fp-assign-sec {{ flex: none; border-top: 1px solid {border};
  background: {panel2}; }}
#{wid} .fp-assign-body {{ display: flex; flex-direction: column; gap: 7px;
  padding: 2px 14px 12px; }}
#{wid} .fp-assign-select, #{wid} .fp-assign-input {{ width: 100%;
  border: 1px solid {border2}; border-radius: 8px; padding: 6px 9px;
  background: {input_bg}; color: {text}; font-size: 12.5px; outline: none; }}
#{wid} .fp-assign-select:hover, #{wid} .fp-assign-input:focus {{
  border-color: {accent_border}; }}
#{wid} .fp-assign-btn {{ cursor: pointer; border: 1px solid {accent_border};
  border-radius: 8px; padding: 7px 10px; background: {accent_soft};
  color: {accent_strong}; font-weight: 650; font-size: 12.5px; transition: all .12s; }}
#{wid} .fp-assign-btn:not(:disabled):hover {{ background: {accent};
  border-color: {accent}; color: #ffffff; }}
#{wid} .fp-assign-btn:disabled {{ opacity: .45; cursor: default; }}

/* ---- view tab (2D / 3D) ---- */
#{wid} .fp-view-tabs {{ display: flex; gap: 2px; background: {chip_bg};
  border: 1px solid {border2}; border-radius: 9px; padding: 3px; }}
#{wid} .fp-view-tab {{ cursor: pointer; border: none; border-radius: 7px;
  padding: 4px 14px; background: transparent; color: {muted}; font-weight: 700;
  font-size: 12.5px; letter-spacing: .01em; transition: all .12s; }}
#{wid} .fp-view-tab:hover {{ color: {text}; }}
#{wid} .fp-view-tab.active {{ background: {chip_active}; color: {accent};
  box-shadow: 0 1px 3px {shadow}; }}

/* ---- pane toggle ---- */
#{wid} .fp-2d-pane, #{wid} .fp-3d-pane {{ position: absolute; inset: 0; overflow: hidden; }}

/* ---- 3D canvas ---- */
#{wid} svg.fp-3d-svg {{ display: block; width: 100%; height: 100%;
  cursor: grab; touch-action: none; }}
#{wid} svg.fp-3d-svg.drag3 {{ cursor: grabbing; }}
#{wid} .fp-3d-overlay {{ position: absolute; bottom: 10px; right: 10px;
  display: flex; flex-direction: column; align-items: flex-end; gap: 6px;
  pointer-events: none; }}
#{wid} .fp-3d-overlay > * {{ pointer-events: auto; }}
#{wid} .fp-3d-views {{ display: inline-flex; background: {chip_bg};
  border: 1px solid {border2}; border-radius: 8px; padding: 2px; gap: 2px; }}
#{wid} .fp-3d-views button {{ cursor: pointer; border: none; border-radius: 6px;
  padding: 4px 11px; background: transparent; font: inherit; font-size: 12px;
  font-weight: 600; color: {muted}; transition: all .12s; }}
#{wid} .fp-3d-views button:hover {{ color: {text}; }}
#{wid} .fp-3d-views button.active {{ background: {chip_active}; color: {accent};
  box-shadow: 0 1px 2px {shadow}; }}
#{wid} .fp-3d-hint {{ position: absolute; bottom: 10px; left: 50%;
  transform: translateX(-50%); font-size: 11px; color: {muted};
  pointer-events: none; white-space: nowrap; opacity: 0.55; }}

/* ---- copy-code button ---- */
#{wid} .fp-copy-btn {{ cursor: pointer; border: 1px solid {border2};
  border-radius: 8px; padding: 4px 10px; background: {chip_bg};
  color: {muted}; font: 600 12px/1 "Segoe UI", Arial, monospace;
  transition: all .12s; white-space: nowrap; }}
#{wid} .fp-copy-btn:not(:disabled):hover {{ border-color: {accent_border};
  color: {accent}; background: {accent_soft}; }}
#{wid} .fp-copy-btn:disabled {{ opacity: .35; cursor: default; }}
#{wid} .fp-selectall-btn {{ cursor: pointer; border: 1px solid {border2};
  border-radius: 8px; padding: 4px 11px; background: {chip_bg}; color: {muted};
  font: 600 12px/1 "Segoe UI", Arial, sans-serif; white-space: nowrap;
  transition: all .12s; }}
#{wid} .fp-selectall-btn:hover {{ border-color: {accent_border};
  color: {accent}; background: {accent_soft}; }}
#{wid} .fp-sel-badge {{ font-size: 11.5px; color: {accent}; font-weight: 600;
  background: {accent_soft}; border: 1px solid {accent_border};
  border-radius: 999px; padding: 1px 8px; white-space: nowrap;
  display: none; }}
#{wid} .fp-sel-badge.show {{ display: inline; }}

/* ---- copied toast ---- */
#{wid} .fp-toast {{ position: absolute; bottom: 12px; left: 50%;
  transform: translateX(-50%) translateY(8px); background: {panel};
  border: 1px solid {accent_border}; border-radius: 8px; padding: 5px 14px;
  font-size: 12px; color: {accent}; font-weight: 600; pointer-events: none;
  opacity: 0; transition: opacity .18s, transform .18s; white-space: nowrap;
  box-shadow: 0 4px 16px {shadow}; }}
#{wid} .fp-toast.show {{ opacity: 1; transform: translateX(-50%) translateY(0); }}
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
  var selSet = new Set(), lastCid = null, update3d;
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
    if (info.outdoor_air) h += kv('Outdoor Air', info.outdoor_air);
    var ap = info.additional_props || {{}};
    Object.keys(ap).sort().forEach(function(k) {{ h += kv(k, ap[k]); }});
    inspect.innerHTML = h;
  }}

  // ---------- selection (two-way, multi-select) ----------
  function toggleSelect(cid, opts) {{
    opts = opts || {{}};
    var info = data[cid];
    if (!info) return;
    if (selSet.has(cid)) {{
      // deselect
      selSet.delete(cid);
      root.querySelectorAll('.sp[data-cid="' + cid + '"]').forEach(function(el) {{ el.classList.remove('sel'); }});
      var prow = listEl.querySelector('.fp-row[data-cid="' + cid + '"]');
      if (prow) prow.classList.remove('sel');
      var arr = Array.from(selSet);
      lastCid = arr.length ? arr[arr.length - 1] : null;
    }} else {{
      // add to selection
      selSet.add(cid);
      lastCid = cid;
      if (info.level !== currentLevel()) setLevel(info.level, {{ fit: false }});
      var polys = root.querySelectorAll('.sp[data-cid="' + cid + '"]');
      polys.forEach(function(el) {{ el.classList.add('sel'); }});
      var row = listEl.querySelector('.fp-row[data-cid="' + cid + '"]');
      if (row) {{
        row.classList.add('sel');
        if (opts.scrollList) row.scrollIntoView({{ block: 'nearest' }});
      }}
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
    if (lastCid) showInspect(data[lastCid]);
    else inspect.innerHTML = '<span class="muted">Select a space in the list or plan to inspect it.</span>';
    updateSelCount();
    if (update3d) update3d();
  }}

  function updateSelCount() {{
    var n = selSet.size;
    root.classList.toggle('fp-has-sel', n > 0);
    var badge = root.querySelector('.fp-sel-badge');
    if (badge) {{ badge.textContent = n + ' selected'; badge.classList.toggle('show', n > 0); }}
    var cb = root.querySelector('.fp-copy-btn');
    if (cb) {{
      cb.disabled = n === 0;
      cb.title = n === 0 ? 'Select spaces to copy code' : 'Copy Python code for ' + n + ' space' + (n === 1 ? '' : 's');
    }}
    if (typeof updateAssignBtn === 'function') updateAssignBtn();
    if (typeof updateTypeRowStates === 'function') updateTypeRowStates();
  }}

  function clearSelection() {{
    if (!selSet.size) return;
    root.querySelectorAll('.sp.sel').forEach(function(el) {{ el.classList.remove('sel'); }});
    listEl.querySelectorAll('.fp-row.sel').forEach(function(el) {{ el.classList.remove('sel'); }});
    selSet.clear();
    lastCid = null;
    inspect.innerHTML = '<span class="muted">Select a space in the list or plan to inspect it.</span>';
    updateSelCount();
    if (update3d) update3d();
  }}
  // Esc clears the selection.
  document.addEventListener('keydown', function(e) {{
    if (e.key === 'Escape') clearSelection();
  }});

  // Bulk-select a list of cids without switching levels (for "Select all" and
  // "select every space of this type").
  function selectMany(cids) {{
    cids.forEach(function(cid) {{
      if (selSet.has(cid) || !data[cid]) return;
      selSet.add(cid);
      lastCid = cid;
      root.querySelectorAll('.sp[data-cid="' + cid + '"]').forEach(function(el) {{ el.classList.add('sel'); }});
      var row = listEl.querySelector('.fp-row[data-cid="' + cid + '"]');
      if (row) row.classList.add('sel');
    }});
    if (lastCid) showInspect(data[lastCid]);
    updateSelCount();
    if (update3d) update3d();
  }}
  // Every space currently shown (not hidden via the legend filters).
  function visibleCids() {{
    return Object.keys(data).filter(function(cid) {{
      return !hiddenVals[getVal(data[cid], cbKey, cbProp)];
    }});
  }}
  function selectAllVisible() {{ selectMany(visibleCids()); }}
  // All spaces sharing a value under the current "Color by" (e.g. one Space Type).
  function selectByValue(val) {{
    selectMany(Object.keys(data).filter(function(cid) {{
      return getVal(data[cid], cbKey, cbProp) === val;
    }}));
  }}

  var selectAllBtn = root.querySelector('.fp-selectall-btn');
  if (selectAllBtn) selectAllBtn.addEventListener('click', selectAllVisible);

  function deselectMany(cids) {{
    var changed = false;
    cids.forEach(function(cid) {{
      if (!selSet.has(cid)) return;
      selSet.delete(cid); changed = true;
      root.querySelectorAll('.sp[data-cid="' + cid + '"]').forEach(function(el) {{ el.classList.remove('sel'); }});
      var row = listEl.querySelector('.fp-row[data-cid="' + cid + '"]');
      if (row) row.classList.remove('sel');
    }});
    if (!changed) return;
    var arr = Array.from(selSet); lastCid = arr.length ? arr[arr.length - 1] : null;
    if (lastCid) showInspect(data[lastCid]);
    else inspect.innerHTML = '<span class="muted">Select a space in the list or plan to inspect it.</span>';
    updateSelCount();
    if (update3d) update3d();
  }}

  // ---------- space-type list ----------
  var typeListEl = root.querySelector('.fp-typelist');
  var listMode = 'spaces';
  function spacesOfType(t) {{
    return Object.keys(data).filter(function(cid) {{
      return (data[cid].type || '(Unassigned)') === t;
    }});
  }}
  // Click a type: select all its spaces, or deselect them if all already selected.
  function toggleType(t) {{
    var cids = spacesOfType(t);
    if (!cids.length) return;
    if (cids.every(function(c) {{ return selSet.has(c); }})) deselectMany(cids);
    else selectMany(cids);
  }}
  function updateTypeRowStates() {{
    if (!typeListEl) return;
    typeListEl.querySelectorAll('.fp-trow').forEach(function(row) {{
      var cids = spacesOfType(row.getAttribute('data-type'));
      var all = cids.length && cids.every(function(c) {{ return selSet.has(c); }});
      row.classList.toggle('active', !!all);
    }});
  }}
  // (Re)build the Space Types list from the current space data so it always
  // reflects the model — including space types assigned live in the panel.
  function buildTypeList() {{
    if (!typeListEl) return;
    var counts = {{}};
    Object.keys(data).forEach(function(cid) {{
      var t = data[cid].type || '(Unassigned)';
      counts[t] = (counts[t] || 0) + 1;
    }});
    var names = Object.keys(counts).sort(function(a, b) {{
      if (a === '(Unassigned)') return 1;
      if (b === '(Unassigned)') return -1;
      return a.localeCompare(b, undefined, {{ numeric: true }});
    }});
    var cm = buildColorMap('type', '');
    function attr(s) {{ return esc(s).replace(/"/g, '&quot;'); }}
    var body = names.map(function(t) {{
      var nn = counts[t];
      return '<div class="fp-row fp-trow" data-type="' + attr(t) + '">'
        + '<span class="sw" style="background:' + (cm[t] || NONE_COLOR) + '"></span>'
        + '<span class="meta"><span class="nm" title="' + attr(t) + '">' + esc(t) + '</span>'
        + '<span class="sub">' + nn + ' space' + (nn === 1 ? '' : 's') + '</span></span></div>';
    }}).join('');
    typeListEl.innerHTML = body + '<div class="fp-noresults">No space types match.</div>';
    typeListEl.querySelectorAll('.fp-trow').forEach(function(row) {{
      row.addEventListener('click', function() {{ toggleType(row.getAttribute('data-type')); }});
    }});
    updateTypeRowStates();
    runSearch();
  }}
  // Spaces | Space Types toggle.
  root.querySelectorAll('.fp-lm-btn').forEach(function(btn) {{
    btn.addEventListener('click', function() {{
      listMode = btn.getAttribute('data-listmode');
      root.querySelectorAll('.fp-lm-btn').forEach(function(b) {{ b.classList.toggle('active', b === btn); }});
      var types = listMode === 'types';
      listEl.style.display = types ? 'none' : '';
      if (typeListEl) typeListEl.style.display = types ? '' : 'none';
      var s = root.querySelector('.fp-search');
      if (s) {{ s.value = ''; s.placeholder = types ? 'Search space types…' : 'Search spaces…'; }}
      buildTypeList();
    }});
  }});

  root.querySelectorAll('.sp').forEach(function(el) {{
    var cid = el.getAttribute('data-cid');
    el.addEventListener('click', function(e) {{
      e.stopPropagation();
      toggleSelect(cid, {{ scrollList: true }});
    }});
    var info = data[cid];
    var t = document.createElementNS('http://www.w3.org/2000/svg', 'title');
    t.textContent = info.name + '  ·  ' + info.area.toFixed(1) + ' m²';
    el.appendChild(t);
  }});

  listEl.querySelectorAll('.fp-row').forEach(function(row) {{
    row.addEventListener('click', function() {{
      toggleSelect(row.getAttribute('data-cid'), {{ focus: true }});
    }});
  }});
  listEl.querySelectorAll('.fp-lvl-head').forEach(function(h) {{
    h.addEventListener('click', function() {{ setLevel(h.getAttribute('data-lv')); }});
  }});

  // ---------- toast ----------
  var toast = root.querySelector('.fp-toast');
  function flashToast(text) {{
    if (!toast) return;
    toast.textContent = text || 'Copied!';
    toast.classList.add('show');
    clearTimeout(toast._t);
    toast._t = setTimeout(function() {{ toast.classList.remove('show'); }}, 1800);
  }}

  // ---------- copy code button ----------
  var copyBtn = root.querySelector('.fp-copy-btn');
  if (copyBtn) {{
    copyBtn.addEventListener('click', function() {{
      var names = [];
      selSet.forEach(function(cid) {{ if (data[cid]) names.push(data[cid].name); }});
      names.sort();
      var code = 'model.collect_by_name(OsmObject.Space, ' + JSON.stringify(names) + ')';
      if (navigator.clipboard && navigator.clipboard.writeText) {{
        navigator.clipboard.writeText(code).then(function() {{ flashToast('Copied!'); }})
          .catch(function() {{ prompt('Copy:', code); }});
      }} else {{
        prompt('Copy:', code);
      }}
    }});
  }}

  // ---------- color by ----------
  function getVal(info, key, prop) {{
    if (key === 'type') return info.type || '(None)';
    if (key === 'zone') return info.zone || '(None)';
    if (key === 'heating_plant') return info.heating_plant || '(None)';
    if (key === 'cooling_plant') return info.cooling_plant || '(None)';
    if (key === 'construction_set') return info.construction_set || '(None)';
    if (key === 'outdoor_air') return info.outdoor_air || '(None)';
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
    if (key === 'outdoor_air') return 'Outdoor Air';
    if (key === 'additional_props') return prop || 'Property';
    return 'Legend';
  }}
  function buildLegend() {{
    hiddenVals = {{}};
    legendTitle.textContent = legendLabel(cbKey, cbProp);
    var body = '';
    Object.keys(colorMap).forEach(function(v) {{
      body += '<div class="lg-item" data-val="' + esc(v) + '" '
        + 'title="Click to show/hide · Double-click to select all">'
        + '<span class="sw" style="background:' + colorMap[v] + '"></span>'
        + '<span class="nm">' + esc(v) + '</span></div>';
    }});
    legendBody.innerHTML = body;
    legendBody.querySelectorAll('.lg-item').forEach(function(item) {{
      item.onclick = function() {{
        var v = item.getAttribute('data-val');
        hiddenVals[v] = item.classList.toggle('off');
        applyColors();
      }};
      // Double-click selects every space of this value (bulk assign workflow).
      item.ondblclick = function() {{
        selectByValue(item.getAttribute('data-val'));
      }};
    }});
  }}
  function recolor(key, prop) {{
    cbKey = key; cbProp = prop || '';
    colorMap = buildColorMap(cbKey, cbProp);
    buildLegend();
    applyColors();
    if (typeof buildTypeList === 'function') buildTypeList();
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
    refreshAssignPanel();
  }});
  propSelect.addEventListener('change', function() {{
    recolor('additional_props', propSelect.value);
    refreshAssignPanel();
  }});

  // ---------- assignment (staged; applied to model on "Update .osm") ----------
  var assignSec = root.querySelector('.fp-assign-sec');
  var assignTitle = root.querySelector('.fp-assign-title');
  var assignSelect = root.querySelector('.fp-assign-select');
  var assignInput = root.querySelector('.fp-assign-input');
  var assignDatalist = root.querySelector('.fp-assign-body datalist');
  var assignBtn = root.querySelector('.fp-assign-btn');
  var savebar = root.querySelector('.fp-savebar');
  var pendingEl = root.querySelector('.fp-pending');
  var saveBtn = root.querySelector('.fp-save-btn');
  var revertBtn = root.querySelector('.fp-revert-btn');
  var staged = {{}};   // cid -> snapshot {{type, construction_set, additional_props}}

  function assignDim() {{
    if (cbKey === 'type') return 'type';
    if (cbKey === 'construction_set') return 'construction_set';
    if (cbKey === 'outdoor_air') return 'outdoor_air';
    if (cbKey === 'additional_props') return 'additional_props';
    return null;  // zone / plants are derived, not directly assignable
  }}
  function fillSelect(list) {{
    if (!list || !list.length) {{
      assignSelect.innerHTML = '<option value="">(none in model)</option>'; return;
    }}
    assignSelect.innerHTML = list.map(function(v) {{
      return '<option value="' + esc(v) + '">' + esc(v) + '</option>';
    }}).join('');
  }}
  function refreshAssignPanel() {{
    if (!meta.assignable || !assignDim()) {{ assignSec.style.display = 'none'; return; }}
    assignSec.style.display = '';
    var dim = assignDim();
    if (dim === 'type') {{
      assignTitle.textContent = 'Assign Space Type';
      assignSelect.style.display = ''; assignInput.style.display = 'none';
      fillSelect(meta.all_space_types);
    }} else if (dim === 'construction_set') {{
      assignTitle.textContent = 'Assign Construction Set';
      assignSelect.style.display = ''; assignInput.style.display = 'none';
      fillSelect(meta.all_construction_sets);
    }} else if (dim === 'outdoor_air') {{
      assignTitle.textContent = 'Assign Outdoor Air';
      assignSelect.style.display = ''; assignInput.style.display = 'none';
      fillSelect(meta.all_outdoor_air);
    }} else {{
      assignTitle.textContent = 'Set "' + (cbProp || 'Property') + '"';
      assignSelect.style.display = 'none'; assignInput.style.display = '';
      var vals = Object.keys(colorMap).filter(function(v) {{ return v !== '(None)'; }});
      assignDatalist.innerHTML = vals.map(function(v) {{
        return '<option value="' + esc(v) + '"></option>';
      }}).join('');
    }}
    updateAssignBtn();
  }}
  function updateAssignBtn() {{
    if (!assignBtn) return;
    var n = selSet.size;
    assignBtn.disabled = n === 0 || !meta.assignable || !assignDim();
    assignBtn.textContent = n === 0 ? 'Select spaces first'
      : 'Apply to ' + n + ' space' + (n === 1 ? '' : 's');
  }}
  function stageAssign() {{
    var dim = assignDim();
    if (!dim || !selSet.size) return;
    var value = (dim === 'additional_props') ? assignInput.value : assignSelect.value;
    if (dim !== 'additional_props' && !value) return;
    selSet.forEach(function(cid) {{
      var info = data[cid];
      if (!info) return;
      if (!staged[cid]) staged[cid] = {{
        type: info.type, construction_set: info.construction_set,
        outdoor_air: info.outdoor_air,
        additional_props: Object.assign({{}}, info.additional_props || {{}})
      }};
      if (dim === 'type') info.type = value;
      else if (dim === 'construction_set') info.construction_set = value;
      else if (dim === 'outdoor_air') info.outdoor_air = value;
      else {{
        info.additional_props = info.additional_props || {{}};
        info.additional_props[cbProp] = value;
      }}
    }});
    recolor(cbKey, cbProp);
    refreshAssignPanel();
    if (lastCid) showInspect(data[lastCid]);
    updateSaveBar();
    flashToast('Staged — review & Update .osm');
  }}
  function updateSaveBar() {{
    var n = Object.keys(staged).length;
    if (savebar) savebar.classList.toggle('show', n > 0);
    if (pendingEl) pendingEl.textContent = n + ' space' + (n === 1 ? '' : 's') + ' pending';
  }}
  function buildChanges() {{
    var changes = [];
    Object.keys(staged).forEach(function(cid) {{
      var snap = staged[cid], info = data[cid];
      if (!info) return;
      var ch = {{ cid: cid }}, any = false;
      if (info.type !== snap.type) {{ ch.space_type = info.type; any = true; }}
      if (info.construction_set !== snap.construction_set) {{
        ch.construction_set = info.construction_set; any = true;
      }}
      if (info.outdoor_air !== snap.outdoor_air) {{
        ch.outdoor_air = info.outdoor_air; any = true;
      }}
      var cur = info.additional_props || {{}}, old = snap.additional_props || {{}}, props = {{}};
      Object.keys(cur).forEach(function(k) {{
        if (cur[k] !== old[k]) {{ props[k] = cur[k]; any = true; }}
      }});
      if (Object.keys(props).length) ch.props = props;
      if (any) changes.push(ch);
    }});
    return changes;
  }}
  function sendToKernel(payload) {{
    var input = document.querySelector('.osm-edit-bridge input');
    if (input) {{
      var setter = Object.getOwnPropertyDescriptor(
        window.HTMLInputElement.prototype, 'value').set;
      setter.call(input, JSON.stringify(payload));
      input.dispatchEvent(new Event('input', {{ bubbles: true }}));
      input.dispatchEvent(new Event('change', {{ bubbles: true }}));
      return true;
    }}
    return false;
  }}
  function doSave() {{
    var changes = buildChanges();
    if (!changes.length) {{ staged = {{}}; updateSaveBar(); return; }}
    var ok = sendToKernel({{
      kind: 'fp_assign', viewer_id: meta.viewer_id, changes: changes,
      save: true, nonce: Date.now() + '-' + Math.random()
    }});
    staged = {{}};               // applied state is the new baseline
    updateSaveBar();
    flashToast(ok ? 'Applied to model ✓' : 'Install ipywidgets to apply edits');
  }}
  function doRevert() {{
    Object.keys(staged).forEach(function(cid) {{
      var snap = staged[cid], info = data[cid];
      if (!info) return;
      info.type = snap.type;
      info.construction_set = snap.construction_set;
      info.outdoor_air = snap.outdoor_air;
      info.additional_props = snap.additional_props;
    }});
    staged = {{}};
    recolor(cbKey, cbProp);
    refreshAssignPanel();
    if (lastCid) showInspect(data[lastCid]);
    updateSaveBar();
    flashToast('Reverted');
  }}
  if (assignBtn) assignBtn.addEventListener('click', stageAssign);
  if (saveBtn) saveBtn.addEventListener('click', doSave);
  if (revertBtn) revertBtn.addEventListener('click', doRevert);

  // ---------- search ----------
  var search = root.querySelector('.fp-search');
  function runSearch() {{
    var q = search.value.trim().toLowerCase();

    // Space-types mode: filter the type rows by name; leave the plan as-is.
    if (listMode === 'types' && typeListEl) {{
      var th = 0;
      typeListEl.querySelectorAll('.fp-trow').forEach(function(row) {{
        var hay = (row.getAttribute('data-type') || '').toLowerCase();
        var hit = !q || hay.indexOf(q) >= 0;
        row.classList.toggle('hide', !hit);
        if (hit) th++;
      }});
      var tnr = typeListEl.querySelector('.fp-noresults');
      if (tnr) tnr.style.display = (q && !th) ? 'block' : 'none';
      return;
    }}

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
    var nr = listEl.querySelector('.fp-noresults');
    if (nr) nr.style.display = (q && !hits) ? 'block' : 'none';
    root.querySelectorAll('.sp').forEach(function(el) {{
      var info = data[el.getAttribute('data-cid')];
      var hay = (info.name + ' ' + (info.type || '') + ' ' + (info.zone || '')).toLowerCase();
      el.classList.toggle('dim', !!q && hay.indexOf(q) < 0);
    }});
  }}
  search.addEventListener('input', runSearch);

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
    refreshAssignPanel();
    updateSaveBar();
    fitContent(false);
  }}
  if (stage.clientWidth) init();
  else requestAnimationFrame(init);

  // ======== 3D VIEW ========
  var d3script = root.querySelector('script.fp-data3d');
  var data3d = null;
  try {{ if (d3script) data3d = JSON.parse(d3script.textContent); }} catch(e) {{}}
  if (data3d) {{
    var NS3 = 'http://www.w3.org/2000/svg';
    var svg3 = root.querySelector('svg.fp-3d-svg');
    var W3 = 860, H3 = 540;
    svg3.setAttribute('viewBox', '0 0 ' + W3 + ' ' + H3);

    var az3 = -1.05, el3 = 0.42, zoom3 = 1, panX3 = 0, panY3 = 0;
    var mode3 = 'wire';  // 'wire' | 'fill'
    var base3 = (Math.min(W3, H3) * 0.44) / (data3d.radius || 1);

    // Layer order: context wireframe → selected surfaces → sub-surfaces
    var gCtx3 = document.createElementNS(NS3, 'g');
    var gSel3 = document.createElementNS(NS3, 'g');
    var gSub3 = document.createElementNS(NS3, 'g');
    svg3.appendChild(gCtx3); svg3.appendChild(gSel3); svg3.appendChild(gSub3);

    // Pre-build one <line> per surface edge for the wireframe context
    var ctx3Segs = [];
    Object.keys(data3d.spaces).forEach(function(cid) {{
      (data3d.spaces[cid] || []).forEach(function(surf) {{
        var v = surf.v, n = v.length;
        for (var i = 0; i < n; i++) {{
          var ln = document.createElementNS(NS3, 'line');
          ln.setAttribute('stroke', '#94a3b8');
          ln.setAttribute('stroke-width', '0.5');
          gCtx3.appendChild(ln);
          ctx3Segs.push({{cid: cid, a: v[i], b: v[(i + 1) % n]}});
        }}
      }});
    }});

    // ---- camera ----
    var rx3, ry3, rz3, ux3, uy3, uz3, sc3;
    function cam3() {{
      var ca = Math.cos(az3), sa = Math.sin(az3);
      var ce = Math.cos(el3), se = Math.sin(el3);
      var fx = ce * ca, fy = ce * sa, fz = se;
      rx3 = fy; ry3 = -fx; rz3 = 0;
      var rl = Math.hypot(rx3, ry3) || 1; rx3 /= rl; ry3 /= rl;
      ux3 = ry3*fz - rz3*fy; uy3 = rz3*fx - rx3*fz; uz3 = rx3*fy - ry3*fx;
      sc3 = base3 * zoom3;
    }}
    function px3(x, y, z) {{ return W3/2 + panX3 + (x*rx3 + y*ry3 + z*rz3) * sc3; }}
    function py3(x, y, z) {{ return H3/2 + panY3 - (x*ux3 + y*uy3 + z*uz3) * sc3; }}
    function depth3(verts) {{
      var ca = Math.cos(az3), sa = Math.sin(az3), ce = Math.cos(el3), se = Math.sin(el3);
      var fx = ce*ca, fy = ce*sa, fz = se, s = 0;
      for (var i = 0; i < verts.length; i++)
        s += verts[i][0]*fx + verts[i][1]*fy + verts[i][2]*fz;
      return s / (verts.length || 1);
    }}

    // Base RGB per surface / sub-surface type; final color = base * shade.
    var SURF_RGB = {{
      wall: [206, 211, 220], roof: [150, 116, 96], roofceiling: [150, 116, 96],
      floor: [120, 128, 140]
    }};
    var SUB_RGB = {{
      fixedwindow: [125, 205, 238], operablewindow: [125, 205, 238],
      glassdoor: [125, 205, 238], skylight: [125, 205, 238],
      tubulardaylightdome: [125, 205, 238], tubulardaylightdiffuser: [125, 205, 238],
      fixeddoor: [228, 152, 92], door: [228, 152, 92], overheaddoor: [228, 152, 92]
    }};
    // Boundary conditions that count as the building's exterior envelope.
    var EXT_BC = {{outdoors: 1, ground: 1, groundfcfactormethod: 1,
      groundslabpreprocessoraverage: 1, groundbasementpreprocessoraveragewall: 1,
      foundation: 1}};

    function normal3(v) {{
      // Newell's method — robust to non-planar / winding direction.
      var nx = 0, ny = 0, nz = 0, a, b;
      for (var i = 0; i < v.length; i++) {{
        a = v[i]; b = v[(i + 1) % v.length];
        nx += (a[1] - b[1]) * (a[2] + b[2]);
        ny += (a[2] - b[2]) * (a[0] + b[0]);
        nz += (a[0] - b[0]) * (a[1] + b[1]);
      }}
      var L = Math.hypot(nx, ny, nz) || 1;
      return [nx / L, ny / L, nz / L];
    }}
    function rgbaShade(rgb, shade, a) {{
      return 'rgba(' + Math.round(rgb[0] * shade) + ',' + Math.round(rgb[1] * shade)
        + ',' + Math.round(rgb[2] * shade) + ',' + a + ')';
    }}

    function mkPoly3(verts, fill, stroke, sw, fo, so) {{
      var pts = verts.map(function(v) {{
        return px3(v[0],v[1],v[2]).toFixed(1) + ',' + py3(v[0],v[1],v[2]).toFixed(1);
      }}).join(' ');
      var el = document.createElementNS(NS3, 'polygon');
      el.setAttribute('points', pts);
      el.setAttribute('fill', fill);
      el.setAttribute('stroke', stroke);
      el.setAttribute('stroke-width', String(sw));
      if (fo != null) el.setAttribute('fill-opacity', String(fo));
      if (so != null) el.setAttribute('stroke-opacity', String(so));
      el.setAttribute('stroke-linejoin', 'round');
      return el;
    }}

    update3d = function() {{
      cam3();
      var anySelected = selSet.size > 0;
      var fill = (mode3 === 'fill');
      // Forward (camera) direction, for flat shading + sub-surface depth bias.
      var fwd = [Math.cos(el3) * Math.cos(az3), Math.cos(el3) * Math.sin(az3), Math.sin(el3)];

      // ---- context wireframe (hidden in filled mode) ----
      for (var i = 0; i < ctx3Segs.length; i++) {{
        var seg = ctx3Segs[i], ln = gCtx3.children[i];
        if (fill) {{ ln.style.display = 'none'; continue; }}
        ln.style.display = '';
        ln.setAttribute('stroke-opacity', (anySelected && !selSet.has(seg.cid)) ? '0.07' : '0.35');
        var a = seg.a, b = seg.b;
        ln.setAttribute('x1', px3(a[0],a[1],a[2]).toFixed(1));
        ln.setAttribute('y1', py3(a[0],a[1],a[2]).toFixed(1));
        ln.setAttribute('x2', px3(b[0],b[1],b[2]).toFixed(1));
        ln.setAttribute('y2', py3(b[0],b[1],b[2]).toFixed(1));
      }}

      // ---- filled solids (single depth-sorted layer in gSel3) ----
      while (gSel3.firstChild) gSel3.removeChild(gSel3.firstChild);
      while (gSub3.firstChild) gSub3.removeChild(gSub3.firstChild);

      // Wire mode: only the selected spaces get solids. Filled mode: the whole
      // building's exterior envelope (+ glazing); selection emphasizes, the
      // rest fades. Interior partitions/slabs are skipped so it reads as a
      // building shell rather than a box of boxes.
      if (!fill && !anySelected) return;
      var cids = fill ? Object.keys(data3d.spaces) : Array.from(selSet);
      var single = selSet.size === 1;

      var items = [];
      cids.forEach(function(cid) {{
        var isSel = selSet.has(cid);
        (data3d.spaces[cid] || []).forEach(function(surf) {{
          var ext = EXT_BC[surf.bc] || surf.t === 'roofceiling' || surf.t === 'roof';
          var n = normal3(surf.v);
          // Signed: >0 faces the camera, <0 faces away. OpenStudio normals point
          // out of the space, so this is a real outward/inward test.
          var signed = n[0]*fwd[0] + n[1]*fwd[1] + n[2]*fwd[2];
          var shade = 0.5 + 0.5 * Math.abs(signed);  // flat headlight shading

          // Decide whether & how to draw this surface.
          var draw = false, sAlpha = 1.0, cull = false;
          if (fill) {{
            if (isSel) {{ draw = true; sAlpha = 0.95; }}            // selection: show all faces
            else if (anySelected) {{ draw = ext; sAlpha = 0.07; cull = true; }}
            else {{ draw = ext; sAlpha = (surf.t === 'floor') ? 0.9 : 1.0; cull = true; }}
          }} else {{
            draw = isSel; sAlpha = 0.5;       // wire mode highlight
          }}
          // Backface culling: for the opaque envelope, draw only camera-facing
          // faces. This is what keeps occlusion stable while orbiting (no more
          // big walls sorting over small front elements like overhang soffits).
          if (draw && cull && signed <= 0) return;  // skips this surface AND its glazing

          if (draw) {{
            var base = SURF_RGB[surf.t] || [188, 196, 208];
            var f = rgbaShade(base, shade, sAlpha);
            var s = isSel ? 'rgba(96,165,250,0.95)'
                          : rgbaShade(base, shade * 0.62, Math.min(1, sAlpha + 0.0));
            items.push({{v: surf.v, fill: f, stroke: s, sw: isSel ? 1.5 : 0.5,
                         dep: depth3(surf.v)}});
          }}

          // Glazing & doors: shown for the envelope (filled, nothing selected),
          // for selected spaces, and for a single wire-mode selection.
          var showSub = (fill && (isSel || !anySelected)) || (!fill && single && isSel);
          if (showSub && (isSel || ext)) {{
            (surf.s || []).forEach(function(ss) {{
              var base = SUB_RGB[ss.t] || [125, 205, 238];
              var a = (anySelected && !isSel) ? 0.16 : 0.78;
              items.push({{
                v: ss.v,
                fill: rgbaShade(base, 0.9 + 0.1 * Math.abs(signed), a),
                stroke: rgbaShade(base, 0.7, Math.min(1, a + 0.22)),
                sw: 1.1,
                dep: depth3(ss.v) + 0.05   // bias toward camera so it sits on its wall
              }});
            }});
          }}
        }});
      }});

      // Painter's algorithm: far → near. With backface culling the remaining
      // (camera-facing) envelope faces rarely overlap, so this is stable.
      items.sort(function(a, b) {{ return a.dep - b.dep; }});
      items.forEach(function(it) {{
        gSel3.appendChild(mkPoly3(it.v, it.fill, it.stroke, it.sw));
      }});
    }};

    // ---- 3D mouse interaction ----
    var drag3 = null;
    svg3.addEventListener('mousedown', function(ev) {{
      ev.preventDefault();
      drag3 = {{x: ev.clientX, y: ev.clientY, az: az3, el: el3,
                px: panX3, py: panY3, pan: ev.button === 2 || ev.shiftKey}};
      svg3.classList.add('drag3');
    }});
    window.addEventListener('mousemove', function(ev) {{
      if (!drag3) return;
      var dx = ev.clientX - drag3.x, dy = ev.clientY - drag3.y;
      if (drag3.pan) {{ panX3 = drag3.px + dx; panY3 = drag3.py + dy; }}
      else {{
        az3 = drag3.az + dx * 0.008;
        el3 = Math.max(-1.45, Math.min(1.55, drag3.el + dy * 0.008));
      }}
      update3d();
    }});
    window.addEventListener('mouseup', function() {{ drag3 = null; svg3.classList.remove('drag3'); }});
    svg3.addEventListener('contextmenu', function(ev) {{ ev.preventDefault(); }});
    svg3.addEventListener('wheel', function(ev) {{
      ev.preventDefault();
      zoom3 = Math.max(0.1, Math.min(30, zoom3 * (ev.deltaY < 0 ? 1.12 : 1 / 1.12)));
      update3d();
    }}, {{passive: false}});

    // ---- 3D view presets ----
    var presets3 = {{iso: [-1.05, 0.42], top: [-1.5708, 1.55], front: [-1.5708, 0.0], side: [0.0, 0.0]}};
    root.querySelectorAll('[data-v3]').forEach(function(b) {{
      b.onclick = function() {{
        var v = b.getAttribute('data-v3');
        if (v === 'fit') {{ zoom3 = 1; panX3 = 0; panY3 = 0; }}
        else if (presets3[v]) {{
          az3 = presets3[v][0]; el3 = presets3[v][1];
          root.querySelectorAll('[data-v3]:not([data-v3="fit"])').forEach(function(o) {{
            o.classList.toggle('active', o === b);
          }});
        }}
        update3d();
      }};
    }});

    // ---- wireframe / filled mode ----
    root.querySelectorAll('[data-m3]').forEach(function(b) {{
      b.onclick = function() {{
        mode3 = b.getAttribute('data-m3');
        root.querySelectorAll('[data-m3]').forEach(function(o) {{
          o.classList.toggle('active', o === b);
        }});
        update3d();
      }};
    }});

    // ---- 2D / 3D tab switching ----
    var pane2d = root.querySelector('.fp-2d-pane');
    var pane3d = root.querySelector('.fp-3d-pane');
    root.querySelectorAll('.fp-view-tab').forEach(function(btn) {{
      btn.onclick = function() {{
        root.querySelectorAll('.fp-view-tab').forEach(function(b) {{ b.classList.remove('active'); }});
        btn.classList.add('active');
        var is3d = btn.getAttribute('data-view') === '3d';
        pane2d.style.display = is3d ? 'none' : '';
        pane3d.style.display = is3d ? '' : 'none';
        if (is3d) update3d();
      }};
    }});

    // Initial draw (populates wireframe context; nothing selected yet)
    update3d();
  }}

}})();
"""


class FloorPlan2D:
    """IPython-displayable interactive 2D floor plan."""

    def __init__(
        self,
        model: FloorPlanModel,
        title: str = "Floor Plan",
        theme: str = "dark",
        os_model=None,
        path: str | None = None,
        property_dict: dict[str, list] | None = None,
    ):
        self.model = model
        self.title = title
        self.theme = theme if theme in THEMES else "dark"
        self.os_model = os_model      # raw openstudio.model.Model, for assignment
        self.path = path              # source .osm path, for "Update .osm"
        # {name: [allowed values]} pre-declared editable additional properties.
        # Each surfaces under "Color by → Additional Property"; a dedicated
        # per-space dropdown UI is a planned follow-up (today the right-hand
        # Assign control already writes additional properties).
        self.property_dict: dict[str, list[str]] = {}
        for name, values in (property_dict or {}).items():
            self.property_dict[name] = [str(v) for v in values]
        for name in self.property_dict:
            if name not in model.additional_prop_names:
                model.additional_prop_names.append(name)
        model.additional_prop_names.sort()

    def _register_store(self, wid: str) -> None:
        """Register this viewer's model + {cid: raw Space} for live assignment."""
        if self.os_model is None:
            return
        spaces = {sp.cid: sp.raw for sp in self.model.spaces if sp.raw is not None}
        _FP_STORE[wid] = {"model": self.os_model, "spaces": spaces, "path": self.path}

    def _repr_mimebundle_(self, include=None, exclude=None):
        return {"text/html": self._repr_html_()}

    def _build_3d_payload(self) -> dict:
        """Build the 3D JSON payload: centered coords, radius, per-space surfaces."""
        all_pts: list[list[float]] = []
        for sp in self.model.spaces:
            for surf in sp.surfaces_3d:
                all_pts.extend(surf["v"])
                for ss in surf["s"]:
                    all_pts.extend(ss["v"])
        if not all_pts:
            return {"radius": 1.0, "spaces": {}}
        xs = [p[0] for p in all_pts]
        ys = [p[1] for p in all_pts]
        zs = [p[2] for p in all_pts]
        cx = (min(xs) + max(xs)) / 2
        cy = (min(ys) + max(ys)) / 2
        cz = (min(zs) + max(zs)) / 2
        radius = max(max(xs)-min(xs), max(ys)-min(ys), max(zs)-min(zs), 1.0) / 2

        def shift(v: list[float]) -> list[float]:
            return [round(v[0]-cx, 3), round(v[1]-cy, 3), round(v[2]-cz, 3)]

        spaces: dict[str, list] = {}
        for sp in self.model.spaces:
            surfs = []
            for surf in sp.surfaces_3d:
                subs = [{"t": ss["t"], "v": [shift(p) for p in ss["v"]]}
                        for ss in surf["s"]]
                surfs.append({
                    "t": surf["t"],
                    "bc": surf.get("bc", ""),
                    "v": [shift(p) for p in surf["v"]],
                    "s": subs,
                })
            if surfs:
                spaces[sp.cid] = surfs
        return {"radius": round(radius, 3), "spaces": spaces}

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
                "outdoor_air": sp.outdoor_air,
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

    def _space_type_list(self) -> str:
        """The left sidebar's space-type rows (one per distinct type used)."""
        counts: dict[str, int] = {}
        for sp in self.model.spaces:
            counts[sp.space_type] = counts.get(sp.space_type, 0) + 1

        parts: list[str] = []
        for tname in sorted(counts, key=str.lower):
            n = counts[tname]
            parts.append(
                f'<div class="fp-row fp-trow" data-type="{_esc(tname)}">'
                f'<span class="sw"></span>'
                f'<span class="meta"><span class="nm" title="{_esc(tname)}">'
                f'{_esc(tname)}</span>'
                f'<span class="sub">{n} space{"s" if n != 1 else ""}</span>'
                f'</span></div>'
            )
        parts.append('<div class="fp-noresults">No space types match.</div>')
        return "".join(parts)

    def _repr_html_(self) -> str:
        m = self.model
        wid = "osm-fp-" + uuid.uuid4().hex
        self._register_store(wid)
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
            {
                "additional_prop_names": m.additional_prop_names,
                "all_space_types": m.all_space_types,
                "all_construction_sets": m.all_construction_sets,
                "all_outdoor_air": m.all_outdoor_air,
                "viewer_id": wid,
                "assignable": self.os_model is not None,
            },
            ensure_ascii=False,
        ).replace("</", "<\\/")
        payload3d = json.dumps(
            self._build_3d_payload(), ensure_ascii=False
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
    <span class="fp-savebar">
      <span class="fp-pending"></span>
      <button class="fp-save-btn" title="Apply staged assignments to the model and write the .osm">⤓ Update .osm</button>
      <button class="fp-revert-btn" title="Discard staged assignments">Revert</button>
    </span>
    <div class="fp-view-tabs">
      <button class="fp-view-tab active" data-view="2d">2D</button>
      <button class="fp-view-tab" data-view="3d">3D</button>
    </div>
    <div class="fp-levels">{level_btns}</div>
    <span class="fp-spacer"></span>
    <span class="fp-ctl">Color by
      <select class="fp-cb-select">
        <option value="type">Space Type</option>
        <option value="heating_plant">Heating Plant</option>
        <option value="cooling_plant">Cooling Plant</option>
        <option value="construction_set">Construction Set</option>
        <option value="outdoor_air">Outdoor Air</option>
        <option value="additional_props">Additional Property</option>
        <option value="zone">Thermal Zone</option>
      </select>
      <select class="fp-prop-select"{prop_select_style}></select>
    </span>
    <label class="fp-switch"><input type="checkbox" class="fp-labels"> Labels</label>
    <span class="fp-zoom">
      <button data-z="out" title="Zoom out">−</button><button data-z="fit" title="Fit view">Fit</button><button data-z="in" title="Zoom in">+</button>
    </span>
    <span class="fp-sel-badge"></span>
    <button class="fp-selectall-btn" title="Select every visible space (use the legend to hide types first)">Select all</button>
    <button class="fp-copy-btn" disabled title="Select spaces to copy code">&lt;/&gt;</button>
  </div>
  <div class="fp-body">
    <div class="fp-side">
      <div class="fp-listmode">
        <button class="fp-lm-btn active" data-listmode="spaces">Spaces</button>
        <button class="fp-lm-btn" data-listmode="types">Space Types</button>
      </div>
      <div class="fp-search-wrap">
        <input class="fp-search" type="search" placeholder="Search spaces…">
      </div>
      <div class="fp-list fp-scroll">{self._space_list()}</div>
      <div class="fp-typelist fp-scroll" style="display:none">{self._space_type_list()}</div>
    </div>
    <div class="fp-stage">
      <div class="fp-toast">Copied!</div>
      <div class="fp-2d-pane">{svg}</div>
      <div class="fp-3d-pane" style="display:none">
        <svg class="fp-3d-svg" xmlns="http://www.w3.org/2000/svg"></svg>
        <div class="fp-3d-overlay">
          <span class="fp-3d-views">
            <button data-m3="wire" class="active">Wireframe</button>
            <button data-m3="fill">Filled</button>
          </span>
          <span class="fp-3d-views">
            <button data-v3="iso" class="active">Iso</button>
            <button data-v3="top">Top</button>
            <button data-v3="front">Front</button>
            <button data-v3="side">Side</button>
          </span>
          <span class="fp-3d-views">
            <button data-v3="fit">⊡ Fit</button>
          </span>
        </div>
        <div class="fp-3d-hint">Drag · Shift+drag to pan · Scroll to zoom</div>
      </div>
    </div>
    <div class="fp-right">
      <div class="fp-sec-head">Properties</div>
      <div class="fp-inspect fp-scroll">
        <span class="muted">Select a space in the list or plan to inspect it.</span>
      </div>
      <div class="fp-assign-sec" style="display:none">
        <div class="fp-sec-head"><span class="fp-assign-title">Assign Space Type</span></div>
        <div class="fp-assign-body">
          <select class="fp-assign-select"></select>
          <input class="fp-assign-input" type="text" placeholder="value…" list="{wid}-vals" style="display:none">
          <datalist id="{wid}-vals"></datalist>
          <button class="fp-assign-btn" disabled>Select spaces first</button>
        </div>
      </div>
      <div class="fp-legend-sec">
        <div class="fp-sec-head"><span class="fp-legend-title">Space Types</span></div>
        <div class="fp-legend-body fp-scroll"></div>
      </div>
    </div>
  </div>
  <script class="fp-data" type="application/json">{payload}</script>
  <script class="fp-meta" type="application/json">{meta_payload}</script>
  <script class="fp-data3d" type="application/json">{payload3d}</script>
  <script>{js}</script>
</div>
"""


def render_floor_plan(
    model, title: str = "Floor Plan", theme: str = "dark", path: str | None = None,
    property_dict: dict[str, list] | None = None,
) -> FloorPlan2D:
    return FloorPlan2D(
        extract_floor_plan(model), title=title, theme=theme,
        os_model=model, path=path, property_dict=property_dict,
    )
