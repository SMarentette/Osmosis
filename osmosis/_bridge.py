"""Output→kernel bridge for live diagram edits.

The interactive diagrams render as inline HTML/SVG/JS via ``IPython.display``.
That JS runs in the notebook's output DOM but has no direct line back to the
Python kernel — and the classic ``Jupyter.notebook.kernel.execute`` API does
not exist in VS Code or JupyterLab.

This module bridges the gap with a single hidden ``ipywidgets.Text`` widget:

* Python side — a module-level singleton ``Text`` whose ``value`` is observed.
  Each change carries a JSON payload ``{fid, value, selected?, nonce}`` which is
  routed to ``loop_diagram._osmosis_apply_edit[_broadcast]``.
* JS side — ``applyEdit`` (in ``loop_diagram._JS``) finds the widget's
  ``<input class=... >`` in the shared output DOM, sets its value to the JSON
  payload, and dispatches an ``input`` event. ipywidgets syncs that to the
  kernel, firing the observer.

The widget is hidden and re-displayed in every cell that shows a diagram so a
view of it is always present in that cell's output DOM. All views share one
model, so any view can carry an edit from any diagram.
"""

from __future__ import annotations

import json

# CSS class stamped on the bridge widget so diagram JS can locate its <input>.
BRIDGE_CLASS = "osm-edit-bridge"

_bridge = None          # the singleton ipywidgets.Text, or None if unavailable
_warned = False         # whether the "install ipywidgets" hint has been shown


def _handle_payload(payload: str) -> None:
    """Apply one edit described by a JSON payload from the JS side."""
    if not payload:
        return
    try:
        msg = json.loads(payload)
    except (ValueError, TypeError):
        return

    # Floor-plan space assignments route to their own handler.
    if msg.get("kind") == "fp_assign":
        from .floor_plan import _osmosis_fp_apply
        _osmosis_fp_apply(msg)
        return

    fid = msg.get("fid")
    value = msg.get("value", "")
    if not fid:
        return

    from .loop_diagram import _osmosis_apply_edit, _osmosis_apply_edit_broadcast

    selected = msg.get("selected")
    if selected is not None:
        _osmosis_apply_edit_broadcast(fid, value, json.dumps(selected))
    else:
        _osmosis_apply_edit(fid, value)


def get_bridge():
    """Return the singleton bridge widget, creating it once, or None.

    Returns None (and prints a one-time hint) when ipywidgets is not installed.
    """
    global _bridge, _warned
    if _bridge is not None:
        return _bridge
    try:
        import ipywidgets as widgets
    except ImportError:
        if not _warned:
            _warned = True
            print(
                "osmosis: install ipywidgets to make diagram edits apply to the "
                "model — `pip install ipywidgets` (then restart the kernel)."
            )
        return None

    widget = widgets.Text(value="", layout=widgets.Layout(display="none"))
    widget.add_class(BRIDGE_CLASS)
    widget.observe(lambda change: _handle_payload(change["new"]), names="value")
    _bridge = widget
    return _bridge


def display_diagram(html: str) -> None:
    """Display a diagram's HTML alongside the (hidden) edit bridge.

    Falls back to plain HTML display when ipywidgets is unavailable; edits then
    won't reach the kernel, but the diagram still renders and is inspectable.
    """
    try:
        from IPython.display import HTML, display
    except ImportError:
        print(html)
        return

    bridge = get_bridge()
    if bridge is not None:
        # A fresh view of the shared bridge model in this cell's output DOM.
        display(bridge)
    display(HTML(html))
