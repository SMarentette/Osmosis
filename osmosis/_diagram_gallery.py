"""Multi-diagram gallery viewer for a Jupyter notebook.

A :class:`DiagramCollection` is a ``list`` of wrapped HVAC objects (thermal
zones, plant loops, air loops, or DOAS units) with a ``.show()`` method.  It
renders a :class:`DiagramGallery`: a searchable, checkbox list of every item on
the left, and the selected items' normal interactive diagrams stacked on the
right.

The point of selecting *several* at once is batch editing.  Each embedded
diagram is the same widget produced by ``<obj>.show()``, so every parameter is
editable; when the diagrams sit inside a gallery, an edit made in one is
broadcast (by component IDD type + field name) to every *other* selected
diagram — see ``loop_diagram._osmosis_apply_edit_broadcast``.  A subsequent
``model.save(...)`` therefore writes the change to every affected object.
"""

from __future__ import annotations

import html
import uuid
from dataclasses import dataclass


def _esc(text: str) -> str:
    return html.escape(str(text), quote=True)


# --------------------------------------------------------------------------- #
# Per-item rendering — dispatch a wrapped object to its diagram renderer
# --------------------------------------------------------------------------- #


def _render_item_html(obj, diagram_id: str, width) -> str:
    """Render one wrapped object's interactive diagram, tagged with diagram_id."""
    raw = getattr(obj, "_os_obj", obj)
    cls = type(obj).__name__

    diagram = None
    if cls == "ThermalZone":
        from .zone_diagram import render_thermal_zone

        diagram = render_thermal_zone(raw, width=width, diagram_id=diagram_id)
    elif cls == "PlantLoop":
        from .loop_diagram import render_plant_loop

        diagram = render_plant_loop(raw, width=width, diagram_id=diagram_id)
    elif cls == "AirLoopHVAC":
        from .loop_diagram import render_air_loop

        diagram = render_air_loop(raw, width=width, diagram_id=diagram_id)
    elif cls == "AirLoopHVACDedicatedOutdoorAirSystem":
        from .loop_diagram import render_doas

        diagram = render_doas(raw, width=width, diagram_id=diagram_id)
    elif cls in ("ScheduleRuleset", "ScheduleConstant"):
        from .schedule_diagram import render_schedule

        diagram = render_schedule(raw, width=width, diagram_id=diagram_id)

    if diagram is not None:
        # Cap the displayed width to the diagram's natural pixel width so a
        # small diagram (e.g. a zone with only a thermostat) renders at its
        # designed size in the wide gallery pane instead of upscaling to fill
        # it. Larger diagrams still fit/scroll via their own viewport.
        natural_w = getattr(diagram, "_w", 0) or 0
        inner = diagram._repr_html_()
        if natural_w:
            return f'<div style="max-width:{int(natural_w)}px;">{inner}</div>'
        return inner

    # Fallback: anything else that knows how to render itself.
    repr_html = getattr(obj, "_repr_html_", None)
    if repr_html is not None:
        return repr_html()
    return f'<div class="osm-gal-empty">No diagram available for {_esc(cls)}.</div>'


def _item_label(obj) -> tuple[str, str]:
    """Return ``(name, type_label)`` for the list row of a wrapped object."""
    raw = getattr(obj, "_os_obj", obj)
    try:
        name = raw.nameString().strip()
    except (AttributeError, Exception):
        name = ""
    cls = type(obj).__name__
    type_label = {
        "ThermalZone": "Thermal Zone",
        "PlantLoop": "Plant Loop",
        "AirLoopHVAC": "Air Loop",
        "AirLoopHVACDedicatedOutdoorAirSystem": "DOAS",
        "ScheduleRuleset": "Schedule",
        "ScheduleConstant": "Schedule",
    }.get(cls, cls)
    return name or type_label, type_label


# --------------------------------------------------------------------------- #
# Gallery
# --------------------------------------------------------------------------- #


@dataclass
class _GalleryItem:
    diagram_id: str
    name: str
    type_label: str
    html: str


