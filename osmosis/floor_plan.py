"""Interactive 2D floor-plan viewer for a Jupyter notebook.

``Model.floor_plan()`` renders this: a top-down plan of the building's spaces,
one selectable level at a time. Each space's floor surfaces are transformed
into building coordinates and drawn as filled polygons colored by space type.
The view supports pan/zoom, a name search, per-space click-to-inspect, and a
space-type legend — all self-contained inline HTML/SVG/JS (no dependencies).
"""

from __future__ import annotations

import html
import json
import uuid
from dataclasses import dataclass, field

_PALETTE = [
    "#60a5fa", "#34d399", "#fbbf24", "#f87171", "#a78bfa",
    "#22d3ee", "#fb923c", "#f472b6", "#a3e635", "#94a3b8",
    "#2dd4bf", "#c084fc",
]
M2_TO_FT2 = 10.7639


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


@dataclass
class FloorPlanModel:
    levels: list[str]                     # ordered bottom -> top
    spaces: list[SpaceShape]
    space_types: list[str]                # distinct, for the legend/colors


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


def extract_floor_plan(model) -> FloorPlanModel:
    spaces: list[SpaceShape] = []
    level_z: dict[str, float] = {}
    type_order: list[str] = []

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

        zone = _opt(_safe(lambda: space.thermalZone()))
        zone_name = zone.nameString().strip() if zone is not None else ""

        spaces.append(SpaceShape(
            cid="sp" + uuid.uuid4().hex[:10],
            name=space.nameString().strip() or "Space",
            level=level,
            space_type=st_name,
            zone=zone_name,
            area_m2=_safe(lambda: space.floorArea(), 0.0) or 0.0,
            polygons=polygons,
        ))

    levels = sorted(level_z, key=lambda name: (level_z[name], name))
    return FloorPlanModel(
        levels=levels,
        spaces=spaces,
        space_types=sorted(type_order),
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
#{wid} {{ box-sizing: border-box; background: #eef1f5; border: 1px solid #c2c7cf;
  border-radius: 10px; padding: 10px; font: 13px "Segoe UI", Arial, sans-serif;
  color: #1f2933; }}
#{wid} * {{ box-sizing: border-box; }}
#{wid} .fp-bar {{ display: flex; flex-wrap: wrap; gap: 6px; align-items: center;
  margin-bottom: 8px; }}
#{wid} .fp-title {{ font-weight: 700; font-size: 15px; margin-right: 6px; }}
#{wid} .fp-levels {{ display: flex; gap: 4px; flex-wrap: wrap; }}
#{wid} .fp-levels button {{ cursor: pointer; border: 1px solid #aeb7c2;
  border-radius: 5px; padding: 3px 10px; background: #f4f6f9; color: #1f2933;
  font: inherit; }}
#{wid} .fp-levels button.active {{ background: #fff; border-color: #2563eb;
  box-shadow: inset 0 0 0 1px #2563eb; font-weight: 600; }}
#{wid} .fp-spacer {{ flex: 1 1 auto; }}
#{wid} .fp-search {{ border: 1px solid #aeb7c2; border-radius: 5px; padding: 4px 8px;
  font: inherit; width: 180px; }}
#{wid} .fp-zoom button {{ cursor: pointer; border: 1px solid #aeb7c2;
  border-radius: 5px; padding: 3px 9px; background: #f4f6f9; font: inherit; }}
#{wid} .fp-body {{ display: flex; gap: 8px; }}
#{wid} .fp-stage {{ position: relative; flex: 1 1 auto; min-width: 0;
  background: #dfe3e8; border-radius: 8px; overflow: hidden; height: 520px; }}
#{wid} svg.fp-svg {{ display: block; width: 100%; height: 100%;
  cursor: grab; touch-action: none; background: #e8ebef; }}
#{wid} svg.fp-svg.grabbing {{ cursor: grabbing; }}
#{wid} .sp {{ stroke: #334155; stroke-width: 1.3; vector-effect: non-scaling-stroke;
  cursor: pointer; fill-opacity: .82; }}
