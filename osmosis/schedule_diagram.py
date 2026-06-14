"""Inline SVG step-chart renderer for schedules.

Draws a ``ScheduleRuleset`` (or ``ScheduleConstant``) day profile as a step
line over a 24-hour axis, with toggle buttons for the day types it carries
(Weekday / Saturday / Sunday, plus design days when set).  Pure HTML/SVG/JS so
it has no plotting dependency — matching the rest of the package's diagrams.

Used by ``ScheduleRuleset.show()`` / ``ScheduleConstant.show()`` (single chart)
and by the schedule gallery behind ``DefaultScheduleSet.show()``.
"""
from __future__ import annotations

import html
import uuid

# Day-type series: (label, ScheduleRule accessor or None for design days, colour)
_DAY_COLORS = {
    "Weekday": "#2563eb",
    "Saturday": "#f59e0b",
    "Sunday": "#dc2626",
    "Summer DD": "#16a34a",
    "Winter DD": "#7c3aed",
}

# Chart geometry
_W, _H = 560, 300
_ML, _MR, _MT, _MB = 48, 16, 30, 36


def _esc(text) -> str:
    return html.escape(str(text), quote=True)


def _day_points(day_raw) -> list[tuple[float, float]]:
    """Step-function vertices ``(hour, value)`` for one ScheduleDay."""
    times = [t.totalHours() for t in day_raw.times()]
    values = list(day_raw.values())
    points: list[tuple[float, float]] = []
    prev = 0.0
    for hour, value in zip(times, values):
        points.append((prev, float(value)))
        points.append((float(hour), float(value)))
        prev = float(hour)
    if not points:
        points = [(0.0, 0.0), (24.0, 0.0)]
    return points


def _day_for(ruleset_raw, accessor: str):
    """The ScheduleDay applied on a given weekday (highest-priority rule wins)."""
    for rule in ruleset_raw.scheduleRules():  # already in priority order
        if getattr(rule, accessor)():
            return rule.daySchedule()
    return ruleset_raw.defaultDaySchedule()


def _series_for_ruleset(raw) -> list[tuple[str, list[tuple[float, float]]]]:
    series = [
        ("Weekday", _day_points(_day_for(raw, "applyMonday"))),
        ("Saturday", _day_points(_day_for(raw, "applySaturday"))),
        ("Sunday", _day_points(_day_for(raw, "applySunday"))),
    ]
    if not raw.isSummerDesignDayScheduleDefaulted():
        series.append(("Summer DD", _day_points(raw.summerDesignDaySchedule())))
    if not raw.isWinterDesignDayScheduleDefaulted():
        series.append(("Winter DD", _day_points(raw.winterDesignDaySchedule())))
    return series


def _series_for_constant(raw) -> list[tuple[str, list[tuple[float, float]]]]:
    value = float(raw.value())
    return [("All days", [(0.0, value), (24.0, value)])]


def _units_label(raw) -> str:
    try:
        limits = raw.scheduleTypeLimits()
        if not limits.is_initialized():
            return ""
        unit = limits.get().unitType()  # plain str in this SDK
        if hasattr(unit, "is_initialized"):  # tolerate optional-returning SDKs
            unit = unit.get() if unit.is_initialized() else ""
        return str(unit).strip()
    except Exception:
        return ""