_CSS = """
#{gid} {{ box-sizing: border-box; display: flex; gap: 10px;
  font: 13px "Segoe UI", Arial, sans-serif; color: #1f2933;
  background: #eef1f5; border: 1px solid #c2c7cf; border-radius: 10px;
  padding: 10px; align-items: flex-start; }}
#{gid} * {{ box-sizing: border-box; }}
#{gid} .osm-gal-side {{ flex: none; width: 260px; display: flex;
  flex-direction: column; gap: 8px; max-height: 760px; }}
#{gid} .osm-gal-head {{ font-weight: 700; font-size: 15px; }}
#{gid} .osm-gal-count {{ font-weight: 400; font-size: 12px; color: #5b6470; }}
#{gid} .osm-gal-search {{ border: 1px solid #aeb7c2; border-radius: 5px;
  padding: 5px 8px; font: inherit; width: 100%; }}
#{gid} .osm-gal-btns {{ display: flex; gap: 6px; }}
#{gid} .osm-gal-btns button {{ cursor: pointer; border: 1px solid #aeb7c2;
  border-radius: 5px; padding: 4px 8px; background: #f4f6f9; color: #1f2933;
  font: inherit; flex: 1 1 auto; }}
#{gid} .osm-gal-btns button:hover {{ background: #fff; border-color: #2563eb; }}
#{gid} .osm-gal-list {{ flex: 1 1 auto; overflow: auto; background: #fff;
  border: 1px solid #d7dce3; border-radius: 8px; padding: 4px; }}
#{gid} .osm-gal-row {{ display: flex; align-items: center; gap: 8px;
  padding: 5px 7px; border-radius: 5px; cursor: pointer; user-select: none; }}
#{gid} .osm-gal-row:hover {{ background: #f1f5fb; }}
#{gid} .osm-gal-row.active {{ background: #e6effd; }}
#{gid} .osm-gal-row input {{ flex: none; cursor: pointer; }}
#{gid} .osm-gal-row .nm {{ overflow: hidden; text-overflow: ellipsis;
  white-space: nowrap; flex: 1 1 auto; }}
#{gid} .osm-gal-row .tp {{ flex: none; font-size: 10px; color: #94a3b8;
  text-transform: uppercase; letter-spacing: .4px; }}
#{gid} .osm-gal-main {{ flex: 1 1 auto; min-width: 0; display: flex;
  flex-direction: column; gap: 10px; max-height: 760px; overflow: auto; }}
#{gid} .osm-gal-item {{ display: none; }}
#{gid} .osm-gal-item.selected {{ display: block; }}
#{gid} .osm-gal-hint {{ color: #5b6470; padding: 16px; text-align: center;
  background: #fff; border: 1px dashed #c2c7cf; border-radius: 8px; }}
#{gid} .osm-gal-hint.hidden {{ display: none; }}
"""

_JS = r"""
(function() {{
  var root = document.getElementById("{gid}");
  if (!root) return;
  var rows = Array.prototype.slice.call(root.querySelectorAll('.osm-gal-row'));
  var hint = root.querySelector('.osm-gal-hint');
  var lastIndex = -1;

  function itemFor(did) {{
    return root.querySelector('.osm-gal-item[data-diagram-id="' + (window.CSS && CSS.escape ? CSS.escape(did) : did) + '"]');
  }}
  function syncOne(row) {{
    var did = row.getAttribute('data-diagram-id');
    var cb = row.querySelector('input');
    var item = itemFor(did);
    if (item) item.classList.toggle('selected', cb.checked);
    row.classList.toggle('active', cb.checked);
  }}
  function syncHint() {{
    var any = root.querySelector('.osm-gal-item.selected');
    if (hint) hint.classList.toggle('hidden', !!any);
  }}
  function syncAll() {{ rows.forEach(syncOne); syncHint(); }}

  rows.forEach(function(row, idx) {{
    var cb = row.querySelector('input');
    // Click anywhere on the row toggles; shift-click selects a range.
    row.addEventListener('click', function(e) {{
      if (e.target !== cb) {{ cb.checked = !cb.checked; }}
      if (e.shiftKey && lastIndex >= 0) {{
        var a = Math.min(lastIndex, idx), b = Math.max(lastIndex, idx);
        for (var i = a; i <= b; i++) {{
          rows[i].querySelector('input').checked = cb.checked;
        }}
      }}
      lastIndex = idx;
      syncAll();
    }});
    cb.addEventListener('click', function(e) {{ e.stopPropagation(); }});
    cb.addEventListener('change', function() {{ lastIndex = idx; syncAll(); }});
  }});

  root.querySelector('[data-gal="all"]').onclick = function() {{
    rows.forEach(function(r) {{ r.querySelector('input').checked = true; }});
    syncAll();
  }};
  root.querySelector('[data-gal="none"]').onclick = function() {{
    rows.forEach(function(r) {{ r.querySelector('input').checked = false; }});
    syncAll();
  }};

  var search = root.querySelector('.osm-gal-search');
  search.addEventListener('input', function() {{
    var q = search.value.trim().toLowerCase();
    rows.forEach(function(r) {{
      var nm = (r.getAttribute('data-name') || '').toLowerCase();
      r.style.display = (!q || nm.indexOf(q) >= 0) ? '' : 'none';
    }});
  }});

  syncAll();
}})();
"""