#{wid} .sp:hover {{ fill-opacity: 1; stroke: #1d4ed8; stroke-width: 2.2; }}
#{wid} .sp.sel {{ stroke: #1d4ed8; stroke-width: 2.6; fill-opacity: 1; }}
#{wid} .sp.dim {{ fill-opacity: .12; stroke-opacity: .3; }}
#{wid} .sp-lbl {{ fill: #1f2933; pointer-events: none; text-anchor: middle;
  paint-order: stroke; stroke: #ffffff; stroke-width: 3px;
  vector-effect: non-scaling-stroke; stroke-linejoin: round; font-weight: 600; }}
#{wid} .sp-lbl.hidden {{ display: none; }}
#{wid} .fp-side {{ width: 220px; flex: none; display: flex; flex-direction: column;
  gap: 8px; }}
#{wid} .fp-panel {{ background: #fff; border: 1px solid #d7dce3; border-radius: 8px;
  padding: 10px; font-size: 12px; }}
#{wid} .fp-panel h4 {{ margin: 0 0 6px; font-size: 13px; }}
#{wid} .fp-panel .muted {{ color: #94a3b8; }}
#{wid} .fp-row {{ display: flex; justify-content: space-between; gap: 8px;
  padding: 3px 0; border-bottom: 1px solid #eef1f5; }}
#{wid} .fp-row .k {{ color: #5b6470; }}
#{wid} .fp-row .v {{ font-weight: 600; text-align: right; }}
#{wid} .fp-legend {{ background: #fff; border: 1px solid #d7dce3; border-radius: 8px;
  padding: 10px; font-size: 12px; max-height: 240px; overflow: auto; }}
#{wid} .fp-legend h4 {{ margin: 0 0 6px; font-size: 12px; color: #334155; }}
#{wid} .lg {{ display: flex; align-items: center; gap: 7px; padding: 2px 0;
  cursor: pointer; }}
#{wid} .lg.off {{ opacity: .4; }}
#{wid} .lg .sw {{ width: 12px; height: 12px; border-radius: 3px; flex: none;
  border: 1px solid #00000022; }}
