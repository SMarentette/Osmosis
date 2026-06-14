"""Wrapper for openstudio.model.ScheduleRuleset."""
from __future__ import annotations

import openstudio

from .base import OsmObject
from .schedule_rule import ScheduleRule
from .registry import register_custom_wrapper


@register_custom_wrapper('ScheduleRuleset')
class ScheduleRuleset(OsmObject):
    """Pythonic wrapper for openstudio.model.ScheduleRuleset."""

    def add_rule(self, name: str | None = None) -> ScheduleRule:
        rule = ScheduleRule(openstudio.model.ScheduleRule(self._os_obj))
        if name:
            rule.name = name
        return rule

    def show(self) -> None:
        """Plot this schedule's day profiles in a Jupyter notebook.

        Renders a 24-hour step chart with toggle buttons for each day type the
        schedule carries (Weekday / Saturday / Sunday, plus design days).
        """
        from .schedule_diagram import render_schedule
        from ._bridge import display_diagram

        display_diagram(render_schedule(self._os_obj)._repr_html_())