class ScheduleDiagram:
    """IPython-displayable step chart for a single schedule."""

    def __init__(self, name, series, units, diagram_id=None):
        self.name = name
        self.series = series
        self.units = units
        self._w = _W
        self._id = diagram_id or ("sch" + uuid.uuid4().hex[:10])

    def _repr_mimebundle_(self, include=None, exclude=None):
        return {"text/html": self._repr_html_()}

    def _domain(self):
        ys = [v for _, pts in self.series for _, v in pts]
        ymin, ymax = (min(ys), max(ys)) if ys else (0.0, 1.0)
        if 0.0 <= ymin and ymax <= 1.0:
            return 0.0, 1.0
        if ymin == ymax:
            pad = abs(ymin) * 0.1 or 1.0
            return ymin - pad, ymax + pad
        pad = (ymax - ymin) * 0.08
        return ymin - pad, ymax + pad

    def _repr_html_(self) -> str:
        gid = self._id
        pw, ph = _W - _ML - _MR, _H - _MT - _MB
        ymin, ymax = self._domain()

        def sx(h):
            return _ML + (h / 24.0) * pw

        def sy(v):
            span = (ymax - ymin) or 1.0
            return _MT + (1 - (v - ymin) / span) * ph

        # grid + axes
        parts = [f'<rect x="{_ML}" y="{_MT}" width="{pw}" height="{ph}" '
                 f'fill="#fff" stroke="#d7dce3"/>']
        for hour in range(0, 25, 4):
            x = sx(hour)
            parts.append(f'<line x1="{x:.1f}" y1="{_MT}" x2="{x:.1f}" '
                         f'y2="{_MT + ph}" stroke="#eef1f5"/>')
            parts.append(f'<text x="{x:.1f}" y="{_MT + ph + 16}" '
                         f'text-anchor="middle" font-size="10" '
                         f'fill="#5b6470">{hour}</text>')
        for i in range(5):
            v = ymin + (ymax - ymin) * i / 4
            y = sy(v)
            parts.append(f'<line x1="{_ML}" y1="{y:.1f}" x2="{_ML + pw}" '
                         f'y2="{y:.1f}" stroke="#eef1f5"/>')
            parts.append(f'<text x="{_ML - 6}" y="{y + 3:.1f}" '
                         f'text-anchor="end" font-size="10" '
                         f'fill="#5b6470">{v:.2f}</text>')

        # one polyline per visible series
        buttons = []
        for label, pts in self.series:
            color = _DAY_COLORS.get(label, "#475569")
            coords = " ".join(f"{sx(h):.1f},{sy(v):.1f}" for h, v in pts)
            parts.append(
                f'<polyline data-series="{_esc(label)}" points="{coords}" '
                f'fill="none" stroke="{color}" stroke-width="2" '
                f'stroke-linejoin="round"/>'
            )
            buttons.append(
                f'<button class="osm-sch-btn active" data-series="{_esc(label)}" '
                f'style="--c:{color}">'
                f'<span class="dot" style="background:{color}"></span>'
                f'{_esc(label)}</button>'
            )

        axis_label = _esc(self.units) if self.units else ""
        svg = (
            f'<svg viewBox="0 0 {_W} {_H}" width="100%" '
            f'style="max-width:{_W}px;font-family:Segoe UI,Arial,sans-serif">'
            f'<text x="{_ML}" y="16" font-size="11" fill="#94a3b8">'
            f'{axis_label}</text>'
            f'<text x="{_ML + pw}" y="{_H - 4}" text-anchor="end" '
            f'font-size="10" fill="#94a3b8">hour of day</text>'
            f'{"".join(parts)}</svg>'
        )

        css = f"""
#{gid} {{ font: 13px "Segoe UI", Arial, sans-serif; color:#1f2933;
  border:1px solid #c2c7cf; border-radius:10px; padding:10px;
  background:#eef1f5; max-width:{_W + 24}px; }}
#{gid} .osm-sch-title {{ font-weight:700; margin-bottom:6px; }}
#{gid} .osm-sch-btns {{ display:flex; flex-wrap:wrap; gap:6px;
  margin-bottom:8px; }}
#{gid} .osm-sch-btn {{ cursor:pointer; border:1px solid #aeb7c2;
  border-radius:14px; padding:3px 10px; background:#f4f6f9; color:#5b6470;
  font:inherit; display:flex; align-items:center; gap:6px; }}
#{gid} .osm-sch-btn .dot {{ width:9px; height:9px; border-radius:50%;
  opacity:.35; }}
#{gid} .osm-sch-btn.active {{ color:#1f2933; border-color:var(--c);
  background:#fff; }}
#{gid} .osm-sch-btn.active .dot {{ opacity:1; }}
"""
        js = f"""
(function() {{
  var root = document.getElementById("{gid}");
  if (!root) return;
  root.querySelectorAll('.osm-sch-btn').forEach(function(btn) {{
    btn.addEventListener('click', function() {{
      var s = btn.getAttribute('data-series');
      var on = btn.classList.toggle('active');
      var ln = root.querySelector('polyline[data-series="' +
        (window.CSS && CSS.escape ? CSS.escape(s) : s) + '"]');
      if (ln) ln.style.display = on ? '' : 'none';
    }});
  }});
}})();
"""
        return (
            f'<div id="{gid}"><style>{css}</style>'
            f'<div class="osm-sch-title">{_esc(self.name)}</div>'
            f'<div class="osm-sch-btns">{"".join(buttons)}</div>'
            f'{svg}<script>{js}</script></div>'
        )


def render_schedule(raw, width=None, diagram_id=None) -> ScheduleDiagram:
    """Build a :class:`ScheduleDiagram` for a raw schedule object."""
    try:
        name = raw.nameString().strip() or "Schedule"
    except Exception:
        name = "Schedule"

    if hasattr(raw, "scheduleRules"):
        series = _series_for_ruleset(raw)
    elif hasattr(raw, "value"):
        series = _series_for_constant(raw)
    else:
        series = [("All days", [(0.0, 0.0), (24.0, 0.0)])]

    return ScheduleDiagram(name, series, _units_label(raw), diagram_id)