#{wid} .lg .nm {{ overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
"""

_JS = r"""
(function() {{
  var root = document.getElementById("{wid}");
  if (!root) return;
  var data = JSON.parse(root.querySelector('script.fp-data').textContent);
  var svg = root.querySelector('svg.fp-svg');
  var vp = root.querySelector('.fp-vp');
  var panel = root.querySelector('.fp-panel');
  var sel = null;

  // --- level switching ---
  function setLevel(lv) {{
    root.querySelectorAll('.fp-levels button').forEach(function(b) {{
      b.classList.toggle('active', b.getAttribute('data-lv') === lv);
    }});
    root.querySelectorAll('.fp-level').forEach(function(g) {{
      g.style.display = (g.getAttribute('data-lv') === lv) ? '' : 'none';
    }});
  }}
  root.querySelectorAll('.fp-levels button').forEach(function(b) {{
    b.onclick = function() {{ setLevel(b.getAttribute('data-lv')); }};
  }});

  // --- selection / panel ---
  function esc(s){{ var d=document.createElement('div'); d.textContent=s; return d.innerHTML; }}
  function showPanel(info) {{
    var ft2 = (info.area * 10.7639);
    panel.innerHTML = '<h4>' + esc(info.name) + '</h4>'
      + row('Space Type', info.type)
      + row('Thermal Zone', info.zone || '—')
      + row('Level', info.level)
      + row('Floor Area', info.area.toFixed(1) + ' m²  ·  ' + ft2.toFixed(0) + ' ft²');
  }}
  function row(k, v) {{
    return '<div class="fp-row"><span class="k">' + esc(k)
      + '</span><span class="v">' + esc(v) + '</span></div>';
  }}
  function select(cid) {{
    if (sel) sel.classList.remove('sel');
    var el = root.querySelector('.sp[data-cid="' + cid + '"]');
    if (!el) return;
    el.classList.add('sel');
    sel = el;
    showPanel(data[cid]);
  }}
  root.querySelectorAll('.sp').forEach(function(el) {{
    el.addEventListener('click', function(e) {{ e.stopPropagation(); select(el.getAttribute('data-cid')); }});
    var info = data[el.getAttribute('data-cid')];
    var t = document.createElementNS('http://www.w3.org/2000/svg','title');
    t.textContent = info.name + '  (' + info.area.toFixed(1) + ' m²)';
    el.appendChild(t);
  }});

  // --- search (dim non-matches) ---
  var search = root.querySelector('.fp-search');
  search.addEventListener('input', function() {{
    var q = search.value.trim().toLowerCase();
    root.querySelectorAll('.sp').forEach(function(el) {{
      var info = data[el.getAttribute('data-cid')];
      var hit = !q || info.name.toLowerCase().indexOf(q) >= 0
        || (info.type && info.type.toLowerCase().indexOf(q) >= 0);
      el.classList.toggle('dim', !hit);
    }});
  }});

  // --- legend: toggle a space type on/off ---
  root.querySelectorAll('.lg').forEach(function(lg) {{
    lg.onclick = function() {{
      var t = lg.getAttribute('data-type');
      var off = lg.classList.toggle('off');
      root.querySelectorAll('.sp[data-type="' + CSS.escape(t) + '"]').forEach(function(el) {{
        el.style.display = off ? 'none' : '';
      }});
    }};
  }});

  // --- labels toggle ---
  var lblChk = root.querySelector('.fp-labels');
  lblChk.addEventListener('change', function() {{
    root.querySelectorAll('.sp-lbl').forEach(function(t) {{
      t.classList.toggle('hidden', !lblChk.checked);
    }});
  }});

  // --- pan / zoom ---
  var scale = 1, tx = 0, ty = 0;
  function apply() {{ vp.setAttribute('transform', 'translate(' + tx + ' ' + ty + ') scale(' + scale + ')'); }}
  function toSvg(evt) {{
    var p = svg.createSVGPoint(); p.x = evt.clientX; p.y = evt.clientY;
    return p.matrixTransform(svg.getScreenCTM().inverse());
  }}
  function zoomAt(factor, sx, sy) {{
    var X = (sx - tx) / scale, Y = (sy - ty) / scale;
    scale = Math.max(0.1, Math.min(40, scale * factor));
    tx = sx - scale * X; ty = sy - scale * Y; apply();
  }}
  svg.addEventListener('wheel', function(e) {{
    e.preventDefault();
    var p = toSvg(e);
    zoomAt(e.deltaY < 0 ? 1.15 : 1 / 1.15, p.x, p.y);
  }}, {{ passive: false }});
  var drag = null;
  svg.addEventListener('mousedown', function(e) {{
    drag = {{ x: e.clientX, y: e.clientY, tx: tx, ty: ty }}; svg.classList.add('grabbing');
  }});
  window.addEventListener('mousemove', function(e) {{
    if (!drag) return;
    var m = svg.getScreenCTM();
    tx = drag.tx + (e.clientX - drag.x) / m.a;
    ty = drag.ty + (e.clientY - drag.y) / m.d;
    apply();
  }});
  window.addEventListener('mouseup', function() {{ drag = null; svg.classList.remove('grabbing'); }});
  root.querySelector('[data-z="in"]').onclick = function() {{ var b=svg.viewBox.baseVal; zoomAt(1.25, b.x+b.width/2, b.y+b.height/2); }};
  root.querySelector('[data-z="out"]').onclick = function() {{ var b=svg.viewBox.baseVal; zoomAt(1/1.25, b.x+b.width/2, b.y+b.height/2); }};
  root.querySelector('[data-z="fit"]').onclick = function() {{ scale=1; tx=0; ty=0; apply(); }};

  setLevel(root.querySelector('.fp-levels button') ? root.querySelector('.fp-levels button').getAttribute('data-lv') : '');
}})();
"""


class FloorPlan2D:
    """IPython-displayable interactive 2D floor plan."""

    def __init__(self, model: FloorPlanModel, title: str = "Floor Plan"):
        self.model = model
        self.title = title

    def _repr_mimebundle_(self, include=None, exclude=None):
        return {"text/html": self._repr_html_()}

    def _svg(self, color_of: dict[str, str]) -> tuple[str, dict]:
        m = self.model
        minx, miny, maxx, maxy = _bounds(m.spaces)
        w = maxx - minx or 1.0
        h = maxy - miny or 1.0
        pad = max(w, h) * 0.04 + 0.5
        vb_w = w + 2 * pad
        vb_h = h + 2 * pad
        font = max(w, h) * 0.016

        # Building Y points up; SVG y points down. Flip about maxy.
        def tx(x: float) -> float:
            return (x - minx) + pad

        def ty(y: float) -> float:
            return (maxy - y) + pad

        info: dict[str, dict] = {}
        groups: dict[str, list[str]] = {lv: [] for lv in m.levels}
        for sp in m.spaces:
            info[sp.cid] = {
                "name": sp.name, "type": sp.space_type, "zone": sp.zone,
                "level": sp.level, "area": round(sp.area_m2, 4),
            }
            color = color_of.get(sp.space_type, "#94a3b8")
            parts: list[str] = []
            for ring in sp.polygons:
                pts = " ".join(f"{tx(x):.3f},{ty(y):.3f}" for x, y in ring)
                parts.append(
                    f'<polygon class="sp" data-cid="{sp.cid}" '
                    f'data-type="{_esc(sp.space_type)}" points="{pts}" '
                    f'fill="{color}"/>'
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
            f'<svg class="fp-svg" viewBox="0 0 {vb_w:.3f} {vb_h:.3f}" '
            f'preserveAspectRatio="xMidYMid meet" '
            f'xmlns="http://www.w3.org/2000/svg">'
            f'<g class="fp-vp">{level_gs}</g></svg>'
        )
        return svg, info

    def _repr_html_(self) -> str:
        m = self.model
        wid = "osm-fp-" + uuid.uuid4().hex
        color_of = {
            t: _PALETTE[i % len(_PALETTE)] for i, t in enumerate(m.space_types)
        }
        css = _CSS.format(wid=wid)
        js = _JS.format(wid=wid)

        if not m.spaces:
            return (
                f'<div id="{wid}"><style>{css}</style>'
                f'<div class="fp-title">{_esc(self.title)}</div>'
                f'<div class="fp-panel muted">No spaces with floor geometry were '
                f'found in this model.</div></div>'
            )

        svg, info = self._svg(color_of)
        payload = json.dumps(info, ensure_ascii=False).replace("</", "<\\/")

        level_btns = "".join(
            f'<button data-lv="{_esc(lv)}">{_esc(lv)}</button>' for lv in m.levels
        )
        legend = "".join(
            f'<div class="lg" data-type="{_esc(t)}">'
            f'<span class="sw" style="background:{color_of[t]}"></span>'
            f'<span class="nm" title="{_esc(t)}">{_esc(t)}</span></div>'
            for t in m.space_types
        )

        return f"""
<div id="{wid}">
  <style>{css}</style>
  <div class="fp-bar">
    <span class="fp-title">{_esc(self.title)}</span>
    <div class="fp-levels">{level_btns}</div>
    <span class="fp-spacer"></span>
    <label style="font-size:12px;"><input type="checkbox" class="fp-labels"> Labels</label>
    <input class="fp-search" type="search" placeholder="Search spaces…">
    <span class="fp-zoom fp-levels">
      <button data-z="out">−</button><button data-z="fit">Fit</button><button data-z="in">+</button>
    </span>
  </div>
  <div class="fp-body">
    <div class="fp-stage">{svg}</div>
    <div class="fp-side">
      <div class="fp-panel"><span class="muted">Click a space to inspect it.</span></div>
      <div class="fp-legend"><h4>Space Types</h4>{legend}</div>
    </div>
  </div>
  <script class="fp-data" type="application/json">{payload}</script>
  <script>{js}</script>
</div>
"""


def render_floor_plan(model, title: str = "Floor Plan") -> FloorPlan2D:
    return FloorPlan2D(extract_floor_plan(model), title=title)