class DiagramGallery:
    """IPython-displayable searchable multi-diagram viewer."""

    def __init__(self, items: list[_GalleryItem], title: str = "Diagrams"):
        self.items = items
        self.title = title

    def _repr_mimebundle_(self, include=None, exclude=None):
        return {"text/html": self._repr_html_()}

    def _repr_html_(self) -> str:
        gid = "osm-gal-" + uuid.uuid4().hex
        css = _CSS.format(gid=gid)
        js = _JS.format(gid=gid)

        if not self.items:
            return (
                f'<div id="{gid}"><style>{css}</style>'
                f'<div class="osm-gal-hint">Nothing to show.</div></div>'
            )

        # First item selected by default so the panel is not empty.
        rows = []
        panels = []
        for i, it in enumerate(self.items):
            checked = " checked" if i == 0 else ""
            active = " active" if i == 0 else ""
            rows.append(
                f'<label class="osm-gal-row{active}" data-diagram-id="{_esc(it.diagram_id)}" '
                f'data-name="{_esc(it.name)}">'
                f'<input type="checkbox"{checked}>'
                f'<span class="nm" title="{_esc(it.name)}">{_esc(it.name)}</span>'
                f'<span class="tp">{_esc(it.type_label)}</span></label>'
            )
            sel = " selected" if i == 0 else ""
            panels.append(
                f'<div class="osm-gal-item{sel}" data-diagram-id="{_esc(it.diagram_id)}">'
                f'{it.html}</div>'
            )

        return f"""
<div id="{gid}" class="osm-gallery">
  <style>{css}</style>
  <div class="osm-gal-side">
    <div class="osm-gal-head">{_esc(self.title)}
      <span class="osm-gal-count">({len(self.items)})</span></div>
    <input class="osm-gal-search" type="search" placeholder="Search…">
    <div class="osm-gal-btns">
      <button data-gal="all">Select All</button>
      <button data-gal="none">Unselect All</button>
    </div>
    <div class="osm-gal-list">{''.join(rows)}</div>
  </div>
  <div class="osm-gal-main">
    <div class="osm-gal-hint">Select one or more items on the left to view and
      edit their diagrams. Edits apply to every selected diagram.</div>
    {''.join(panels)}
  </div>
  <script>{js}</script>
</div>
"""


class DiagramCollection(list):
    """A ``list`` of wrapped HVAC objects with a gallery ``.show()``.

    Returned by ``model.thermal_zones``, ``model.plant_loops`` / ``model.plants``,
    ``model.air_loops``, and ``model.air_loop_hvac_dedicated_outdoor_air_systems``.
    Behaves exactly like a list otherwise.
    """

    _gallery_title = "Diagrams"

    def show(self, width: int | str = "100%", title: str | None = None) -> None:
        """Render a searchable gallery of every item's interactive diagram.

        Select items with the checkboxes (shift-click for a range, or use the
        Select All / Unselect All buttons). Edits made in any selected diagram's
        parameter panel are applied to every other selected diagram with a
        matching component type and field, ready for ``model.save(...)``.
        """
        items: list[_GalleryItem] = []
        for obj in self:
            diagram_id = "dg" + uuid.uuid4().hex[:10]
            name, type_label = _item_label(obj)
            html_str = _render_item_html(obj, diagram_id, width)
            items.append(_GalleryItem(diagram_id, name, type_label, html_str))

        gallery = DiagramGallery(items, title=title or self._gallery_title)
        from ._bridge import display_diagram

        display_diagram(gallery._repr_html_())
