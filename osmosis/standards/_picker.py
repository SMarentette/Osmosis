"""Searchable notebook pickers for the standards catalog.

Two renderers, both pure inline HTML/CSS/JS (no dependencies):

- :func:`show_enum` / :class:`TemplatePicker` — a flat list of enum members
  (used by ``ScheduleTemplates.show()``).
- :func:`show_templates` / :class:`MultiTemplatePicker` — a standard's
  templates with their values (Ra/Rp, LPD/EPD, …), multi-select checkboxes,
  and a ``<>`` button that copies the selection as paste-ready code, e.g.::

      [spc_tm_std.ATRIUM_6_HEIGHT_12M,
       spc_tm_std.CORRIDOR_TRANSITION_AREA_HOSPITAL]
"""
from __future__ import annotations

import html
import json
import uuid


def _esc(text) -> str:
    return html.escape(str(text), quote=True)


# --------------------------------------------------------------------------- #
# Flat enum picker (ScheduleTemplates)
# --------------------------------------------------------------------------- #
class TemplatePicker:
    """IPython-displayable searchable list of enum members."""

    def __init__(
        self,
        enum_name: str,
        title: str,
        rows: list[tuple[str, str, str]],
    ):
        self.enum_name = enum_name
        self.title = title
        self.rows = rows  # (label, member_name, value)

    def _repr_mimebundle_(self, include=None, exclude=None):
        return {"text/html": self._repr_html_()}

    def _repr_html_(self) -> str:
        gid = "osm-tp-" + uuid.uuid4().hex
        n = len(self.rows)

        row_html = []
        for label, member, value in self.rows:
            accessor = f"{self.enum_name}.{member}"
            search = f"{label} {member} {value}".lower()
            value_html = (
                f'<span class="osm-tp-value" title="Value: {_esc(value)}">'
                f'{_esc(value)}</span>'
                if value
                else ""
            )
            row_html.append(
                f'<div class="osm-tp-row" data-search="{_esc(search)}" '
                f'data-copy="{_esc(accessor)}" title="Click to copy {_esc(accessor)}">'
                f'<span class="osm-tp-main">'
                f'<span class="osm-tp-label">{_esc(label)}</span>'
                f'{value_html}'
                f'</span>'
                f'<span class="osm-tp-code">{_esc(accessor)}</span></div>'
            )

        css = f"""
#{gid} {{ font: 13px "Segoe UI", Arial, sans-serif; color:#1f2933;
  border:1px solid #c2c7cf; border-radius:10px; background:#eef1f5;
  padding:12px; max-width:620px; box-sizing:border-box; }}
#{gid} * {{ box-sizing:border-box; }}
#{gid} .osm-tp-head {{ display:flex; align-items:baseline; gap:8px;
  margin-bottom:8px; }}
#{gid} .osm-tp-title {{ font-weight:700; font-size:14px; }}
#{gid} .osm-tp-count {{ font-size:11.5px; color:#5b6470; background:#fff;
  border:1px solid #d7dce3; border-radius:999px; padding:1px 9px; }}
#{gid} .osm-tp-search {{ width:100%; border:1px solid #aeb7c2;
  border-radius:8px; padding:7px 11px; font:inherit; outline:none;
  margin-bottom:8px; }}
#{gid} .osm-tp-search:focus {{ border-color:#2563eb;
  box-shadow:0 0 0 3px rgba(37,99,235,.15); }}
#{gid} .osm-tp-list {{ max-height:340px; overflow-y:auto; background:#fff;
  border:1px solid #d7dce3; border-radius:8px; padding:4px; }}
#{gid} .osm-tp-row {{ display:flex; align-items:center; justify-content:space-between;
  gap:12px; padding:6px 9px; border-radius:6px; cursor:pointer; }}
#{gid} .osm-tp-row:hover {{ background:#eef4ff; }}
#{gid} .osm-tp-row.hide {{ display:none; }}
#{gid} .osm-tp-main {{ display:flex; flex-direction:column; min-width:0; gap:2px; }}
#{gid} .osm-tp-label {{ color:#1f2933; overflow:hidden; text-overflow:ellipsis;
  white-space:nowrap; }}
#{gid} .osm-tp-value {{ color:#64748b; font-family:Consolas,Menlo,monospace;
  font-size:11px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }}
#{gid} .osm-tp-code {{ font-family:Consolas,Menlo,monospace; font-size:11.5px;
  color:#2563eb; background:#eef4ff; border:1px solid #d6e2fb;
  border-radius:6px; padding:1px 7px; white-space:nowrap; flex:none; }}
#{gid} .osm-tp-empty {{ color:#94a3b8; text-align:center; padding:16px; }}
#{gid} .osm-tp-toast {{ margin-top:8px; font-size:12px; color:#16a34a;
  font-weight:600; height:16px; opacity:0; transition:opacity .15s; }}
#{gid} .osm-tp-toast.show {{ opacity:1; }}
"""

        js = f"""
(function() {{
  var root = document.getElementById("{gid}");
  if (!root) return;
  var search = root.querySelector('.osm-tp-search');
  var rows = Array.prototype.slice.call(root.querySelectorAll('.osm-tp-row'));
  var count = root.querySelector('.osm-tp-count');
  var empty = root.querySelector('.osm-tp-empty');
  var toast = root.querySelector('.osm-tp-toast');

  function filter() {{
    var q = search.value.trim().toLowerCase();
    var terms = q.split(/\\s+/).filter(Boolean);
    var shown = 0;
    rows.forEach(function(r) {{
      var hay = r.getAttribute('data-search');
      var hit = terms.every(function(t) {{ return hay.indexOf(t) >= 0; }});
      r.classList.toggle('hide', !hit);
      if (hit) shown++;
    }});
    count.textContent = shown + ' / ' + rows.length;
    if (empty) empty.style.display = shown ? 'none' : '';
  }}
  search.addEventListener('input', filter);

  function flash(msg) {{
    if (!toast) return;
    toast.textContent = msg; toast.classList.add('show');
    clearTimeout(toast._t);
    toast._t = setTimeout(function() {{ toast.classList.remove('show'); }}, 1600);
  }}
  rows.forEach(function(r) {{
    r.addEventListener('click', function() {{
      var code = r.getAttribute('data-copy');
      if (navigator.clipboard && navigator.clipboard.writeText) {{
        navigator.clipboard.writeText(code)
          .then(function() {{ flash('Copied  ' + code); }})
          .catch(function() {{ window.prompt('Copy:', code); }});
      }} else {{ window.prompt('Copy:', code); }}
    }});
  }});
  filter();
}})();
"""

        list_body = "".join(row_html) or ""
        return (
            f'<div id="{gid}"><style>{css}</style>'
            f'<div class="osm-tp-head"><span class="osm-tp-title">{_esc(self.title)}</span>'
            f'<span class="osm-tp-count">{n} / {n}</span></div>'
            f'<input class="osm-tp-search" type="search" '
            f'placeholder="Search {n} templates… (click a row to copy)">'
            f'<div class="osm-tp-list">{list_body}'
            f'<div class="osm-tp-empty" style="display:none">No matches.</div></div>'
            f'<div class="osm-tp-toast"></div>'
            f'<script>{js}</script></div>'
        )


