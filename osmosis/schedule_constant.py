"""Wrapper for openstudio.model.ScheduleConstant."""
from __future__ import annotations

from .base import OsmObject
from .registry import register_custom_wrapper


@register_custom_wrapper('ScheduleConstant')
class ScheduleConstant(OsmObject):
    """Pythonic wrapper for openstudio.model.ScheduleConstant."""

    def show(self) -> None:
        """Plot this constant schedule as a flat 24-hour line in a notebook."""
        from .schedule_diagram import render_schedule
        from ._bridge import display_diagram

        display_diagram(render_schedule(self._os_obj)._repr_html_())
