"""Wrapper for OpenStudio WaterUseConnections objects."""

from __future__ import annotations

from .base import OsmObject
from .registry import register_custom_wrapper


@register_custom_wrapper("WaterUseConnections")
class WaterUseConnections(OsmObject):
    def add_water_use_equipment(self, equipment) -> "WaterUseConnections":
        """Add a WaterUseEquipment object to this connection."""
        raw = OsmObject.unwrap(equipment)
        self._os_obj.addWaterUseEquipment(raw)
        return self
