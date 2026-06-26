"""Interactive 2D floor-plan viewer for a Jupyter notebook.

``Model.floor_plan()`` renders this: a top-down plan of the building's spaces,
one selectable level at a time.

Layout: a searchable list down the left (grouped by level, selection synced
both ways with the plan — clicking a row focuses the camera on that space;
clicking a space scrolls its row into view, and a Spaces/Space Types toggle
lets you pick a whole space type at once), the plan in the middle with pan/zoom
and an auto-fit camera, and a right panel holding the selected space's
properties plus the color legend. A "Color By" selector switches coloring
between Space Type, Outdoor Air, Thermal Zone, Heating Plant, Cooling Plant,
Construction Set, and any Space Additional Property. Dark theme by default;
pass ``theme="light"`` for the light variant. Self-contained inline
HTML/SVG/JS — no dependencies.
"""

from __future__ import annotations

import base64
import html
import json
import shutil
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_PALETTE = [
    "#5B8DEF", "#34C39A", "#F5B83D", "#EE6C6C", "#9B7BF2",
    "#39C3DD", "#F2924C", "#EC74B5", "#9CCF3F", "#8E9DB3",
    "#3DC9B4", "#BB7DEB", "#E3C53C", "#6BD493", "#E58E8E",
    "#5CC8E8", "#C99BEF", "#52CFA6",
]
_NONE_COLOR_LIGHT = "#cfd6df"
_NONE_COLOR_DARK = "#3b4a63"
M2_TO_FT2 = 10.7639

# Additional properties that are maintained behind the scenes (mirrored from a
# SpaceType when assigned) but never surfaced in the viewer — neither as a
# "Color by → Additional Property" option nor in the inspector's property list.
from .space_type import _DHW_FEATURE  # noqa: E402  (service-hot-water W/person)

_HIDDEN_ADDITIONAL_PROPS = {_DHW_FEATURE}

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
        "sel_stroke": "#ff3b46",
        "sel_glow": "rgba(255,59,70,.6)",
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
        "sel_stroke": "#e11d48",
        "sel_glow": "rgba(225,29,72,.55)",
    },
}


def _esc(text: str) -> str:
    return html.escape(str(text), quote=True)


# --------------------------------------------------------------------------- #
# PDF overlay  (shares the ./overlay/ folder + format with epout's
# LightingTakeoff, so a drawing aligned in one tool shows up in the other)
# --------------------------------------------------------------------------- #


def _notebook_dir() -> Path:
    """Best-effort: the directory containing the running notebook."""
    try:
        from IPython import get_ipython  # type: ignore[import]
        ip = get_ipython()
        if ip is not None:
            # VS Code injects __vsc_ipynb_file__ into the user namespace.
            nb_path = ip.user_ns.get("__vsc_ipynb_file__")
            if nb_path:
                return Path(nb_path).parent
    except Exception:
        pass
    return Path.cwd()


def _overlay_dir(base: Path | None = None) -> Path:
    d = (base or _notebook_dir()) / "overlay"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _overlay_config_path(base: Path | None = None) -> Path:
    return _overlay_dir(base) / "overlay-config.json"


def _read_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def _write_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _safe_file_name(value: str) -> str:
    invalid = set('<>:"/\\|?*')
    cleaned = "".join("_" if ch in invalid else ch for ch in value).strip()
    return cleaned or "level"


def _normalize_overlay(entry: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": entry.get("id") or ("ov" + uuid.uuid4().hex[:8]),
        "pdf_file": entry.get("pdf_file", ""),
        "filename": entry.get("filename", entry.get("pdf_file", "")),
        "page_index": int(entry.get("page_index", 0)),
        "dpi": float(entry.get("dpi", 150.0)),
        "offset_x": float(entry.get("offset_x", 0.0)),
        "offset_y": float(entry.get("offset_y", 0.0)),
        # Non-uniform scale + rotation — same transform model as epout's
        # LightingTakeoff, so a sheet aligned in either tool matches in both.
        # Legacy single "scale" maps onto both axes.
        "scale_x": float(entry.get("scale_x", entry.get("scale", 1.0))),
        "scale_y": float(entry.get("scale_y", entry.get("scale", 1.0))),
        "rotation": float(entry.get("rotation", 0.0)),
        "opacity": float(entry.get("opacity", 0.55)),
        "locked": bool(entry.get("locked", False)),
    }


def _load_overlays(base: Path | None = None) -> dict[str, list[dict[str, Any]]]:
    """level -> list of overlay entries, migrating the legacy single-dict form."""
    raw_levels = _read_json(_overlay_config_path(base)).get("levels", {})
    out: dict[str, list[dict[str, Any]]] = {}
    for level, value in (raw_levels or {}).items():
        entries = value if isinstance(value, list) else [value]
        out[level] = [_normalize_overlay(e) for e in entries if e]
    return out


def _save_overlays(overlays: dict[str, list[dict[str, Any]]], base: Path | None = None) -> None:
    _write_json(_overlay_config_path(base), {"levels": overlays})


def _extract_pdf_page(raw: bytes, page_index: int) -> tuple[bytes, int] | None:
    """Pull a single page out of a (possibly huge) PDF as its own 1-page PDF.

    Returns ``(single_page_pdf_bytes, page_count_of_source)`` with the page
    clamped to a valid index, or ``None`` when PyMuPDF is missing or the bytes
    can't be parsed. Keeping only the chosen page is what stops large
    multi-sheet drawing sets from being copied into ``overlay/`` whole.
    """
    try:
        import fitz  # PyMuPDF
    except ImportError:
        return None
    try:
        with fitz.open(stream=raw, filetype="pdf") as src:
            page_count = src.page_count
            if page_count == 0:
                return None
            idx = page_index if 0 <= page_index < page_count else 0
            out = fitz.open()
            out.insert_pdf(src, from_page=idx, to_page=idx)
            single = out.tobytes(garbage=4, deflate=True)
            out.close()
    except Exception:
        return None
    return single, page_count


def _render_overlay_png_b64(
    pdf_path: Path, page_index: int, dpi: float
) -> tuple[str, int, int] | None:
    """Render one PDF page to a base64 PNG data URI.

    Returns ``(data_uri, page_index, page_count)`` (page_index clamped to a
    valid page), or ``None`` when PyMuPDF is missing or the PDF can't be read.
    """
    try:
        import fitz  # PyMuPDF
    except ImportError:
        return None
    if not pdf_path.exists():
        return None
    try:
        with fitz.open(pdf_path) as doc:
            page_count = doc.page_count
            if page_index < 0 or page_index >= page_count:
                page_index = 0
            page = doc.load_page(page_index)
            pixmap = page.get_pixmap(dpi=max(int(round(dpi)), 1), alpha=False)
            png = pixmap.tobytes("png")
    except Exception:
        return None
    uri = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    return uri, page_index, page_count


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
    # 3D world-space surfaces (walls/roof/floor + sub-surfaces) for the 3D view.
    surfaces_3d: list = field(default_factory=list, repr=False, compare=False)
    # Raw openstudio Space, kept for writing GUI-assigned properties back to the
    # model. Excluded from repr/compare; never serialized into the JS payload.
    raw: Any = field(default=None, repr=False, compare=False)


@dataclass
class FloorPlanModel:
    levels: list[str]                     # ordered bottom -> top
    spaces: list[SpaceShape]
    space_types: list[str]                # distinct, for the legend/colors
    additional_prop_names: list[str] = field(default_factory=list)
    # All DesignSpecificationOutdoorAir names in the model — the assign targets.
    outdoor_air_specs: list[str] = field(default_factory=list)
    # All DefaultConstructionSet names in the model — the assign targets.
    construction_sets: list[str] = field(default_factory=list)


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
            ss_name = (_safe(lambda: ss.nameString(), "") or "").strip()
            if len(ss_pts) >= 3:
                subs.append({"t": ss_type, "n": ss_name, "v": ss_pts})
        s_name = (_safe(lambda: surface.nameString(), "") or "").strip()
        result.append({"t": stype, "n": s_name, "bc": bc, "v": pts, "s": subs})
    return result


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
    """Name of the space's directly-assigned DesignSpecificationOutdoorAir."""
    dsoa = _opt(_safe(lambda: space.designSpecificationOutdoorAir()))
    return (dsoa.nameString().strip() if dsoa is not None else "") or ""


def _space_additional_props(space) -> dict[str, str]:
    ap = _safe(lambda: space.additionalProperties())
    if ap is None:
        return {}
    props: dict[str, str] = {}
    for feat_name in _safe(lambda: list(ap.featureNames()), []) or []:
        if feat_name in _HIDDEN_ADDITIONAL_PROPS:
            continue   # e.g. DHW — tracked on the space but not shown in the GUI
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

    # Every SpaceType in the model is an assignable target — including ones no
    # space uses yet (e.g. just loaded via load_space_templates), so they show
    # up in the assign dropdown even before anything is colored by them.
    for st in _safe(lambda: list(model.getSpaceTypes()), []) or []:
        name = _safe(lambda: st.nameString().strip(), "") or ""
        if name and name not in type_order:
            type_order.append(name)

    # All DesignSpecificationOutdoorAir objects in the model are assignable
    # targets, even ones no space currently uses.
    oa_specs: list[str] = []
    for dsoa in _safe(lambda: list(model.getDesignSpecificationOutdoorAirs()), []) or []:
        name = _safe(lambda: dsoa.nameString().strip(), "") or ""
        if name and name not in oa_specs:
            oa_specs.append(name)

    # Every DefaultConstructionSet in the model is an assignable target.
    cs_names: list[str] = []
    for cs in _safe(lambda: list(model.getDefaultConstructionSets()), []) or []:
        name = _safe(lambda: cs.nameString().strip(), "") or ""
        if name and name not in cs_names:
            cs_names.append(name)

    levels = sorted(level_z, key=lambda name: (level_z[name], name))
    return FloorPlanModel(
        levels=levels,
        spaces=spaces,
        space_types=sorted(type_order),
        additional_prop_names=sorted(all_prop_names),
        outdoor_air_specs=sorted(oa_specs),
        construction_sets=sorted(cs_names),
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
#{wid} .fp-fill-ctl {{ display: inline-flex; align-items: center; gap: 6px;
  font-size: 12px; color: {muted}; white-space: nowrap; }}
#{wid} .fp-fill-ctl input[type=range] {{ width: 76px; cursor: pointer; accent-color: {accent}; }}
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
#{wid} .fp-bulkbar {{ display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-top: 7px; }}
#{wid} .fp-bulkbar button {{ cursor: pointer; border: 1px solid {accent_border};
  background: {accent_soft}; color: {accent}; border-radius: 8px;
  padding: 4px 9px; font-size: 11.5px; font-weight: 600; white-space: nowrap; }}
#{wid} .fp-bulkbar button:hover {{ border-color: {accent}; }}
#{wid} .fp-bulkbar .fp-selclear {{ background: {chip_bg}; color: {muted};
  border-color: {border2}; }}
#{wid} .fp-selcount {{ font-size: 11px; color: {faint}; margin-left: auto;
  white-space: nowrap; }}
#{wid} .fp-listmode {{ display: flex; gap: 2px; background: {chip_bg};
  border: 1px solid {border2}; border-radius: 9px; padding: 3px; margin-top: 8px; }}
#{wid} .fp-listmode button {{ flex: 1; cursor: pointer; border: none; border-radius: 7px;
  padding: 4px 8px; background: transparent; color: {muted}; font-weight: 600;
  font-size: 12px; transition: all .12s; }}
#{wid} .fp-listmode button:hover {{ color: {text}; }}
#{wid} .fp-listmode button.active {{ background: {chip_active}; color: {accent};
  box-shadow: 0 1px 3px {shadow}; }}
#{wid} .fp-list {{ flex: 1 1 auto; overflow-y: auto; padding: 0 8px 8px; }}
#{wid} .fp-typelist {{ flex: 1 1 auto; overflow-y: auto; padding: 8px; }}
#{wid} .fp-trow {{ display: flex; align-items: center; gap: 9px; padding: 7px 8px;
  border-radius: 8px; cursor: pointer; transition: background .1s; }}
#{wid} .fp-trow:hover {{ background: {hover}; }}
#{wid} .fp-trow.sel {{ background: {accent_soft};
  box-shadow: inset 0 0 0 1px {accent_border}; }}
#{wid} .fp-trow.hide {{ display: none; }}
#{wid} .fp-trow .sw {{ width: 11px; height: 11px; border-radius: 3.5px; flex: none;
  border: 1px solid {sp_stroke}; }}
#{wid} .fp-trow .meta {{ min-width: 0; flex: 1 1 auto; display: flex;
  flex-direction: column; }}
#{wid} .fp-trow .nm {{ font-size: 12.5px; font-weight: 600; color: {text2};
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
#{wid} .fp-trow.sel .nm {{ color: {accent_strong}; }}
#{wid} .fp-trow .sub {{ font-size: 10.5px; color: {faint}; }}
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
/* ---- view tabs (2D / 3D) ---- */
#{wid} .fp-view-tabs {{ display: flex; gap: 2px; background: {chip_bg};
  border: 1px solid {border2}; border-radius: 9px; padding: 3px; }}
#{wid} .fp-view-tab {{ cursor: pointer; border: none; border-radius: 7px;
  padding: 4px 14px; background: transparent; color: {muted}; font-weight: 700;
  font-size: 12.5px; transition: all .12s; }}
#{wid} .fp-view-tab:hover {{ color: {text}; }}
#{wid} .fp-view-tab.active {{ background: {chip_active}; color: {accent};
  box-shadow: 0 1px 3px {shadow}; }}