def show_enum(enum_cls, enum_name: str, title: str, label_fn, value_fn=None):
    """Build and display a :class:`TemplatePicker` for an enum class."""

    def _value(member) -> str:
        if value_fn is None:
            return ""
        return str(value_fn(member))

    rows = sorted(
        ((label_fn(member), member.name, _value(member)) for member in enum_cls),
        key=lambda row: row[0].lower(),
    )
    picker = TemplatePicker(enum_name, title, rows)
    try:
        from IPython.display import HTML, display

        display(HTML(picker._repr_html_()))
        return None
    except ImportError:
        return picker


# --------------------------------------------------------------------------- #
# Multi-select template picker (SpaceTemplateStandards / VentilationStandard)
# --------------------------------------------------------------------------- #
class MultiTemplatePicker:
    """Searchable, multi-selectable picker with per-template values + code export."""

    def __init__(self, title: str, prefix: str, templates: list):
        self.title = title
        self.prefix = prefix
        self.templates = templates

    def _repr_mimebundle_(self, include=None, exclude=None):
        return {"text/html": self._repr_html_()}

    def _repr_html_(self) -> str:
        gid = "osm-mp-" + uuid.uuid4().hex
        n = len(self.templates)

        row_html = []
        for t in self.templates:
            values = t.values()
            search = " ".join(
                [t.name, t.member] + [f"{k} {v}" for k, v in values]
            ).lower()
            chips = "".join(
                f'<span class="osm-mp-chip"><b>{_esc(k)}</b> {_esc(v)}</span>'
                for k, v in values
            )
            row_html.append(
                f'<div class="osm-mp-row" data-search="{_esc(search)}" '
                f'data-member="{_esc(t.member)}">'
                f'<input type="checkbox" class="osm-mp-ck">'
                f'<span class="osm-mp-main">'
                f'<span class="osm-mp-label">{_esc(t.name)}</span>'
                f'<span class="osm-mp-chips">{chips}</span></span>'
                f'<span class="osm-mp-code" title="Click to copy">'
                f'{_esc(self.prefix)}.{_esc(t.member)}</span></div>'
            )

        css = f"""
#{gid} {{ font:13px "Segoe UI",Arial,sans-serif; color:#1f2933;
  border:1px solid #c2c7cf; border-radius:10px; background:#eef1f5;
  padding:12px; max-width:720px; box-sizing:border-box; }}
#{gid} * {{ box-sizing:border-box; }}
#{gid} .osm-mp-head {{ display:flex; align-items:center; gap:8px; margin-bottom:8px; }}
#{gid} .osm-mp-title {{ font-weight:700; font-size:14px; flex:1; }}
#{gid} .osm-mp-count {{ font-size:11.5px; color:#5b6470; background:#fff;
  border:1px solid #d7dce3; border-radius:999px; padding:1px 9px; }}
#{gid} .osm-mp-code-btn {{ font-family:Consolas,Menlo,monospace; font-weight:700;
  cursor:pointer; color:#fff; background:#2563eb; border:none; border-radius:8px;
  padding:6px 12px; font-size:13px; }}
#{gid} .osm-mp-code-btn:disabled {{ background:#9db4e8; cursor:default; }}
#{gid} .osm-mp-search {{ width:100%; border:1px solid #aeb7c2; border-radius:8px;
  padding:7px 11px; font:inherit; outline:none; margin-bottom:8px; }}
#{gid} .osm-mp-search:focus {{ border-color:#2563eb;
  box-shadow:0 0 0 3px rgba(37,99,235,.15); }}
#{gid} .osm-mp-list {{ max-height:360px; overflow-y:auto; background:#fff;
  border:1px solid #d7dce3; border-radius:8px; padding:4px; }}
#{gid} .osm-mp-row {{ display:flex; align-items:center; gap:10px; padding:6px 9px;
  border-radius:6px; cursor:pointer; }}
#{gid} .osm-mp-row:hover {{ background:#eef4ff; }}
#{gid} .osm-mp-row.hide {{ display:none; }}
#{gid} .osm-mp-row.sel {{ background:#e0ecff; }}
#{gid} .osm-mp-ck {{ flex:none; width:15px; height:15px; cursor:pointer; }}
#{gid} .osm-mp-main {{ display:flex; flex-direction:column; min-width:0; gap:2px; flex:1; }}
#{gid} .osm-mp-label {{ color:#1f2933; overflow:hidden; text-overflow:ellipsis;
  white-space:nowrap; }}
#{gid} .osm-mp-chips {{ display:flex; flex-wrap:wrap; gap:5px; }}
#{gid} .osm-mp-chip {{ color:#475569; background:#f1f5f9; border:1px solid #e2e8f0;
  border-radius:5px; padding:0 6px; font-size:11px;
  font-family:Consolas,Menlo,monospace; }}
#{gid} .osm-mp-chip b {{ color:#0f766e; font-weight:700; }}
#{gid} .osm-mp-code {{ font-family:Consolas,Menlo,monospace; font-size:11px;
  color:#2563eb; background:#eef4ff; border:1px solid #d6e2fb; border-radius:6px;
  padding:1px 7px; white-space:nowrap; flex:none; cursor:copy; }}
#{gid} .osm-mp-empty {{ color:#94a3b8; text-align:center; padding:16px; }}
#{gid} .osm-mp-toast {{ margin-top:8px; font-size:12px; color:#16a34a;
  font-weight:600; min-height:16px; opacity:0; transition:opacity .15s; }}
#{gid} .osm-mp-toast.show {{ opacity:1; }}
"""

        js = f"""
(function() {{
  var root = document.getElementById("{gid}");
  if (!root) return;
  var prefix = {json.dumps(self.prefix)};
  var search = root.querySelector('.osm-mp-search');
  var rows = Array.prototype.slice.call(root.querySelectorAll('.osm-mp-row'));
  var count = root.querySelector('.osm-mp-count');
  var empty = root.querySelector('.osm-mp-empty');
  var toast = root.querySelector('.osm-mp-toast');
  var codeBtn = root.querySelector('.osm-mp-code-btn');

  function flash(msg) {{
    if (!toast) return;
    toast.textContent = msg; toast.classList.add('show');
    clearTimeout(toast._t);
    toast._t = setTimeout(function() {{ toast.classList.remove('show'); }}, 2200);
  }}
  function copy(text, msg) {{
    if (navigator.clipboard && navigator.clipboard.writeText) {{
      navigator.clipboard.writeText(text)
        .then(function() {{ flash(msg); }})
        .catch(function() {{ window.prompt('Copy:', text); }});
    }} else {{ window.prompt('Copy:', text); }}
  }}
  function selected() {{
    return rows.filter(function(r) {{ return r.querySelector('.osm-mp-ck').checked; }});
  }}
  function refresh() {{
    var sel = selected().length;
    count.textContent = sel + ' selected / ' + rows.length;
    codeBtn.disabled = sel === 0;
  }}
  function filter() {{
    var terms = search.value.trim().toLowerCase().split(/\\s+/).filter(Boolean);
    var shown = 0;
    rows.forEach(function(r) {{
      var hay = r.getAttribute('data-search');
      var hit = terms.every(function(t) {{ return hay.indexOf(t) >= 0; }});
      r.classList.toggle('hide', !hit);
      if (hit) shown++;
    }});
    if (empty) empty.style.display = shown ? 'none' : '';
  }}
  search.addEventListener('input', filter);

  rows.forEach(function(r) {{
    var ck = r.querySelector('.osm-mp-ck');
    var code = r.querySelector('.osm-mp-code');
    function sync() {{ r.classList.toggle('sel', ck.checked); refresh(); }}
    ck.addEventListener('click', function(e) {{ e.stopPropagation(); sync(); }});
    code.addEventListener('click', function(e) {{
      e.stopPropagation();
      copy(prefix + '.' + r.getAttribute('data-member'),
           'Copied  ' + prefix + '.' + r.getAttribute('data-member'));
    }});
    r.addEventListener('click', function() {{ ck.checked = !ck.checked; sync(); }});
  }});

  codeBtn.addEventListener('click', function() {{
    var sel = selected().map(function(r) {{
      return prefix + '.' + r.getAttribute('data-member');
    }});
    if (!sel.length) return;
    var text = sel.length === 1 ? sel[0] : '[' + sel.join(',\\n ') + ']';
    copy(text, 'Copied ' + sel.length + ' template' + (sel.length>1?'s':'') + ' as code');
  }});

  filter(); refresh();
}})();
"""

        list_body = "".join(row_html) or ""
        return (
            f'<div id="{gid}"><style>{css}</style>'
            f'<div class="osm-mp-head">'
            f'<span class="osm-mp-title">{_esc(self.title)}</span>'
            f'<span class="osm-mp-count">0 selected / {n}</span>'
            f'<button class="osm-mp-code-btn" disabled '
            f'title="Copy selected as a paste-ready list">&lt;&gt; Copy code</button>'
            f'</div>'
            f'<input class="osm-mp-search" type="search" '
            f'placeholder="Search {n} templates… (check rows, then &lt;&gt; Copy code)">'
            f'<div class="osm-mp-list">{list_body}'
            f'<div class="osm-mp-empty" style="display:none">No matches.</div></div>'
            f'<div class="osm-mp-toast"></div>'
            f'<script>{js}</script></div>'
        )


def show_templates(title: str, prefix: str, templates: list):
    """Build and display a :class:`MultiTemplatePicker`."""
    picker = MultiTemplatePicker(title, prefix, templates)
    try:
        from IPython.display import HTML, display

        display(HTML(picker._repr_html_()))
        return None
    except ImportError:
        return picker
