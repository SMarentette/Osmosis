"""Wrappers for variable refrigerant flow (VRF) systems."""

from __future__ import annotations

import openstudio

from .base import OsmObject
from .registry import register_custom_wrapper


@register_custom_wrapper("AirConditionerVariableRefrigerantFlow")
class AirConditionerVariableRefrigerantFlow(OsmObject):
    """VRF outdoor (condensing) unit."""

    def add_terminal(self, terminal) -> "AirConditionerVariableRefrigerantFlow":
        """Attach an indoor terminal unit to this system's refrigerant circuit."""
        raw_terminal = OsmObject.unwrap(terminal)
        if not self._os_obj.addTerminal(raw_terminal):
            raise ValueError(
                f"OpenStudio rejected adding terminal "
                f"'{raw_terminal.nameString()}' to '{self._os_obj.nameString()}'."
            )
        return self