/* ---- 2D / 3D panes ---- */
#{wid} .fp-2d-pane, #{wid} .fp-3d-pane {{ position: absolute; inset: 0; overflow: hidden; }}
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
#{wid} .sp {{ stroke: {sp_stroke}; stroke-width: 1.1;
  vector-effect: non-scaling-stroke; cursor: pointer;
  fill-opacity: var(--sp-fill, .88);
  transition: fill-opacity .12s; }}
#{wid} .sp:hover {{ fill-opacity: calc(var(--sp-fill, .88) + .12); stroke: {accent}; stroke-width: 2; }}
/* Selected spaces are marked with a bold red outline + glow (the fill is left
   untouched, so selection reads as an outline rather than a brightened fill).
   The red contrasts with the blue hover accent and stays legible even when the
   fill slider is low and a PDF sheet sits underneath. */
#{wid} .sp.sel {{ stroke: {sel_stroke}; stroke-width: 3.4; stroke-opacity: 1;
  filter: drop-shadow(0 0 3px {sel_glow}) drop-shadow(0 0 7px {sel_glow}); }}
#{wid} .sp.dim {{ fill-opacity: calc(var(--sp-fill, .88) * .12); stroke-opacity: .25; }}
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
#{wid} .fp-edit-head {{ font-size: 10.5px; font-weight: 700; letter-spacing: .08em;
  text-transform: uppercase; color: {faint}; margin: 11px 0 3px; }}
#{wid} .fp-kv-edit {{ align-items: center; }}
#{wid} .fp-kv-edit select {{ border: 1px solid {border2}; border-radius: 7px;
  padding: 4px 7px; background: {input_bg}; color: {text}; cursor: pointer;
  font-size: 12px; max-width: 60%; }}
#{wid} .fp-kv-edit select:hover {{ border-color: {accent_border}; }}
#{wid} .fp-kv-edit select:focus {{ border-color: {accent}; outline: none;
  box-shadow: 0 0 0 3px {accent_soft}; }}
#{wid} .fp-sel-list {{ display: flex; flex-direction: column; gap: 1px; }}
#{wid} .fp-sel-item {{ font-size: 11.5px; color: {text2}; padding: 2px 0;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  border-bottom: 1px solid {border}; }}
#{wid} .fp-sel-item.muted {{ color: {faint}; border-bottom: none; }}
#{wid} .fp-surftree {{ display: flex; flex-direction: column; gap: 1px; }}
#{wid} .fp-surf-row {{ display: flex; align-items: center; gap: 7px;
  font-size: 11.5px; color: {text2}; padding: 3px 6px; border-radius: 6px;
  cursor: pointer; }}
#{wid} .fp-surf-row:hover {{ background: {accent_soft}; }}
#{wid} .fp-surf-row.active {{ background: {accent_soft};
  box-shadow: inset 0 0 0 1px {accent_border}; }}
#{wid} .fp-surf-sub {{ padding-left: 20px; }}
#{wid} .fp-surf-dot {{ width: 9px; height: 9px; border-radius: 2px;
  flex: none; }}
#{wid} .fp-surf-name {{ overflow: hidden; text-overflow: ellipsis;
  white-space: nowrap; flex: 1 1 auto; min-width: 0; }}
#{wid} .fp-surf-meta {{ color: {faint}; flex: none; font-size: 10.5px; }}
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

/* ---- PDF overlay panel (right side, below legend) ---- */
#{wid} .fp-ov-sec {{ flex: none; border-top: 1px solid {border};
  display: flex; flex-direction: column; max-height: 46%; }}
#{wid} .fp-ov-sec.fp-collapsed {{ max-height: none; }}
#{wid} .fp-ov-head {{ cursor: pointer; user-select: none; }}
#{wid} .fp-ov-head:hover {{ color: {accent}; }}
#{wid} .fp-ov-caret {{ display: inline-block; transition: transform .12s; font-size: 9px;
  color: {faint}; }}
#{wid} .fp-ov-sec:not(.fp-collapsed) .fp-ov-caret {{ transform: rotate(90deg); }}
#{wid} .fp-ov-sec.fp-collapsed .fp-ov-body {{ display: none; }}
#{wid} .fp-ov-body {{ overflow-y: auto; padding: 0 12px 12px; }}
#{wid} .fp-ov-level {{ color: {accent}; font-weight: 600; text-transform: none;
  letter-spacing: 0; }}
#{wid} .fp-ov-upload {{ display: flex; gap: 6px; align-items: center; margin-bottom: 7px; }}
#{wid} .fp-ov-page-lbl {{ font-size: 11px; color: {muted}; white-space: nowrap; }}
#{wid} .fp-ov-page-in {{ width: 42px; background: {input_bg}; color: {text};
  border: 1px solid {border2}; border-radius: 6px; padding: 4px 5px; font-size: 12px; }}
#{wid} .fp-ov-add {{ flex: 1; cursor: pointer; border: 1px solid {accent_border};
  background: {accent_soft}; color: {accent}; border-radius: 8px; padding: 5px 8px;
  font-size: 12px; font-weight: 600; }}
#{wid} .fp-ov-add:hover {{ border-color: {accent}; }}
#{wid} .fp-ov-status {{ font-size: 11px; color: {muted}; margin-bottom: 7px; }}
#{wid} .fp-ov-status.loaded {{ color: {accent}; }}
#{wid} .fp-ov-item {{ display: flex; align-items: center; gap: 6px; padding: 5px 7px;
  border: 1px solid {border2}; border-radius: 8px; margin-bottom: 5px; cursor: pointer;
  font-size: 11.5px; }}
#{wid} .fp-ov-item.sel {{ border-color: {accent}; box-shadow: inset 0 0 0 1px {accent_border};
  background: {accent_soft}; }}
#{wid} .fp-ov-item .nm {{ flex: 1; min-width: 0; white-space: nowrap; overflow: hidden;
  text-overflow: ellipsis; color: {text2}; }}
#{wid} .fp-ov-item .pg {{ color: {muted}; }}
#{wid} .fp-ov-item .lk {{ color: {faint}; }}
#{wid} .fp-ov-item .rm {{ cursor: pointer; border: none; background: transparent;
  color: {faint}; font-size: 13px; padding: 0 2px; }}
#{wid} .fp-ov-item .rm:hover {{ color: #e0556b; }}
#{wid} .fp-ov-align {{ border: 1px solid {border}; border-radius: 9px; padding: 8px 9px;
  margin-top: 4px; }}
#{wid} .fp-ov-editbar {{ display: flex; align-items: center; gap: 7px; margin-bottom: 6px; }}
#{wid} .fp-ov-lock {{ cursor: pointer; border: 1px solid {border2}; background: {chip_bg};
  color: {text}; border-radius: 8px; padding: 4px 11px; font-size: 12px; font-weight: 600; }}
#{wid} .fp-ov-lock.editing {{ border-color: {accent}; background: {accent_soft}; color: {accent}; }}
#{wid} .fp-ov-lockstate {{ font-size: 11px; color: {muted}; }}
#{wid} .fp-ov-edit label {{ display: block; font-size: 11px; color: {muted}; margin: 7px 0 3px; }}
#{wid} .fp-ov-edit input[type=range] {{ width: 100%; accent-color: {accent}; }}
#{wid} .fp-ov-pagebar {{ font-size: 11px; color: {muted}; display: flex; align-items: center;
  gap: 5px; margin: 7px 0 2px; }}
#{wid} .fp-ov-pagebar button {{ cursor: pointer; border: 1px solid {border2}; background: {chip_bg};
  color: {text}; border-radius: 6px; padding: 1px 8px; }}
#{wid} .fp-ov-pagenum {{ width: 40px; background: {input_bg}; color: {text};
  border: 1px solid {border2}; border-radius: 6px; padding: 2px 4px; font-size: 11px;
  text-align: center; }}
#{wid} .fp-ov-rotate, #{wid} .fp-ov-nudge {{ font-size: 11px; color: {muted}; margin-top: 7px; }}
#{wid} .fp-ov-rotate button, #{wid} .fp-ov-nudge button {{ cursor: pointer;
  border: 1px solid {border2}; background: {chip_bg}; color: {text};
  border-radius: 6px; padding: 2px 7px; margin: 2px 2px 0 0; }}
#{wid} .fp-ov-rotate button:hover, #{wid} .fp-ov-nudge button:hover {{ border-color: {accent}; color: {accent}; }}
#{wid} .fp-ov-hint {{ font-size: 10.5px; color: {faint}; margin-top: 9px; }}
#{wid} .fp-ov-hint code {{ background: {hover}; padding: 1px 4px; border-radius: 3px; }}
#{wid} image.fp-ov-img {{ pointer-events: none; }}

/* ---- empty state ---- */
#{wid} .fp-empty {{ padding: 40px; color: {muted}; text-align: center; }}
"""

_ESM = r"""
function render({ model, el }) {
  var root = el;
  root.id = model.get("wid");          // CSS is scoped to this id
  root.innerHTML = model.get("inner_html");
  var P = model.get("payload");
  var data = P.info;
  var meta = { additional_prop_names: P.additional_prop_names };
  var editableProps = P.editable_props || {};   // {name: [allowed values]}
  var W = P.width, H = P.height;
  var stage = root.querySelector('.fp-stage');
  var svg = root.querySelector('svg.fp-svg');
  var vp = root.querySelector('.fp-vp');
  var inspect = root.querySelector('.fp-inspect');
  var legendTitle = root.querySelector('.fp-legend-title');
  var legendBody = root.querySelector('.fp-legend-body');
  var listEl = root.querySelector('.fp-list');
  var typeListEl = root.querySelector('.fp-typelist');
  var listMode = 'space';   // 'space' (rows) or 'type' (one row per space type)
  var ovLayer = root.querySelector('.fp-ov-layer');
  var PALETTE = P.palette;
  var NONE_COLOR = P.none_color;
  var selected = new Set();   // multi-select: every selected space cid
  var primaryCid = null;      // last-clicked cid (drives single-space inspector)
  var colorMap = {};
  var cbKey = 'type', cbProp = '';
  var hiddenVals = {};
  var update3d = function() {};   // reassigned by the 3D view block (if present)
  // Surface tree (model.floor_plan(show_surfaces=True)): show a per-space
  // Surface → SubSurface tree in the inspector; clicking a row emphasizes that
  // exact surface in the 3D view. hlSurf is {cid, si, ssi|null}.
  var showSurfaces = !!P.show_surfaces;
  var hlSurf = null;
  // Swatch colors mirror the 3D view's SURF_RGB / SUB_RGB so the tree dots read
  // the same as the geometry.
  var SURF_SWATCH = { wall: '#ced3dc', roof: '#967460', roofceiling: '#967460',
    floor: '#78808c' };
  var SUB_SWATCH = { fixedwindow: '#7dcdee', operablewindow: '#7dcdee',
    glassdoor: '#7dcdee', skylight: '#7dcdee', tubulardaylightdome: '#7dcdee',
    tubulardaylightdiffuser: '#7dcdee', fixeddoor: '#e4985c', door: '#e4985c',
    overheaddoor: '#e4985c' };

  // ---------- PDF overlays (per level) ----------
  var overlays = {};
  Object.keys(P.overlays || {}).forEach(function(lv) {
    var v = P.overlays[lv];
    overlays[lv] = Array.isArray(v) ? v : (v ? [v] : []);
  });
  var selectedOverlayId = null;
  function sendToKernel(obj) { model.send(obj); return true; }
  function curOvList() { var lv = currentLevel(); if (!overlays[lv]) overlays[lv] = []; return overlays[lv]; }
  function selectedOv() {
    var list = curOvList();
    for (var i = 0; i < list.length; i++) if (list[i].id === selectedOverlayId) return list[i];
    return null;
  }
  function renderOverlays() {
    if (!ovLayer) return;
    ovLayer.innerHTML = '';
    var NS = 'http://www.w3.org/2000/svg';
    (overlays[currentLevel()] || []).forEach(function(ov) {
      if (!ov.uri) return;
      // Identical transform to epout's LightingTakeoff so a sheet aligned in
      // either tool renders in the same place: non-uniform scale, then rotate
      // about the image centre.
      var sx = ov.scale_x || ov.scale || 1;
      var sy = ov.scale_y || ov.scale || 1;
      var rot = ov.rotation || 0;
      var imgW = W * sx, imgH = H * sy;
      var g = document.createElementNS(NS, 'g');
      g.setAttribute('transform',
        'translate(' + ov.offset_x + ',' + ov.offset_y + ') ' +
        'translate(' + (imgW / 2) + ',' + (imgH / 2) + ') ' +
        'rotate(' + rot + ') ' +
        'translate(' + (-imgW / 2) + ',' + (-imgH / 2) + ')');
      var img = document.createElementNS(NS, 'image');
      img.setAttribute('class', 'fp-ov-img');
      img.setAttributeNS('http://www.w3.org/1999/xlink', 'href', ov.uri);
      img.setAttribute('href', ov.uri);
      img.setAttribute('x', 0); img.setAttribute('y', 0);
      img.setAttribute('width', imgW); img.setAttribute('height', imgH);
      img.setAttribute('opacity', ov.opacity);
      img.setAttribute('preserveAspectRatio', 'none');
      g.appendChild(img);
      ovLayer.appendChild(g);
    });
  }
  function persistOverlays() {
    var out = {};
    Object.keys(overlays).forEach(function(lv) {
      out[lv] = (overlays[lv] || []).map(function(o) {
        return { id: o.id, offset_x: o.offset_x, offset_y: o.offset_y,
                 scale_x: (o.scale_x || o.scale || 1), scale_y: (o.scale_y || o.scale || 1),
                 rotation: (o.rotation || 0), opacity: o.opacity, locked: !!o.locked };
      });
    });
    sendToKernel({ kind: 'fp_overlay_save', overlays: out });
  }

  function esc(s) { var d = document.createElement('div'); d.textContent = s; return d.innerHTML; }

  // ---------- camera ----------
  // The viewBox is sized to the stage's pixel aspect at init, so fitting the
  // level's content leaves no letterbox dead space. Geometry stays in building
  // coords inside the vp group; the camera is the vp transform.
  var scale = 1, tx = 0, ty = 0;
  function apply() { vp.setAttribute('transform', 'translate(' + tx + ' ' + ty + ') scale(' + scale + ')'); }
  function vbSize() {
    var vb = svg.viewBox.baseVal;
    return { w: vb.width, h: vb.height };
  }
  function toSvg(evt) {
    var p = svg.createSVGPoint(); p.x = evt.clientX; p.y = evt.clientY;
    return p.matrixTransform(svg.getScreenCTM().inverse());
  }
  function zoomAt(factor, sx, sy) {
    var X = (sx - tx) / scale, Y = (sy - ty) / scale;
    scale = Math.max(0.05, Math.min(500, scale * factor));
    tx = sx - scale * X; ty = sy - scale * Y; apply();
  }
  function animateTo(s1, tx1, ty1, ms) {
    var s0 = scale, tx0 = tx, ty0 = ty, t0 = performance.now();
    function step(t) {
      var k = Math.min(1, (t - t0) / ms);
      var e = 1 - Math.pow(1 - k, 3);
      scale = s0 + (s1 - s0) * e; tx = tx0 + (tx1 - tx0) * e; ty = ty0 + (ty1 - ty0) * e;
      apply();
      if (k < 1) requestAnimationFrame(step);
    }
    requestAnimationFrame(step);
  }
  function focusBox(bx, by, bw, bh, frac, animate) {
    var vb = vbSize();
    var s = Math.min(vb.w / Math.max(bw, 0.01), vb.h / Math.max(bh, 0.01)) * frac;
    s = Math.max(0.05, Math.min(500, s));
    var tx1 = vb.w / 2 - s * (bx + bw / 2);
    var ty1 = vb.h / 2 - s * (by + bh / 2);
    if (animate) animateTo(s, tx1, ty1, 260);
    else { scale = s; tx = tx1; ty = ty1; apply(); }
  }
  function visibleLevelGroup() {
    var g = null;
    root.querySelectorAll('.fp-level').forEach(function(el) {
      if (el.style.display !== 'none') g = g || el;
    });
    return g;
  }
  function fitContent(animate) {
    var g = visibleLevelGroup();
    if (!g) return;
    var b;
    try { b = g.getBBox(); } catch (e) { return; }
    if (!b || !b.width || !b.height) return;
    focusBox(b.x, b.y, b.width, b.height, 0.92, !!animate);
  }

  // ---------- levels ----------
  function setLevel(lv, opts) {
    opts = opts || {};
    root.querySelectorAll('.fp-levels button').forEach(function(b) {
      b.classList.toggle('active', b.getAttribute('data-lv') === lv);
    });
    root.querySelectorAll('.fp-level').forEach(function(g) {
      g.style.display = (g.getAttribute('data-lv') === lv) ? '' : 'none';
    });
    renderOverlays(); syncOverlayCtl();
    if (opts.fit !== false) fitContent(true);
  }
  function currentLevel() {
    var b = root.querySelector('.fp-levels button.active');
    return b ? b.getAttribute('data-lv') : '';
  }
  root.querySelectorAll('.fp-levels button').forEach(function(b) {
    b.onclick = function() { setLevel(b.getAttribute('data-lv')); };
  });

  // ---------- inspector ----------
  function kv(k, v) {
    return '<div class="fp-kv"><span class="k">' + esc(k)
      + '</span><span class="v">' + esc(v || '—') + '</span></div>';
  }
  // Write one assignment back to the model (kernel) + update local state. The
  // caller is responsible for recoloring afterwards (so bulk writes recolor
  // once, not once per space).
  function writeSpaceProp(cid, name, value) {
    sendToKernel({ kind: 'fp_set_prop', cid: cid, name: name, value: value });
    var info = data[cid];
    if (info) {
      info.additional_props = info.additional_props || {};
      if (value === '') delete info.additional_props[name];
      else info.additional_props[name] = value;
    }
  }
  function recolorAfterAssign(name) {
    if (cbKey === 'additional_props' && cbProp === name) recolor(cbKey, cbProp);
    else applyColors();
  }
  // Apply an assignment to every selected space (bulk) or just one.
  function assignProp(name, value) {
    selected.forEach(function(cid) { writeSpaceProp(cid, name, value); });
    recolorAfterAssign(name);
    refreshInspect();
  }

  // ---- Space Type assignment (every selected space) ----
  // Reassign the OpenStudio Space Type. An empty value clears it. The local
  // model is mirrored so a recolor/re-render reflects the change immediately.
  function writeSpaceType(cid, value) {
    sendToKernel({ kind: 'fp_set_space_type', cid: cid, value: value });
    var info = data[cid];
    if (info) info.type = value || '(Unassigned)';
  }
  function assignSpaceType(value) {
    selected.forEach(function(cid) { writeSpaceType(cid, value); });
    if (cbKey === 'type') recolor('type', '');
    else applyColors();
    buildTypeList();   // type membership/counts changed
    refreshInspect();
  }
  function spaceTypeOptions(cur) {
    var opts = '<option value="">— none —</option>';
    (P.space_types || []).forEach(function(v) {
      if (v === '(Unassigned)') return;   // the "no type" placeholder
      opts += '<option value="' + esc(v) + '"'
        + (v === cur ? ' selected' : '') + '>' + esc(v) + '</option>';
    });
    return opts;
  }
  function bindTypeSelect() {
    inspect.querySelectorAll('.fp-type-edit').forEach(function(sel) {
      sel.addEventListener('change', function() {
        if (sel.value === '__mixed__') return;
        assignSpaceType(sel.value);
      });
    });
  }

  // ---- Outdoor Air (DesignSpecificationOutdoorAir) assignment ----
  // Reassign the OutdoorAir spec on every selected space. Empty clears it.
  function writeOutdoorAir(cid, value) {
    sendToKernel({ kind: 'fp_set_outdoor_air', cid: cid, value: value });
    var info = data[cid];
    if (info) info.outdoor_air = value || '';
  }
  function assignOutdoorAir(value) {
    selected.forEach(function(cid) { writeOutdoorAir(cid, value); });
    if (cbKey === 'outdoor_air') recolor('outdoor_air', '');
    else applyColors();
    refreshInspect();
  }
  function outdoorAirOptions(cur) {
    var opts = '<option value="">— none —</option>';
    (P.outdoor_air_specs || []).forEach(function(v) {
      opts += '<option value="' + esc(v) + '"'
        + (v === cur ? ' selected' : '') + '>' + esc(v) + '</option>';
    });
    return opts;
  }
  function bindOaSelect() {
    inspect.querySelectorAll('.fp-oa-edit').forEach(function(sel) {
      sel.addEventListener('change', function() {
        if (sel.value === '__mixed__') return;
        assignOutdoorAir(sel.value);
      });
    });
  }
  var hasOaTargets = (P.outdoor_air_specs || []).length > 0;

  // ---- Construction Set assignment ----
  // Only surfaced in the Assign panel while "Color by" is Construction Set.
  function writeConstructionSet(cid, value) {
    sendToKernel({ kind: 'fp_set_construction_set', cid: cid, value: value });
    var info = data[cid];
    if (info) info.construction_set = value || '';
  }
  function assignConstructionSet(value) {
    selected.forEach(function(cid) { writeConstructionSet(cid, value); });
    if (cbKey === 'construction_set') recolor('construction_set', '');
    else applyColors();
    refreshInspect();
  }
  function constructionSetOptions(cur) {
    var opts = '<option value="">— none —</option>';
    (P.construction_sets || []).forEach(function(v) {
      opts += '<option value="' + esc(v) + '"'
        + (v === cur ? ' selected' : '') + '>' + esc(v) + '</option>';
    });
    return opts;
  }
  function bindCsSelect() {
    inspect.querySelectorAll('.fp-cs-edit').forEach(function(sel) {
      sel.addEventListener('change', function() {
        if (sel.value === '__mixed__') return;
        assignConstructionSet(sel.value);
      });
    });
  }
  var hasCsTargets = (P.construction_sets || []).length > 0;

  function optionsFor(name, cur) {
    var opts = '<option value="">— none —</option>';
    editableProps[name].forEach(function(v) {
      opts += '<option value="' + esc(v) + '"'
        + (v === cur ? ' selected' : '') + '>' + esc(v) + '</option>';
    });
    return opts;
  }
  function bindEditSelects() {
    inspect.querySelectorAll('.fp-prop-edit').forEach(function(sel) {
      sel.addEventListener('change', function() {
        if (sel.value === '__mixed__') return;
        assignProp(sel.getAttribute('data-name'), sel.value);
      });
    });
  }

  // Refresh the right-hand inspector to match the current selection: a
  // placeholder when empty, full details for a single space, or a bulk-assign
  // panel when several are selected.
  function refreshInspect() {
    hlSurf = null;   // selection changed — drop any per-surface emphasis
    if (selected.size === 0) {
      inspect.innerHTML = '<span class="muted">Select a space in the list or '
        + 'plan to inspect it. Ctrl-click to add more; Shift-click (or '
        + '“Select filtered”) to grab everything in the list.</span>';
      return;
    }
    if (selected.size === 1) {
      var only = primaryCid && selected.has(primaryCid)
        ? primaryCid : selected.values().next().value;
      showInspect(data[only]);
    } else {
      showBulkInspect();
    }
  }

  function showInspect(info) {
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
    var ap = info.additional_props || {};
    var editKeys = Object.keys(editableProps);
    var editSet = {};
    editKeys.forEach(function(k) { editSet[k] = true; });
    // Read-only additional properties first; editable ones are dropdowns below.
    Object.keys(ap).sort().forEach(function(k) { if (!editSet[k]) h += kv(k, ap[k]); });
    // Assign section: Space Type (always) plus any editable additional props.
    h += '<div class="fp-edit-head">Assign</div>';
    var curType = (info.type && info.type !== '(Unassigned)') ? info.type : '';
    h += '<div class="fp-kv fp-kv-edit"><span class="k">Space Type</span>'
      + '<select class="fp-type-edit">' + spaceTypeOptions(curType) + '</select></div>';
    if (hasOaTargets) {
      h += '<div class="fp-kv fp-kv-edit"><span class="k">Outdoor Air</span>'
        + '<select class="fp-oa-edit">' + outdoorAirOptions(info.outdoor_air || '')
        + '</select></div>';
    }
    // Construction Set is only assignable while coloring by it.
    if (hasCsTargets && cbKey === 'construction_set') {
      h += '<div class="fp-kv fp-kv-edit"><span class="k">Construction Set</span>'
        + '<select class="fp-cs-edit">'
        + constructionSetOptions(info.construction_set || '') + '</select></div>';
    }
    editKeys.sort().forEach(function(name) {
      var cur = (ap[name] != null) ? String(ap[name]) : '';
      h += '<div class="fp-kv fp-kv-edit"><span class="k">' + esc(name)
        + '</span><select class="fp-prop-edit" data-name="' + esc(name)
        + '">' + optionsFor(name, cur) + '</select></div>';
    });
    if (showSurfaces) h += surfaceTreeHtml(info.cid);
    inspect.innerHTML = h;
    bindEditSelects();
    bindTypeSelect();
    bindOaSelect();
    bindCsSelect();
    bindSurfaceTree();
  }

  // Build the Surface → SubSurface tree for one space from the 3D payload
  // (which carries surface/sub-surface names). Each row maps back to its
  // geometry by index so a click can light it up in 3D.
  function surfaceTreeHtml(cid) {
    var surfs = (P.threed && P.threed.spaces && P.threed.spaces[cid]) || [];
    if (!surfs.length) return '';
    var h = '<div class="fp-edit-head">Surfaces</div><div class="fp-surftree">';
    surfs.forEach(function(surf, si) {
      var col = SURF_SWATCH[surf.t] || '#bcc4d0';
      var meta = surf.t + (surf.bc ? ', ' + surf.bc : '');
      h += '<div class="fp-surf-row" data-cid="' + esc(cid) + '" data-si="' + si
        + '"><span class="fp-surf-dot" style="background:' + col + '"></span>'
        + '<span class="fp-surf-name">' + esc(surf.n || surf.t) + '</span>'
        + '<span class="fp-surf-meta">' + esc(meta) + '</span></div>';
      (surf.s || []).forEach(function(ss, ssi) {
        var scol = SUB_SWATCH[ss.t] || '#7dcdee';
        h += '<div class="fp-surf-row fp-surf-sub" data-cid="' + esc(cid)
          + '" data-si="' + si + '" data-ssi="' + ssi + '">'
          + '<span class="fp-surf-dot" style="background:' + scol + '"></span>'
          + '<span class="fp-surf-name">' + esc(ss.n || ss.t) + '</span>'
          + '<span class="fp-surf-meta">' + esc(ss.t) + '</span></div>';
      });
    });
    return h + '</div>';
  }

  function bindSurfaceTree() {
    inspect.querySelectorAll('.fp-surf-row').forEach(function(rw) {
      rw.onclick = function() {
        inspect.querySelectorAll('.fp-surf-row.active').forEach(function(o) {
          o.classList.remove('active');
        });
        rw.classList.add('active');
        var ssi = rw.getAttribute('data-ssi');
        hlSurf = {
          cid: rw.getAttribute('data-cid'),
          si: parseInt(rw.getAttribute('data-si'), 10),
          ssi: ssi != null ? parseInt(ssi, 10) : null,
        };
        // Surfaces only read in 3D — switch there if we're on the 2D tab.
        var tab3 = root.querySelector('.fp-view-tab[data-view="3d"]');
        if (tab3 && !tab3.classList.contains('active')) tab3.click();
        else update3d();
      };
    });
  }

  function showBulkInspect() {
    var cids = Array.from(selected);
    var totalArea = 0;
    cids.forEach(function(c) { var i = data[c]; if (i) totalArea += i.area; });
    var h = '<h4>' + cids.length + ' spaces selected</h4>'
      + kv('Total Floor Area', totalArea.toFixed(1) + ' m² · '
          + (totalArea * 10.7639).toFixed(0) + ' ft²');
    var editKeys = Object.keys(editableProps);
    h += '<div class="fp-edit-head">Bulk assign</div>';
    // Space Type: shared value if every selected space agrees, else "mixed".
    var seenType = {};
    cids.forEach(function(c) {
      var i = data[c];
      var t = (i && i.type && i.type !== '(Unassigned)') ? i.type : '';
      seenType[t] = true;
    });
    var tvals = Object.keys(seenType);
    var tcur = tvals.length === 1 ? tvals[0] : '__mixed__';
    var topts = (tcur === '__mixed__')
      ? '<option value="__mixed__" selected>— mixed —</option>'
        + spaceTypeOptions('__mixed__')
      : spaceTypeOptions(tcur);
    h += '<div class="fp-kv fp-kv-edit"><span class="k">Space Type</span>'
      + '<select class="fp-type-edit">' + topts + '</select></div>';
    if (hasOaTargets) {
      // Outdoor Air: shared value if every selected space agrees, else "mixed".
      var seenOa = {};
      cids.forEach(function(c) {
        var i = data[c];
        seenOa[(i && i.outdoor_air) ? i.outdoor_air : ''] = true;
      });
      var ovals = Object.keys(seenOa);
      var ocur = ovals.length === 1 ? ovals[0] : '__mixed__';
      var oopts = (ocur === '__mixed__')
        ? '<option value="__mixed__" selected>— mixed —</option>'
          + outdoorAirOptions('__mixed__')
        : outdoorAirOptions(ocur);
      h += '<div class="fp-kv fp-kv-edit"><span class="k">Outdoor Air</span>'
        + '<select class="fp-oa-edit">' + oopts + '</select></div>';
    }
    // Construction Set is only assignable while coloring by it.
    if (hasCsTargets && cbKey === 'construction_set') {
      var seenCs = {};
      cids.forEach(function(c) {
        var i = data[c];
        seenCs[(i && i.construction_set) ? i.construction_set : ''] = true;
      });
      var cvals = Object.keys(seenCs);
      var ccur = cvals.length === 1 ? cvals[0] : '__mixed__';
      var copts = (ccur === '__mixed__')
        ? '<option value="__mixed__" selected>— mixed —</option>'
          + constructionSetOptions('__mixed__')
        : constructionSetOptions(ccur);
      h += '<div class="fp-kv fp-kv-edit"><span class="k">Construction Set</span>'
        + '<select class="fp-cs-edit">' + copts + '</select></div>';
    }
    if (editKeys.length) {
      editKeys.sort().forEach(function(name) {
        // Show the shared value if every selected space agrees, else “mixed”.
        var seen = {};
        cids.forEach(function(c) {
          var ap = (data[c] || {}).additional_props || {};
          seen[ap[name] != null ? String(ap[name]) : ''] = true;
        });
        var vals = Object.keys(seen);
        var cur = vals.length === 1 ? vals[0] : '__mixed__';
        var opts = (cur === '__mixed__')
          ? '<option value="__mixed__" selected>— mixed —</option>'
            + optionsFor(name, '__mixed__')
          : optionsFor(name, cur);
        h += '<div class="fp-kv fp-kv-edit"><span class="k">' + esc(name)
          + '</span><select class="fp-prop-edit" data-name="' + esc(name)
          + '">' + opts + '</select></div>';
      });
    }
    h += '<div class="fp-edit-head">Spaces</div><div class="fp-sel-list">';
    cids.slice(0, 60).forEach(function(c) {
      var i = data[c];
      if (i) h += '<div class="fp-sel-item" title="' + esc(i.name) + '">'
        + esc(i.name) + '</div>';
    });
    if (cids.length > 60)
      h += '<div class="fp-sel-item muted">+' + (cids.length - 60) + ' more…</div>';
    h += '</div>';
    inspect.innerHTML = h;
    bindEditSelects();
    bindTypeSelect();
    bindOaSelect();
    bindCsSelect();
  }

  // ---------- selection (two-way) ----------
  // Paint .sel on every selected space (plan polygons + list rows), clearing
  // any that are no longer selected, and update the selected-count chip.
  function paintSel() {
    root.querySelectorAll('.sp.sel').forEach(function(el) {
      if (!selected.has(el.getAttribute('data-cid'))) el.classList.remove('sel');
    });
    listEl.querySelectorAll('.fp-row.sel').forEach(function(el) {
      if (!selected.has(el.getAttribute('data-cid'))) el.classList.remove('sel');
    });
    selected.forEach(function(cid) {
      root.querySelectorAll('.sp[data-cid="' + cid + '"]').forEach(function(el) { el.classList.add('sel'); });
      var row = listEl.querySelector('.fp-row[data-cid="' + cid + '"]');
      if (row) row.classList.add('sel');
    });
    // A type row reads as selected only when every one of its spaces is.
    if (typeListEl) {
      typeListEl.querySelectorAll('.fp-trow').forEach(function(row) {
        var cids = cidsOfType(row.getAttribute('data-type'));
        var all = cids.length > 0 && cids.every(function(c) { return selected.has(c); });
        row.classList.toggle('sel', all);
      });
    }
    var count = root.querySelector('.fp-selcount');
    if (count) count.textContent = selected.size ? (selected.size + ' selected') : '';
    update3d();   // keep the 3D view's highlighted spaces in sync
  }

  function focusOnCid(cid) {
    var polys = root.querySelectorAll('.sp[data-cid="' + cid + '"]');
    if (!polys.length) return;
    var bx = Infinity, by = Infinity, bX = -Infinity, bY = -Infinity;
    polys.forEach(function(el) {
      var b = el.getBBox();
      bx = Math.min(bx, b.x); by = Math.min(by, b.y);
      bX = Math.max(bX, b.x + b.width); bY = Math.max(bY, b.y + b.height);
    });
    focusBox(bx, by, bX - bx, bY - by, 0.30, true);
  }

  // Select everything currently listed (matching the search filter) — the bulk
  // path for "assign all of these at once". In Space Types mode each visible
  // type row contributes all of its spaces.
  function selectAllFiltered() {
    selected.clear();
    if (listMode === 'type' && typeListEl) {
      typeListEl.querySelectorAll('.fp-trow').forEach(function(row) {
        if (!row.classList.contains('hide'))
          cidsOfType(row.getAttribute('data-type')).forEach(function(c) { selected.add(c); });
      });
    } else {
      listEl.querySelectorAll('.fp-row').forEach(function(row) {
        if (!row.classList.contains('hide')) selected.add(row.getAttribute('data-cid'));
      });
    }
    primaryCid = null;
    paintSel();
    refreshInspect();
  }

  // opts: additive (Ctrl/Cmd — toggle one), range (Shift — select all
  // filtered), scrollList, focus (zoom the plan to the space).
  function select(cid, opts) {
    opts = opts || {};
    var info = data[cid];
    if (!info) return;
    if (opts.range) { selectAllFiltered(); primaryCid = cid; return; }
    if (opts.additive) {
      if (selected.has(cid)) { selected.delete(cid); if (primaryCid === cid) primaryCid = null; }
      else { selected.add(cid); primaryCid = cid; }
    } else {
      selected.clear();
      selected.add(cid);
      primaryCid = cid;
      if (info.level !== currentLevel()) setLevel(info.level, { fit: false });
    }
    paintSel();
    refreshInspect();
    if (opts.scrollList) {
      var row = listEl.querySelector('.fp-row[data-cid="' + cid + '"]');
      if (row) row.scrollIntoView({ block: 'nearest' });
    }
    if (opts.focus && !opts.additive) focusOnCid(cid);
  }

  root.querySelectorAll('.sp').forEach(function(el) {
    var cid = el.getAttribute('data-cid');
    el.addEventListener('click', function(e) {
      e.stopPropagation();
      select(cid, { scrollList: true, additive: e.ctrlKey || e.metaKey, range: e.shiftKey });
    });
    var info = data[cid];
    var t = document.createElementNS('http://www.w3.org/2000/svg', 'title');
    t.textContent = info.name + '  ·  ' + info.area.toFixed(1) + ' m²';
    el.appendChild(t);
  });

  listEl.querySelectorAll('.fp-row').forEach(function(row) {
    row.addEventListener('click', function(e) {
      var mod = e.ctrlKey || e.metaKey || e.shiftKey;
      select(row.getAttribute('data-cid'),
        { focus: !mod, additive: e.ctrlKey || e.metaKey, range: e.shiftKey });
    });
  });
  listEl.querySelectorAll('.fp-lvl-head').forEach(function(h) {
    h.addEventListener('click', function() { setLevel(h.getAttribute('data-lv')); });
  });

  // ---------- Space Types list mode ----------
  // The left list can switch from individual spaces to one row per space type;
  // clicking a type row selects all of its spaces (across every level). Built
  // from the live `data`, so it reflects any Space Type reassignments.
  function cidsOfType(t) {
    var out = [];
    Object.keys(data).forEach(function(cid) {
      if ((data[cid].type || '(Unassigned)') === t) out.push(cid);
    });
    return out;
  }
  function selectSpacesOfType(t, opts) {
    opts = opts || {};
    if (!opts.additive) selected.clear();
    cidsOfType(t).forEach(function(cid) { selected.add(cid); });
    primaryCid = null;
    paintSel();
    refreshInspect();
  }
  function applyTypeFilter() {
    if (!typeListEl) return;
    var q = (root.querySelector('.fp-search').value || '').trim().toLowerCase();
    typeListEl.querySelectorAll('.fp-trow').forEach(function(row) {
      var t = row.getAttribute('data-type').toLowerCase();
      row.classList.toggle('hide', !!q && t.indexOf(q) < 0);
    });
  }
  function buildTypeList() {
    if (!typeListEl) return;
    var counts = {};
    Object.keys(data).forEach(function(cid) {
      var t = data[cid].type || '(Unassigned)';
      counts[t] = (counts[t] || 0) + 1;
    });
    var cm = buildColorMap('type', '');
    var types = Object.keys(counts).sort(function(a, b) {
      if (a === '(Unassigned)') return 1;
      if (b === '(Unassigned)') return -1;
      return a.localeCompare(b, undefined, { numeric: true });
    });
    var body = '';
    types.forEach(function(t) {
      var n = counts[t];
      body += '<div class="fp-trow" data-type="' + esc(t) + '">'
        + '<span class="sw" style="background:' + (cm[t] || NONE_COLOR) + '"></span>'
        + '<span class="meta"><span class="nm" title="' + esc(t) + '">' + esc(t)
        + '</span><span class="sub">' + n + ' space' + (n !== 1 ? 's' : '')
        + '</span></span></div>';
    });
    typeListEl.innerHTML = body
      || '<div class="fp-noresults" style="display:block">No space types.</div>';
    typeListEl.querySelectorAll('.fp-trow').forEach(function(row) {
      row.addEventListener('click', function(e) {
        selectSpacesOfType(row.getAttribute('data-type'),
          { additive: e.ctrlKey || e.metaKey || e.shiftKey });
      });
    });
    applyTypeFilter();
    paintSel();
  }
  root.querySelectorAll('.fp-lm-btn').forEach(function(b) {
    b.addEventListener('click', function() {
      listMode = b.getAttribute('data-lm');
      root.querySelectorAll('.fp-lm-btn').forEach(function(x) {
        x.classList.toggle('active', x === b);
      });
      listEl.style.display = (listMode === 'space') ? '' : 'none';
      if (typeListEl) typeListEl.style.display = (listMode === 'type') ? '' : 'none';
      if (listMode === 'type') buildTypeList();
      syncSelAllLabel();
    });
  });

  // ---------- color by ----------
  function getVal(info, key, prop) {
    if (key === 'type') return info.type || '(None)';
    if (key === 'zone') return info.zone || '(None)';
    if (key === 'heating_plant') return info.heating_plant || '(None)';
    if (key === 'cooling_plant') return info.cooling_plant || '(None)';
    if (key === 'construction_set') return info.construction_set || '(None)';
    if (key === 'outdoor_air') return info.outdoor_air || '(None)';
    if (key === 'additional_props') {
      var ap = info.additional_props || {};
      return ap[prop] || '(None)';
    }
    return '(None)';
  }
  function buildColorMap(key, prop) {
    var vals = [];
    Object.keys(data).forEach(function(cid) {
      var v = getVal(data[cid], key, prop);
      if (vals.indexOf(v) < 0) vals.push(v);
    });
    vals.sort(function(a, b) {
      if (a === '(None)') return 1;
      if (b === '(None)') return -1;
      return a.localeCompare(b, undefined, { numeric: true });
    });
    var cm = {}; var pi = 0;
    vals.forEach(function(v) {
      cm[v] = (v === '(None)') ? NONE_COLOR : PALETTE[pi++ % PALETTE.length];
    });
    return cm;
  }
  function applyColors() {
    root.querySelectorAll('.sp').forEach(function(el) {
      var v = getVal(data[el.getAttribute('data-cid')], cbKey, cbProp);
      el.style.fill = colorMap[v] || NONE_COLOR;
      el.classList.toggle('off', !!hiddenVals[v]);
    });
    listEl.querySelectorAll('.fp-row').forEach(function(row) {
      var v = getVal(data[row.getAttribute('data-cid')], cbKey, cbProp);
      row.querySelector('.sw').style.background = colorMap[v] || NONE_COLOR;
    });
  }
  function legendLabel(key, prop) {
    if (key === 'type') return 'Space Types';
    if (key === 'zone') return 'Thermal Zones';
    if (key === 'heating_plant') return 'Heating Plants';
    if (key === 'cooling_plant') return 'Cooling Plants';
    if (key === 'construction_set') return 'Construction Sets';
    if (key === 'outdoor_air') return 'Outdoor Air';
    if (key === 'additional_props') return prop || 'Property';
    return 'Legend';
  }
  function buildLegend() {
    hiddenVals = {};
    legendTitle.textContent = legendLabel(cbKey, cbProp);
    var body = '';
    Object.keys(colorMap).forEach(function(v) {
      body += '<div class="lg-item" data-val="' + esc(v) + '">'
        + '<span class="sw" style="background:' + colorMap[v] + '"></span>'
        + '<span class="nm" title="' + esc(v) + '">' + esc(v) + '</span></div>';
    });
    legendBody.innerHTML = body;
    legendBody.querySelectorAll('.lg-item').forEach(function(item) {
      item.onclick = function() {
        var v = item.getAttribute('data-val');
        hiddenVals[v] = item.classList.toggle('off');
        applyColors();
      };
    });
  }
  function recolor(key, prop) {
    cbKey = key; cbProp = prop || '';
    colorMap = buildColorMap(cbKey, cbProp);
    buildLegend();
    applyColors();
  }

  var cbSelect = root.querySelector('.fp-cb-select');
  var propSelect = root.querySelector('.fp-prop-select');
  (meta.additional_prop_names || []).forEach(function(p) {
    var opt = document.createElement('option');
    opt.value = p; opt.textContent = p;
    propSelect.appendChild(opt);
  });
  cbSelect.addEventListener('change', function() {
    var key = cbSelect.value;
    var isProp = key === 'additional_props';
    propSelect.style.display = isProp ? '' : 'none';
    recolor(key, isProp ? propSelect.value : '');
    refreshInspect();   // show/hide the Construction Set assign dropdown
  });
  propSelect.addEventListener('change', function() {
    recolor('additional_props', propSelect.value);
    refreshInspect();
  });

  // ---------- search ----------
  var search = root.querySelector('.fp-search');
  var noRes = root.querySelector('.fp-noresults');
  var selAllBtn = root.querySelector('.fp-selall');
  function filteredCount() {
    var n = 0;
    var sel = (listMode === 'type' && typeListEl)
      ? typeListEl.querySelectorAll('.fp-trow')
      : listEl.querySelectorAll('.fp-row');
    sel.forEach(function(row) { if (!row.classList.contains('hide')) n++; });
    return n;
  }
  function syncSelAllLabel() {
    if (selAllBtn) selAllBtn.textContent = 'Select filtered (' + filteredCount() + ')';
  }
  search.addEventListener('input', function() {
    var q = search.value.trim().toLowerCase();
    var hits = 0;
    listEl.querySelectorAll('.fp-row').forEach(function(row) {
      var info = data[row.getAttribute('data-cid')];
      var hay = (info.name + ' ' + (info.type || '') + ' ' + (info.zone || '')).toLowerCase();
      var hit = !q || hay.indexOf(q) >= 0;
      row.classList.toggle('hide', !hit);
      if (hit) hits++;
    });
    // Hide level headers whose rows are all filtered out.
    listEl.querySelectorAll('.fp-lvl-head').forEach(function(h) {
      var lv = h.getAttribute('data-lv');
      var any = listEl.querySelector('.fp-row[data-lv="' + (window.CSS && CSS.escape ? CSS.escape(lv) : lv) + '"]:not(.hide)');
      h.style.display = any ? '' : 'none';
    });
    if (noRes) noRes.style.display = (q && !hits) ? 'block' : 'none';
    root.querySelectorAll('.sp').forEach(function(el) {
      var info = data[el.getAttribute('data-cid')];
      var hay = (info.name + ' ' + (info.type || '') + ' ' + (info.zone || '')).toLowerCase();
      el.classList.toggle('dim', !!q && hay.indexOf(q) < 0);
    });
    applyTypeFilter();   // keep the Space Types list filtered too
    syncSelAllLabel();
  });

  // ---------- bulk select buttons ----------
  function clearSelection() {
    selected.clear(); primaryCid = null; paintSel(); refreshInspect();
  }
  // Select every space on the level currently shown in the plan, ignoring the
  // search filter — the quick way to grab a whole floor.
  function selectAllOnLevel() {
    var lv = currentLevel();
    selected.clear();
    Object.keys(data).forEach(function(cid) {
      if (data[cid].level === lv) selected.add(cid);
    });
    primaryCid = null;
    paintSel();
    refreshInspect();
  }
  var selFloorBtn = root.querySelector('.fp-selfloor');
  if (selFloorBtn) selFloorBtn.addEventListener('click', selectAllOnLevel);
  if (selAllBtn) selAllBtn.addEventListener('click', selectAllFiltered);
  var selClearBtn = root.querySelector('.fp-selclear');
  if (selClearBtn) selClearBtn.addEventListener('click', clearSelection);
  // Esc clears the current selection. Ignored while typing in a field (there
  // Esc just blurs/clears the input) and when nothing is selected, so it never
  // swallows Esc from another widget.
  window.addEventListener('keydown', function(e) {
    if (e.key !== 'Escape' || !selected.size) return;
    var t = e.target, tag = t && t.tagName;
    if (tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA') return;
    clearSelection();
    e.preventDefault();
  });
  syncSelAllLabel();

  // ---------- labels ----------
  var lblChk = root.querySelector('.fp-labels');
  lblChk.addEventListener('change', function() {
    root.querySelectorAll('.sp-lbl').forEach(function(t) {
      t.classList.toggle('hidden', !lblChk.checked);
    });
  });

  // ---------- space fill opacity ----------
  // Drives the --sp-fill CSS variable so the whole stage dims at once; selected
  // spaces dim with it too but keep their bold outline + glow, so they stay
  // readable over a PDF sheet.
  var fillSlider = root.querySelector('.fp-sp-fill');
  if (fillSlider) {
    var applyFill = function() {
      root.style.setProperty('--sp-fill', (fillSlider.value / 100).toFixed(2));
    };
    fillSlider.addEventListener('input', applyFill);
    applyFill();
  }

  // ---------- overlay show/hide + expander ----------
  var ovShow = root.querySelector('.fp-ov-show');
  function applyOverlayVisible() {
    if (ovLayer) ovLayer.style.display = (ovShow && ovShow.checked) ? '' : 'none';
  }
  if (ovShow) ovShow.addEventListener('change', applyOverlayVisible);
  var ovHead = root.querySelector('.fp-ov-head');
  if (ovHead) ovHead.addEventListener('click', function() {
    root.querySelector('.fp-ov-sec').classList.toggle('fp-collapsed');
  });

  // ---------- pan / zoom ----------
  svg.addEventListener('wheel', function(e) {
    e.preventDefault();
    var p = toSvg(e);
    zoomAt(e.deltaY < 0 ? 1.15 : 1 / 1.15, p.x, p.y);
  }, { passive: false });
  var drag = null, ovDrag = null;
  // True when a sheet is selected and unlocked — left-drag then moves the
  // overlay (to align it to the plan) instead of panning, matching epout's
  // lighting take-off.
  function overlayEditable() {
    var ov = selectedOv();
    return (ov && !ov.locked) ? ov : null;
  }
  svg.addEventListener('mousedown', function(e) {
    var ov = (e.button === 0) ? overlayEditable() : null;
    if (ov) {
      ovDrag = { x: e.clientX, y: e.clientY, ox: ov.offset_x || 0, oy: ov.offset_y || 0 };
      svg.classList.add('grabbing');
      e.preventDefault();
      return;                         // don't pan while dragging the overlay
    }
    drag = { x: e.clientX, y: e.clientY, tx: tx, ty: ty };
    svg.classList.add('grabbing');
  });
  window.addEventListener('mousemove', function(e) {
    var m = svg.getScreenCTM();
    if (ovDrag) {
      var ov = selectedOv();
      if (!ov) { ovDrag = null; return; }
      // Geometry lives inside the camera group (vp), so screen→building scale
      // is the CTM scale times the camera zoom.
      ov.offset_x = ovDrag.ox + (e.clientX - ovDrag.x) / (m.a * scale);
      ov.offset_y = ovDrag.oy + (e.clientY - ovDrag.y) / (m.d * scale);
      renderOverlays();
      return;
    }
    if (!drag) return;
    tx = drag.tx + (e.clientX - drag.x) / m.a;
    ty = drag.ty + (e.clientY - drag.y) / m.d;
    apply();
  });
  window.addEventListener('mouseup', function() {
    if (ovDrag) { ovDrag = null; svg.classList.remove('grabbing'); persistOverlays(); return; }
    drag = null; svg.classList.remove('grabbing');
  });
  root.querySelector('[data-z="in"]').onclick = function() { var v = vbSize(); zoomAt(1.25, v.w / 2, v.h / 2); };
  root.querySelector('[data-z="out"]').onclick = function() { var v = vbSize(); zoomAt(1 / 1.25, v.w / 2, v.h / 2); };
  root.querySelector('[data-z="fit"]').onclick = function() { fitContent(true); };

  // ---------- overlay controls ----------
  function renderOverlayList() {
    var box = root.querySelector('.fp-ov-list');
    var list = curOvList();
    box.innerHTML = '';
    list.forEach(function(ov) {
      var item = document.createElement('div');
      item.className = 'fp-ov-item' + (ov.id === selectedOverlayId ? ' sel' : '');
      item.innerHTML =
        '<span class="nm" title="' + esc(ov.filename || 'sheet') + '">' + esc(ov.filename || 'sheet') + '</span>'
        + '<span class="pg">p' + ((ov.page_index || 0) + 1) + '</span>'
        + '<span class="lk">' + (ov.locked ? '🔒' : '✎') + '</span>'
        + '<button class="rm" title="Remove this sheet">✕</button>';
      item.addEventListener('click', function(e) {
        if (e.target.classList.contains('rm')) {
          sendToKernel({ kind: 'fp_overlay_remove', level: currentLevel(), overlay_id: ov.id });
          return;
        }
        selectedOverlayId = ov.id; syncOverlayCtl();
      });
      box.appendChild(item);
    });
  }
  function syncOverlayCtl() {
    var list = curOvList();
    if (!list.some(function(o) { return o.id === selectedOverlayId; }))
      selectedOverlayId = list.length ? list[0].id : null;
    var lvLabel = root.querySelector('.fp-ov-level');
    if (lvLabel) lvLabel.textContent = currentLevel() ? ('· ' + currentLevel()) : '';
    var status = root.querySelector('.fp-ov-status');
    if (status) {
      if (list.length) { status.textContent = list.length + ' sheet' + (list.length > 1 ? 's' : '') + ' on this level.'; status.classList.add('loaded'); }
      else { status.textContent = 'No overlay for this level.'; status.classList.remove('loaded'); }
    }
    // Only show the toolbar Overlay toggle when this level has a sheet to toggle.
    var ovSwitch = root.querySelector('.fp-ov-switch');
    if (ovSwitch) ovSwitch.style.display = list.length ? '' : 'none';
    applyOverlayVisible();
    renderOverlayList();
    var align = root.querySelector('.fp-ov-align');
    var ov = selectedOv();
    if (!ov) { align.style.display = 'none'; svg.style.cursor = ''; return; }
    align.style.display = '';
    var editing = !ov.locked;
    // Unlocked → drag the sheet to align it (cursor hints it's movable).
    svg.style.cursor = editing ? 'move' : '';
    var lockBtn = root.querySelector('.fp-ov-lock');
    lockBtn.textContent = editing ? '✎ Editing' : '🔒 Locked';
    lockBtn.classList.toggle('editing', editing);
    root.querySelector('.fp-ov-lockstate').textContent = editing ? 'drag to move · click to lock' : 'click to edit';
    root.querySelector('.fp-ov-edit').style.display = editing ? '' : 'none';
    var sx = ov.scale_x || ov.scale || 1, sy = ov.scale_y || ov.scale || 1;
    root.querySelector('.fp-ov-opacity').value = Math.round(ov.opacity * 100);
    root.querySelector('.fp-ov-scalex').value = Math.round(sx * 100);
    root.querySelector('.fp-ov-scaley').value = Math.round(sy * 100);
    root.querySelector('.fp-ov-opval').textContent = Math.round(ov.opacity * 100) + '%';
    root.querySelector('.fp-ov-wval').textContent = Math.round(sx * 100) + '%';
    root.querySelector('.fp-ov-hval').textContent = Math.round(sy * 100) + '%';
    root.querySelector('.fp-ov-pagenum').value = (ov.page_index || 0) + 1;
    var ct = root.querySelector('.fp-ov-pagect');
    if (ct) ct.textContent = ov.page_count ? ('of ' + ov.page_count) : '';
  }
  root.querySelector('.fp-ov-lock').addEventListener('click', function() {
    var ov = selectedOv(); if (!ov) return;
    ov.locked = !ov.locked; syncOverlayCtl(); persistOverlays();
  });
  root.querySelector('.fp-ov-opacity').addEventListener('input', function(e) {
    var ov = selectedOv(); if (!ov) return; ov.opacity = e.target.value / 100;
    root.querySelector('.fp-ov-opval').textContent = e.target.value + '%';
    renderOverlays();
  });
  root.querySelector('.fp-ov-opacity').addEventListener('change', persistOverlays);
  root.querySelector('.fp-ov-scalex').addEventListener('input', function(e) {
    var ov = selectedOv(); if (!ov) return; ov.scale_x = e.target.value / 100;
    root.querySelector('.fp-ov-wval').textContent = e.target.value + '%';
    renderOverlays();
  });
  root.querySelector('.fp-ov-scalex').addEventListener('change', persistOverlays);
  root.querySelector('.fp-ov-scaley').addEventListener('input', function(e) {
    var ov = selectedOv(); if (!ov) return; ov.scale_y = e.target.value / 100;
    root.querySelector('.fp-ov-hval').textContent = e.target.value + '%';
    renderOverlays();
  });
  root.querySelector('.fp-ov-scaley').addEventListener('change', persistOverlays);
  root.querySelectorAll('.fp-ov-rotate button').forEach(function(b) {
    b.addEventListener('click', function() {
      var ov = selectedOv(); if (!ov) return;
      var deg = parseFloat(b.getAttribute('data-rot'));
      ov.rotation = (deg === 0) ? 0 : (ov.rotation || 0) + deg;
      renderOverlays(); persistOverlays();
    });
  });
  root.querySelectorAll('.fp-ov-nudge button').forEach(function(b) {
    b.addEventListener('click', function() {
      var ov = selectedOv(); if (!ov) return;
      var step = Math.max(W, H) * 0.01;
      var n = b.getAttribute('data-n');
      if (n === 'left') ov.offset_x -= step; if (n === 'right') ov.offset_x += step;
      if (n === 'up') ov.offset_y -= step; if (n === 'down') ov.offset_y += step;
      renderOverlays(); persistOverlays();
    });
  });
  function setOverlayPage(page) {
    var ov = selectedOv(); if (!ov) return;
    page = Math.max(1, page | 0);
    sendToKernel({ kind: 'fp_overlay_page', level: currentLevel(), overlay_id: ov.id, page: page });
  }
  root.querySelectorAll('.fp-ov-pagebar button').forEach(function(b) {
    b.addEventListener('click', function() {
      var ov = selectedOv(); if (!ov) return;
      var cur = (ov.page_index || 0) + 1;
      setOverlayPage(b.getAttribute('data-pg') === 'next' ? cur + 1 : cur - 1);
    });
  });
  root.querySelector('.fp-ov-pagenum').addEventListener('change', function(e) {
    setOverlayPage(parseInt(e.target.value, 10) || 1);
  });
  var fileInput = root.querySelector('.fp-ov-file');
  root.querySelector('.fp-ov-add').addEventListener('click', function() {
    if (!currentLevel()) return;
    fileInput.click();
  });
  fileInput.addEventListener('change', function() {
    var file = fileInput.files && fileInput.files[0];
    if (!file) return;
    if (file.type !== 'application/pdf' && !/\.pdf$/i.test(file.name)) { fileInput.value = ''; return; }
    var page = parseInt(root.querySelector('.fp-ov-page-in').value, 10) || 1;
    var status = root.querySelector('.fp-ov-status');
    if (status) status.textContent = 'Uploading ' + file.name + '…';
    var reader = new FileReader();
    reader.onload = function() {
      sendToKernel({ kind: 'fp_overlay', level: currentLevel(), filename: file.name, page: page, data_b64: String(reader.result) });
      fileInput.value = '';
    };
    reader.readAsDataURL(file);
  });
  function upsertOverlay(level, entry) {
    if (!overlays[level]) overlays[level] = [];
    var list = overlays[level], found = false;
    for (var i = 0; i < list.length; i++) { if (list[i].id === entry.id) { list[i] = entry; found = true; break; } }
    if (!found) list.push(entry);
  }
  model.on('msg:custom', function(msg) {
    if (!msg) return;
    if (msg.kind === 'overlay' || msg.kind === 'overlay_update') {
      upsertOverlay(msg.level, {
        id: msg.id, filename: msg.filename, uri: msg.uri,
        page_index: msg.page_index, page_count: msg.page_count,
        offset_x: msg.offset_x, offset_y: msg.offset_y,
        scale_x: msg.scale_x, scale_y: msg.scale_y, rotation: msg.rotation,
        opacity: msg.opacity, locked: !!msg.locked
      });
      if (msg.kind === 'overlay') selectedOverlayId = msg.id;
      if (msg.level === currentLevel()) { renderOverlays(); syncOverlayCtl(); }
    } else if (msg.kind === 'overlay_removed') {
      if (overlays[msg.level]) overlays[msg.level] = overlays[msg.level].filter(function(o) { return o.id !== msg.overlay_id; });
      if (msg.level === currentLevel()) { renderOverlays(); syncOverlayCtl(); }
    } else if (msg.kind === 'overlay_error') {
      var st = root.querySelector('.fp-ov-status'); if (st) st.textContent = msg.error || 'Overlay failed';
    }
  });

  // ======== 3D VIEW ========
  var data3d = P.threed || null;
  if (data3d && data3d.spaces && Object.keys(data3d.spaces).length) {
    var NS3 = 'http://www.w3.org/2000/svg';
    var svg3 = root.querySelector('svg.fp-3d-svg');
    var W3 = 860, H3 = 540;
    svg3.setAttribute('viewBox', '0 0 ' + W3 + ' ' + H3);

    var az3 = -1.05, el3 = 0.42, zoom3 = 1, panX3 = 0, panY3 = 0;
    var mode3 = 'wire';  // 'wire' | 'fill'
    var base3 = (Math.min(W3, H3) * 0.44) / (data3d.radius || 1);

    var gCtx3 = document.createElementNS(NS3, 'g');
    var gSel3 = document.createElementNS(NS3, 'g');
    var gSub3 = document.createElementNS(NS3, 'g');
    svg3.appendChild(gCtx3); svg3.appendChild(gSel3); svg3.appendChild(gSub3);

    // Pre-build one <line> per surface edge for the wireframe context.
    var ctx3Segs = [];
    Object.keys(data3d.spaces).forEach(function(cid) {
      (data3d.spaces[cid] || []).forEach(function(surf) {
        var v = surf.v, n = v.length;
        for (var i = 0; i < n; i++) {
          var ln = document.createElementNS(NS3, 'line');
          ln.setAttribute('stroke', '#94a3b8');
          ln.setAttribute('stroke-width', '0.5');
          gCtx3.appendChild(ln);
          ctx3Segs.push({ cid: cid, a: v[i], b: v[(i + 1) % n] });
        }
      });
    });

    var rx3, ry3, rz3, ux3, uy3, uz3, sc3;
    function cam3() {
      var ca = Math.cos(az3), sa = Math.sin(az3);
      var ce = Math.cos(el3), se = Math.sin(el3);
      var fx = ce * ca, fy = ce * sa, fz = se;
      rx3 = fy; ry3 = -fx; rz3 = 0;
      var rl = Math.hypot(rx3, ry3) || 1; rx3 /= rl; ry3 /= rl;
      ux3 = ry3 * fz - rz3 * fy; uy3 = rz3 * fx - rx3 * fz; uz3 = rx3 * fy - ry3 * fx;
      sc3 = base3 * zoom3;
    }
    function px3(x, y, z) { return W3 / 2 + panX3 + (x * rx3 + y * ry3 + z * rz3) * sc3; }
    function py3(x, y, z) { return H3 / 2 + panY3 - (x * ux3 + y * uy3 + z * uz3) * sc3; }
    function depth3(verts) {
      var ca = Math.cos(az3), sa = Math.sin(az3), ce = Math.cos(el3), se = Math.sin(el3);
      var fx = ce * ca, fy = ce * sa, fz = se, s = 0;
      for (var i = 0; i < verts.length; i++)
        s += verts[i][0] * fx + verts[i][1] * fy + verts[i][2] * fz;
      return s / (verts.length || 1);
    }

    var SURF_RGB = {
      wall: [206, 211, 220], roof: [150, 116, 96], roofceiling: [150, 116, 96],
      floor: [120, 128, 140]
    };
    var SUB_RGB = {
      fixedwindow: [125, 205, 238], operablewindow: [125, 205, 238],
      glassdoor: [125, 205, 238], skylight: [125, 205, 238],
      tubulardaylightdome: [125, 205, 238], tubulardaylightdiffuser: [125, 205, 238],
      fixeddoor: [228, 152, 92], door: [228, 152, 92], overheaddoor: [228, 152, 92]
    };
    var EXT_BC = { outdoors: 1, ground: 1, groundfcfactormethod: 1,
      groundslabpreprocessoraverage: 1, groundbasementpreprocessoraveragewall: 1,
      foundation: 1 };

    function normal3(v) {
      var nx = 0, ny = 0, nz = 0, a, b;
      for (var i = 0; i < v.length; i++) {
        a = v[i]; b = v[(i + 1) % v.length];
        nx += (a[1] - b[1]) * (a[2] + b[2]);
        ny += (a[2] - b[2]) * (a[0] + b[0]);
        nz += (a[0] - b[0]) * (a[1] + b[1]);
      }
      var L = Math.hypot(nx, ny, nz) || 1;
      return [nx / L, ny / L, nz / L];
    }
    function rgbaShade(rgb, shade, a) {
      return 'rgba(' + Math.round(rgb[0] * shade) + ',' + Math.round(rgb[1] * shade)
        + ',' + Math.round(rgb[2] * shade) + ',' + a + ')';
    }
    function mkPoly3(verts, fill, stroke, sw) {
      var pts = verts.map(function(v) {
        return px3(v[0], v[1], v[2]).toFixed(1) + ',' + py3(v[0], v[1], v[2]).toFixed(1);
      }).join(' ');
      var elp = document.createElementNS(NS3, 'polygon');
      elp.setAttribute('points', pts);
      elp.setAttribute('fill', fill);
      elp.setAttribute('stroke', stroke);
      elp.setAttribute('stroke-width', String(sw));
      elp.setAttribute('stroke-linejoin', 'round');
      return elp;
    }

    update3d = function() {
      if (!svg3 || svg3.closest('.fp-3d-pane').style.display === 'none') return;
      cam3();
      var anySelected = selected.size > 0;
      var fill = (mode3 === 'fill');
      var fwd = [Math.cos(el3) * Math.cos(az3), Math.cos(el3) * Math.sin(az3), Math.sin(el3)];

      for (var i = 0; i < ctx3Segs.length; i++) {
        var seg = ctx3Segs[i], ln = gCtx3.children[i];
        if (fill) { ln.style.display = 'none'; continue; }
        ln.style.display = '';
        ln.setAttribute('stroke-opacity', (anySelected && !selected.has(seg.cid)) ? '0.07' : '0.35');
        var a = seg.a, b = seg.b;
        ln.setAttribute('x1', px3(a[0], a[1], a[2]).toFixed(1));
        ln.setAttribute('y1', py3(a[0], a[1], a[2]).toFixed(1));
        ln.setAttribute('x2', px3(b[0], b[1], b[2]).toFixed(1));
        ln.setAttribute('y2', py3(b[0], b[1], b[2]).toFixed(1));
      }

      while (gSel3.firstChild) gSel3.removeChild(gSel3.firstChild);
      while (gSub3.firstChild) gSub3.removeChild(gSub3.firstChild);
      if (!fill && !anySelected) return;
      var cids = fill ? Object.keys(data3d.spaces) : Array.from(selected);
      var single = selected.size === 1;

      var items = [];
      cids.forEach(function(cid) {
        var isSel = selected.has(cid);
        (data3d.spaces[cid] || []).forEach(function(surf) {
          var ext = EXT_BC[surf.bc] || surf.t === 'roofceiling' || surf.t === 'roof';
          var n = normal3(surf.v);
          var signed = n[0] * fwd[0] + n[1] * fwd[1] + n[2] * fwd[2];
          var shade = 0.5 + 0.5 * Math.abs(signed);
          var draw = false, sAlpha = 1.0, cull = false;
          if (fill) {
            if (isSel) { draw = true; sAlpha = 0.95; }
            else if (anySelected) { draw = ext; sAlpha = 0.07; cull = true; }
            else { draw = ext; sAlpha = (surf.t === 'floor') ? 0.9 : 1.0; cull = true; }
          } else {
            draw = isSel; sAlpha = 0.5;
          }
          if (draw && cull && signed <= 0) return;
          if (draw) {
            var base = SURF_RGB[surf.t] || [188, 196, 208];
            var f = rgbaShade(base, shade, sAlpha);
            var s = isSel ? 'rgba(96,165,250,0.95)'
                          : rgbaShade(base, shade * 0.62, Math.min(1, sAlpha));
            items.push({ v: surf.v, fill: f, stroke: s, sw: isSel ? 1.5 : 0.5,
                         dep: depth3(surf.v) });
          }
          var showSub = (fill && (isSel || !anySelected)) || (!fill && single && isSel);
          if (showSub && (isSel || ext)) {
            (surf.s || []).forEach(function(ss) {
              var base = SUB_RGB[ss.t] || [125, 205, 238];
              var a = (anySelected && !isSel) ? 0.16 : 0.78;
              items.push({
                v: ss.v,
                fill: rgbaShade(base, 0.9 + 0.1 * Math.abs(signed), a),
                stroke: rgbaShade(base, 0.7, Math.min(1, a + 0.22)),
                sw: 1.1,
                dep: depth3(ss.v) + 0.05
              });
            });
          }
        });
      });

      items.sort(function(a, b) { return a.dep - b.dep; });
      items.forEach(function(it) {
        gSel3.appendChild(mkPoly3(it.v, it.fill, it.stroke, it.sw));
      });

      // A surface picked in the inspector tree gets a gold overlay on top of
      // everything, so it's unmistakable against the blue selection fill.
      if (hlSurf) {
        var hsurf = (data3d.spaces[hlSurf.cid] || [])[hlSurf.si];
        var geom = hsurf
          ? (hlSurf.ssi != null ? (hsurf.s || [])[hlSurf.ssi] : hsurf)
          : null;
        if (geom && geom.v) {
          gSel3.appendChild(mkPoly3(
            geom.v, 'rgba(245,184,61,0.5)', 'rgba(245,184,61,1)', 2.5));
        }
      }
    };

    var drag3 = null;
    svg3.addEventListener('mousedown', function(ev) {
      ev.preventDefault();
      drag3 = { x: ev.clientX, y: ev.clientY, az: az3, el: el3,
                px: panX3, py: panY3, pan: ev.button === 2 || ev.shiftKey };
      svg3.classList.add('drag3');
    });
    window.addEventListener('mousemove', function(ev) {
      if (!drag3) return;
      var dx = ev.clientX - drag3.x, dy = ev.clientY - drag3.y;
      if (drag3.pan) { panX3 = drag3.px + dx; panY3 = drag3.py + dy; }
      else {
        az3 = drag3.az + dx * 0.008;
        el3 = Math.max(-1.45, Math.min(1.55, drag3.el + dy * 0.008));
      }
      update3d();
    });
    window.addEventListener('mouseup', function() { drag3 = null; svg3.classList.remove('drag3'); });
    svg3.addEventListener('contextmenu', function(ev) { ev.preventDefault(); });
    svg3.addEventListener('wheel', function(ev) {
      ev.preventDefault();
      zoom3 = Math.max(0.1, Math.min(30, zoom3 * (ev.deltaY < 0 ? 1.12 : 1 / 1.12)));
      update3d();
    }, { passive: false });

    var presets3 = { iso: [-1.05, 0.42], top: [-1.5708, 1.55], front: [-1.5708, 0.0], side: [0.0, 0.0] };
    root.querySelectorAll('[data-v3]').forEach(function(b) {
      b.onclick = function() {
        var v = b.getAttribute('data-v3');
        if (v === 'fit') { zoom3 = 1; panX3 = 0; panY3 = 0; }
        else if (presets3[v]) {
          az3 = presets3[v][0]; el3 = presets3[v][1];
          root.querySelectorAll('[data-v3]:not([data-v3="fit"])').forEach(function(o) {
            o.classList.toggle('active', o === b);
          });
        }
        update3d();
      };
    });
    root.querySelectorAll('[data-m3]').forEach(function(b) {
      b.onclick = function() {
        mode3 = b.getAttribute('data-m3');
        root.querySelectorAll('[data-m3]').forEach(function(o) {
          o.classList.toggle('active', o === b);
        });
        update3d();
      };
    });
  }

  // ---------- 2D / 3D tab switching ----------
  var pane2d = root.querySelector('.fp-2d-pane');
  var pane3d = root.querySelector('.fp-3d-pane');
  root.querySelectorAll('.fp-view-tab').forEach(function(btn) {
    btn.onclick = function() {
      root.querySelectorAll('.fp-view-tab').forEach(function(b) { b.classList.remove('active'); });
      btn.classList.add('active');
      var is3d = btn.getAttribute('data-view') === '3d';
      if (pane2d) pane2d.style.display = is3d ? 'none' : '';
      if (pane3d) pane3d.style.display = is3d ? '' : 'none';
      if (is3d) update3d();
    };
  });

  // ---------- init ----------
  // Match the viewBox to the stage's real pixel aspect, then fit the first
  // level. requestAnimationFrame so the layout has settled and clientWidth is
  // accurate inside notebook output cells.
  function init() {
    var w = stage.clientWidth || 900, h = stage.clientHeight || 580;
    svg.setAttribute('viewBox', '0 0 ' + w + ' ' + h);
    var first = root.querySelector('.fp-levels button');
    setLevel(first ? first.getAttribute('data-lv') : '', { fit: false });
    recolor('type', '');
    fitContent(false);
  }
  if (stage.clientWidth) init();
  else requestAnimationFrame(init);
}
export default { render };
"""


class FloorPlan2D:
    """IPython-displayable interactive 2D floor plan."""

    def __init__(
        self,
        model: FloorPlanModel,
        title: str = "Floor Plan",
        theme: str = "dark",
        base_dir: "Path | str | None" = None,
        property_dict: dict[str, list] | None = None,
        show_surfaces: bool = True,
    ):
        self.model = model
        self.title = title
        self.theme = theme if theme in THEMES else "dark"
        # When True, the inspector shows a per-space Surface → SubSurface tree
        # whose rows highlight the matching geometry in the 3D view.
        self.show_surfaces = show_surfaces
        self._base_dir = Path(base_dir) if base_dir is not None else None
        # PDF overlays keyed by level, loaded from the shared ./overlay/ folder.
        self._overlays = _load_overlays(self._base_dir)
        self._widget: Any = None     # anywidget view, set by _make_floorplan_widget
        # Editable additional properties: {name: [allowed values]}. Each gets a
        # dropdown in the inspector; picking a value writes it back to the space.
        self._editable_props: dict[str, list[str]] = {}
        for name, values in (property_dict or {}).items():
            self._editable_props[name] = [str(v) for v in values]
        # cid -> raw openstudio Space, for writing assigned values back.
        self._raw_by_cid = {sp.cid: sp.raw for sp in model.spaces}
        # Editable property names show up in "Color by → Additional Property"
        # even before any space has been assigned a value.
        for name in self._editable_props:
            if name not in model.additional_prop_names:
                model.additional_prop_names.append(name)
        model.additional_prop_names.sort()

    def show(self) -> None:
        """Display the interactive floor plan (anywidget when available)."""
        try:
            from IPython.display import display
        except ImportError:
            print(self._repr_html_())
            return
        if not self.model.spaces:
            from IPython.display import HTML
            display(HTML(self._repr_html_()))
            return
        widget = _make_floorplan_widget(self)
        if widget is None:                       # anywidget missing → static view
            from IPython.display import HTML
            display(HTML(self._repr_html_()))
            return
        display(widget)

    def _repr_mimebundle_(self, include=None, exclude=None):
        # Displaying the object directly renders the interactive widget so PDF
        # overlay upload/edit work; falls back to static HTML without anywidget.
        if self.model.spaces:
            widget = _make_floorplan_widget(self)
            if widget is not None:
                return widget._repr_mimebundle_(include=include, exclude=exclude)
        return {"text/html": self._repr_html_()}

    def _send_to_js(self, payload: dict) -> None:
        """Push one message to the viewer JS over the anywidget comm."""
        if self._widget is not None:
            self._widget.send(payload)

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
                "cid": sp.cid,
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
            f'<g class="fp-vp">{level_gs}<g class="fp-ov-layer"></g></g></svg>'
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

    # ---- PDF overlays ------------------------------------------------------ #

    def _find_overlay(self, level: str, overlay_id: str) -> dict[str, Any] | None:
        for entry in self._overlays.get(level, []):
            if entry.get("id") == overlay_id:
                return entry
        return None

    def _overlay_entry_payload(self, entry: dict[str, Any]) -> dict | None:
        """Render one overlay entry to a data URI + transform, or None."""
        if not entry.get("pdf_file"):
            return None
        result = _render_overlay_png_b64(
            _overlay_dir(self._base_dir) / entry["pdf_file"],
            int(entry.get("page_index", 0)),
            float(entry.get("dpi", 150.0)),
        )
        if result is None:
            return None
        uri, page_index, page_count = result
        entry["page_index"] = page_index           # persist the clamped page
        return {
            "id": entry["id"],
            "filename": entry.get("filename", ""),
            "uri": uri,
            "page_index": page_index,
            "page_count": page_count,
            "offset_x": float(entry.get("offset_x", 0.0)),
            "offset_y": float(entry.get("offset_y", 0.0)),
            "scale_x": float(entry.get("scale_x", entry.get("scale", 1.0))),
            "scale_y": float(entry.get("scale_y", entry.get("scale", 1.0))),
            "rotation": float(entry.get("rotation", 0.0)),
            "opacity": float(entry.get("opacity", 0.55)),
            "locked": bool(entry.get("locked", False)),
        }

    def _overlay_js_payload(self, level: str) -> list[dict]:
        out = []
        for entry in self._overlays.get(level, []):
            payload = self._overlay_entry_payload(entry)
            if payload is not None:
                out.append(payload)
        return out

    def _apply_overlay_upload(self, msg: dict) -> None:
        """Save a PDF uploaded from the GUI and append it to the level."""
        level = msg.get("level") or (self.model.levels[0] if self.model.levels else "Level 1")
        data_b64 = msg.get("data_b64") or ""
        try:
            raw = base64.b64decode(data_b64.split(",")[-1])
        except Exception:
            self._send_to_js({"kind": "overlay_error", "level": level,
                              "error": "Could not decode the uploaded PDF."})
            return
        try:
            page_index = max(0, int(msg.get("page", 1)) - 1)
        except (TypeError, ValueError):
            page_index = 0
        # Extract only the requested page so large multi-sheet drawing sets
        # aren't copied into overlay/ whole. Falls back to the full PDF when
        # PyMuPDF is unavailable (rendering would fail later anyway).
        extracted = _extract_pdf_page(raw, page_index)
        if extracted is not None:
            raw = extracted[0]
            stored_page_index = 0
        else:
            stored_page_index = page_index
        overlay_id = "ov" + uuid.uuid4().hex[:8]
        dest_name = f"{_safe_file_name(level)}_{overlay_id}.pdf"
        try:
            (_overlay_dir(self._base_dir) / dest_name).write_bytes(raw)
        except OSError as exc:
            self._send_to_js({"kind": "overlay_error", "level": level,
                              "error": f"Could not save PDF: {exc}"})
            return
        entry = _normalize_overlay({
            "id": overlay_id, "pdf_file": dest_name,
            "filename": msg.get("filename", dest_name), "page_index": stored_page_index,
        })
        self._overlays.setdefault(level, []).append(entry)
        _save_overlays(self._overlays, self._base_dir)
        payload = self._overlay_entry_payload(entry)
        if payload is None:
            self._send_to_js({"kind": "overlay_error", "level": level,
                              "error": "Saved, but rendering needs PyMuPDF — `pip install PyMuPDF`."})
            return
        payload.update({"kind": "overlay", "level": level})
        self._send_to_js(payload)

    def _apply_overlay_page(self, msg: dict) -> None:
        """Re-render an existing overlay at a different page (1-based from GUI)."""
        level = msg.get("level")
        entry = self._find_overlay(level, msg.get("overlay_id", ""))
        if entry is None:
            return
        try:
            entry["page_index"] = max(0, int(msg.get("page", 1)) - 1)
        except (TypeError, ValueError):
            entry["page_index"] = 0
        payload = self._overlay_entry_payload(entry)
        _save_overlays(self._overlays, self._base_dir)
        if payload is None:
            self._send_to_js({"kind": "overlay_error", "level": level,
                              "error": "Could not render that page."})
            return
        payload.update({"kind": "overlay_update", "level": level})
        self._send_to_js(payload)

    def _apply_overlay_remove(self, msg: dict) -> None:
        """Remove one overlay (by id) from a level — file + mapping."""
        level = msg.get("level")
        overlay_id = msg.get("overlay_id")
        entries = self._overlays.get(level, [])
        kept, removed = [], None
        for entry in entries:
            if entry.get("id") == overlay_id:
                removed = entry
            else:
                kept.append(entry)
        if removed is not None:
            self._overlays[level] = kept
            if not kept:
                self._overlays.pop(level, None)
            f = _overlay_dir(self._base_dir) / removed.get("pdf_file", "")
            if removed.get("pdf_file") and f.exists():
                try:
                    f.unlink()
                except OSError:
                    pass
            _save_overlays(self._overlays, self._base_dir)
        self._send_to_js({"kind": "overlay_removed", "level": level, "overlay_id": overlay_id})

    def _apply_overlay_save(self, msg: dict) -> None:
        """Persist alignment / lock edits (offset, scale, opacity, locked)."""
        overlays = msg.get("overlays")
        if not isinstance(overlays, dict):
            return
        for level, entries in overlays.items():
            for cfg in (entries or []):
                target = self._find_overlay(level, cfg.get("id", ""))
                if target is None:
                    continue
                for key in ("offset_x", "offset_y", "scale_x", "scale_y", "rotation", "opacity"):
                    if key in cfg:
                        target[key] = float(cfg[key])
                if "locked" in cfg:
                    target["locked"] = bool(cfg["locked"])
        _save_overlays(self._overlays, self._base_dir)

    # ---- editable additional properties ----------------------------------- #

    def _apply_set_prop(self, msg: dict) -> None:
        """Write a GUI-assigned additional property back to the space.

        An empty value resets (clears) the feature. The in-memory model is kept
        in sync so a later re-render shows the assignment.
        """
        cid = msg.get("cid")
        name = msg.get("name")
        value = msg.get("value", "")
        if not cid or not name:
            return
        raw = self._raw_by_cid.get(cid)
        if raw is None:
            return
        try:
            props = raw.additionalProperties()
            if value == "":
                props.resetFeature(name)
            else:
                props.setFeature(name, str(value))
        except Exception:
            return
        # Mirror the change into the extracted model so re-renders stay current.
        for sp in self.model.spaces:
            if sp.cid == cid:
                if value == "":
                    sp.additional_props.pop(name, None)
                else:
                    sp.additional_props[name] = str(value)
                break

    def _apply_set_space_type(self, msg: dict) -> None:
        """Reassign a space's OpenStudio SpaceType from the GUI.

        ``value`` is an existing SpaceType name; an empty value clears the
        assignment. The in-memory model is kept in sync so a later re-render
        (and the legend, when coloring by Space Type) shows the change.
        """
        cid = msg.get("cid")
        value = msg.get("value", "")
        if not cid:
            return
        raw = self._raw_by_cid.get(cid)
        if raw is None:
            return
        assigned_st = None
        try:
            if value == "":
                raw.resetSpaceType()
            else:
                st_opt = raw.model().getSpaceTypeByName(str(value))
                if not st_opt.is_initialized():
                    return
                assigned_st = st_opt.get()
                raw.setSpaceType(assigned_st)
        except Exception:
            return
        # Carry the SpaceType's service-hot-water design value (W/person) onto
        # the space as a hidden additional property, so space.dhw_w_per_person
        # resolves it. Cleared when the type has none (or was unassigned).
        self._sync_space_dhw(raw, assigned_st)
        new_type = str(value) if value else "(Unassigned)"
        for sp in self.model.spaces:
            if sp.cid == cid:
                sp.space_type = new_type
                break
        if new_type not in self.model.space_types:
            self.model.space_types.append(new_type)
            self.model.space_types.sort()

    @staticmethod
    def _sync_space_dhw(raw_space, raw_space_type) -> None:
        """Mirror a SpaceType's DHW (W/person) onto a space's additional props."""
        try:
            dhw = None
            if raw_space_type is not None:
                feat = raw_space_type.additionalProperties().getFeatureAsDouble(
                    _DHW_FEATURE
                )
                if feat.is_initialized():
                    dhw = feat.get()
            props = raw_space.additionalProperties()
            if dhw is None:
                props.resetFeature(_DHW_FEATURE)
            else:
                props.setFeature(_DHW_FEATURE, float(dhw))
        except Exception:
            pass

    def _apply_set_outdoor_air(self, msg: dict) -> None:
        """Reassign a space's DesignSpecificationOutdoorAir from the GUI.

        ``value`` is an existing DesignSpecificationOutdoorAir name; an empty
        value clears the assignment. The in-memory model is mirrored so a later
        re-render (and the legend, when coloring by Outdoor Air) stays current.
        """
        cid = msg.get("cid")
        value = msg.get("value", "")
        if not cid:
            return
        raw = self._raw_by_cid.get(cid)
        if raw is None:
            return
        try:
            if value == "":
                raw.resetDesignSpecificationOutdoorAir()
            else:
                dsoa_opt = raw.model().getDesignSpecificationOutdoorAirByName(
                    str(value)
                )
                if not dsoa_opt.is_initialized():
                    return
                raw.setDesignSpecificationOutdoorAir(dsoa_opt.get())
        except Exception:
            return
        new_oa = str(value) if value else ""
        for sp in self.model.spaces:
            if sp.cid == cid:
                sp.outdoor_air = new_oa
                break

    def _apply_set_construction_set(self, msg: dict) -> None:
        """Reassign a space's DefaultConstructionSet from the GUI.

        ``value`` is an existing DefaultConstructionSet name; an empty value
        clears the assignment. The in-memory model is mirrored so a later
        re-render (and the legend, when coloring by Construction Set) stays
        current.
        """
        cid = msg.get("cid")
        value = msg.get("value", "")
        if not cid:
            return
        raw = self._raw_by_cid.get(cid)
        if raw is None:
            return
        try:
            if value == "":
                raw.resetDefaultConstructionSet()
            else:
                cs_opt = raw.model().getDefaultConstructionSetByName(str(value))
                if not cs_opt.is_initialized():
                    return
                raw.setDefaultConstructionSet(cs_opt.get())
        except Exception:
            return
        new_cs = str(value) if value else ""
        for sp in self.model.spaces:
            if sp.cid == cid:
                sp.construction_set = new_cs
                break

    # ---- payload / markup -------------------------------------------------- #

    def _build_3d_payload(self) -> dict:
        """3D JSON payload: centered coords, radius, per-space surfaces."""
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
        radius = max(max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs), 1.0) / 2

        def shift(v: list[float]) -> list[float]:
            return [round(v[0] - cx, 3), round(v[1] - cy, 3), round(v[2] - cz, 3)]

        spaces: dict[str, list] = {}
        for sp in self.model.spaces:
            surfs = []
            for surf in sp.surfaces_3d:
                subs = [{"t": ss["t"], "n": ss.get("n", ""),
                         "v": [shift(p) for p in ss["v"]]}
                        for ss in surf["s"]]
                surfs.append({
                    "t": surf["t"],
                    "n": surf.get("n", ""),
                    "bc": surf.get("bc", ""),
                    "v": [shift(p) for p in surf["v"]],
                    "s": subs,
                })
            if surfs:
                spaces[sp.cid] = surfs
        return {"radius": round(radius, 3), "spaces": spaces}

    def _build_payload(self) -> dict:
        """Everything the viewer JS needs, as one synced dict."""
        m = self.model
        _, info = self._svg()
        minx, miny, maxx, maxy = _bounds(m.spaces)
        overlays = {}
        for level in m.levels:
            rendered = self._overlay_js_payload(level)
            if rendered:
                overlays[level] = rendered
        return {
            "info": info,
            "additional_prop_names": m.additional_prop_names,
            "editable_props": self._editable_props,
            "space_types": m.space_types,
            "outdoor_air_specs": m.outdoor_air_specs,
            "construction_sets": m.construction_sets,
            "levels": list(m.levels),
            "overlays": overlays,
            "threed": self._build_3d_payload(),
            "show_surfaces": self.show_surfaces,
            "palette": _PALETTE,
            "none_color": THEMES[self.theme]["none_color"],
            "width": round((maxx - minx) or 1.0, 3),
            "height": round((maxy - miny) or 1.0, 3),
        }

    def _inner_html(self) -> str:
        """Toolbar + body markup (anywidget injects this into ``el``)."""
        m = self.model
        svg, _ = self._svg()
        level_btns = "".join(
            f'<button data-lv="{_esc(lv)}">{_esc(lv)}</button>' for lv in m.levels
        )
        prop_select_style = "" if m.additional_prop_names else ' style="display:none"'
        n = len(m.spaces)
        return f"""
  <div class="fp-top">
    <span class="fp-title">{_esc(self.title)}<span class="fp-count">{n} space{'s' if n != 1 else ''}</span></span>
    <div class="fp-view-tabs">
      <button class="fp-view-tab active" data-view="2d">2D</button>
      <button class="fp-view-tab" data-view="3d">3D</button>
    </div>
    <div class="fp-levels">{level_btns}</div>
    <span class="fp-spacer"></span>
    <span class="fp-ctl">Color by
      <select class="fp-cb-select">
        <option value="type">Space Type</option>
        <option value="outdoor_air">Outdoor Air</option>
        <option value="heating_plant">Heating Plant</option>
        <option value="cooling_plant">Cooling Plant</option>
        <option value="construction_set">Construction Set</option>
        <option value="additional_props">Additional Property</option>
        <option value="zone">Thermal Zone</option>
      </select>
      <select class="fp-prop-select"{prop_select_style}></select>
    </span>
    <label class="fp-switch"><input type="checkbox" class="fp-labels"> Labels</label>
    <label class="fp-fill-ctl" title="Space fill opacity — lower it to see a PDF overlay through the spaces">Fill
      <input type="range" class="fp-sp-fill" min="0" max="100" value="88"></label>
    <label class="fp-switch fp-ov-switch" style="display:none"><input type="checkbox" class="fp-ov-show" checked> Overlay</label>
    <span class="fp-zoom">
      <button data-z="out" title="Zoom out">−</button><button data-z="fit" title="Fit view">Fit</button><button data-z="in" title="Zoom in">+</button>
    </span>
  </div>
  <div class="fp-body">
    <div class="fp-side">
      <div class="fp-search-wrap">
        <input class="fp-search" type="search" placeholder="Search…">
        <div class="fp-listmode">
          <button class="fp-lm-btn active" data-lm="space" title="List individual spaces">Spaces</button>
          <button class="fp-lm-btn" data-lm="type" title="List space types — click one to select all its spaces">Space Types</button>
        </div>
        <div class="fp-bulkbar">
          <button class="fp-selfloor" title="Select every space on the level currently shown">Select floor</button>
          <button class="fp-selall" title="Select everything currently listed (also: Shift-click a space)">Select filtered</button>
          <button class="fp-selclear" title="Clear the current selection">Clear</button>
          <span class="fp-selcount"></span>
        </div>
      </div>
      <div class="fp-list fp-scroll">{self._space_list()}</div>
      <div class="fp-typelist fp-scroll" style="display:none"></div>
    </div>
    <div class="fp-stage">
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
      <div class="fp-legend-sec">
        <div class="fp-sec-head"><span class="fp-legend-title">Space Types</span></div>
        <div class="fp-legend-body fp-scroll"></div>
      </div>
      <div class="fp-ov-sec fp-collapsed">
        <div class="fp-sec-head fp-ov-head"><span class="fp-ov-caret">▸</span> PDF Overlay <span class="fp-ov-level"></span></div>
        <div class="fp-ov-body fp-scroll">
          <div class="fp-ov-upload">
            <label class="fp-ov-page-lbl" title="Page of the PDF to import">Pg
              <input type="number" class="fp-ov-page-in" min="1" value="1"></label>
            <button class="fp-ov-add" title="Add a PDF sheet to the current level">⬆ Add PDF</button>
            <input type="file" class="fp-ov-file" accept="application/pdf,.pdf" style="display:none">
          </div>
          <div class="fp-ov-status">No overlay for this level.</div>
          <div class="fp-ov-list"></div>
          <div class="fp-ov-align" style="display:none">
            <div class="fp-ov-editbar">
              <button class="fp-ov-lock" title="Toggle editing for this overlay">🔒 Locked</button>
              <span class="fp-ov-lockstate"></span>
            </div>
            <div class="fp-ov-edit" style="display:none">
              <div class="fp-ov-pagebar">Page
                <button data-pg="prev" title="Previous page">‹</button>
                <input type="number" class="fp-ov-pagenum" min="1" value="1">
                <button data-pg="next" title="Next page">›</button>
                <span class="fp-ov-pagect"></span>
              </div>
              <label>Opacity <span class="fp-ov-opval"></span></label>
              <input type="range" class="fp-ov-opacity" min="0" max="100" value="55">
              <label>Width <span class="fp-ov-wval"></span></label>
              <input type="range" class="fp-ov-scalex" min="10" max="400" value="100">
              <label>Height <span class="fp-ov-hval"></span></label>
              <input type="range" class="fp-ov-scaley" min="10" max="400" value="100">
              <div class="fp-ov-rotate">Rotate
                <button data-rot="-90" title="Rotate 90° counter-clockwise">↺ 90°</button>
                <button data-rot="-15" title="Rotate 15° counter-clockwise">↺ 15°</button>
                <button data-rot="-1" title="Rotate 1° counter-clockwise">↺ 1°</button>
                <button data-rot="0" title="Reset rotation">0°</button>
                <button data-rot="1" title="Rotate 1° clockwise">↻ 1°</button>
                <button data-rot="15" title="Rotate 15° clockwise">↻ 15°</button>
                <button data-rot="90" title="Rotate 90° clockwise">↻ 90°</button>
              </div>
              <div class="fp-ov-nudge">Nudge
                <button data-n="left">←</button><button data-n="up">↑</button><button data-n="down">↓</button><button data-n="right">→</button>
              </div>
            </div>
          </div>
          <div class="fp-ov-hint">While Editing, drag the sheet on the plan to position it (or use Nudge / scale / rotate). Drawings live in <code>overlay/</code> beside the notebook — shared with the lighting take-off. Lock to prevent accidental moves.</div>
        </div>
      </div>
    </div>
  </div>
"""

    def _repr_html_(self) -> str:
        """Static (non-interactive) fallback for frontends without anywidget."""
        wid = "osm-fp-" + uuid.uuid4().hex
        css = _CSS.format(wid=wid, **THEMES[self.theme])
        if not self.model.spaces:
            return (
                f'<div id="{wid}"><style>{css}</style>'
                f'<div class="fp-empty">No spaces with floor geometry were '
                f'found in this model.</div></div>'
            )
        return (
            f'<div id="{wid}"><style>{css}</style>'
            f'<div class="fp-empty">Interactive floor plan needs anywidget — '
            f'<code>pip install anywidget</code>, then re-run.</div></div>'
        )


# --------------------------------------------------------------------------- #
# anywidget host
# --------------------------------------------------------------------------- #


def _make_floorplan_widget(view: "FloorPlan2D"):
    """Build the anywidget view, or None if anywidget is missing."""
    try:
        import anywidget
        import traitlets
    except ImportError:
        print(
            "osmosis: install anywidget for the interactive floor plan — "
            "`pip install anywidget` (then restart the kernel)."
        )
        return None

    wid_id = "osm-fp-" + uuid.uuid4().hex

    class _FloorPlanWidget(anywidget.AnyWidget):
        _esm = _ESM
        _css = _CSS.format(wid=wid_id, **THEMES[view.theme])
        payload = traitlets.Dict().tag(sync=True)
        inner_html = traitlets.Unicode().tag(sync=True)
        wid = traitlets.Unicode().tag(sync=True)

        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self._view = view
            self.on_msg(self._on_msg)

        def _on_msg(self, _widget, content, _buffers):
            kind = content.get("kind")
            if kind == "fp_overlay":
                self._view._apply_overlay_upload(content)
            elif kind == "fp_overlay_page":
                self._view._apply_overlay_page(content)
            elif kind == "fp_overlay_remove":
                self._view._apply_overlay_remove(content)
            elif kind == "fp_overlay_save":
                self._view._apply_overlay_save(content)
            elif kind == "fp_set_prop":
                self._view._apply_set_prop(content)
            elif kind == "fp_set_space_type":
                self._view._apply_set_space_type(content)
            elif kind == "fp_set_outdoor_air":
                self._view._apply_set_outdoor_air(content)
            elif kind == "fp_set_construction_set":
                self._view._apply_set_construction_set(content)

    widget = _FloorPlanWidget(
        payload=view._build_payload(),
        inner_html=view._inner_html(),
        wid=wid_id,
    )
    view._widget = widget
    return widget


def render_floor_plan(
    model, title: str = "Floor Plan", theme: str = "dark",
    base_dir: "Path | str | None" = None,
    property_dict: dict[str, list] | None = None,
    show_surfaces: bool = True,
) -> FloorPlan2D:
    return FloorPlan2D(
        extract_floor_plan(model), title=title, theme=theme, base_dir=base_dir,
        property_dict=property_dict, show_surfaces=show_surfaces,
    )
