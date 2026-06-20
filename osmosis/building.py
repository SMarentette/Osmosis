"""Wrapper for the OpenStudio Building singleton object."""

from __future__ import annotations

from .base import OsmObject
from .registry import register_custom_wrapper


@register_custom_wrapper("Building")
class Building(OsmObject):
    """Pythonic wrapper for the OpenStudio Building singleton."""

    @property
    def name(self) -> str | None:
        value = self._os_obj.nameString().strip()
        return value or None

    @name.setter
    def name(self, value: str) -> None:
        self._os_obj.setName(value)

    @property
    def standards_template(self) -> str | None:
        result = self._os_obj.standardsTemplate()
        if hasattr(result, "is_initialized"):
            return result.get() if result.is_initialized() else None
        return result or None

    @standards_template.setter
    def standards_template(self, value: str) -> None:
        self._os_obj.setStandardsTemplate(value)

    @property
    def standards_building_type(self) -> str | None:
        result = self._os_obj.standardsBuildingType()
        if hasattr(result, "is_initialized"):
            return result.get() if result.is_initialized() else None
        return result or None

    @standards_building_type.setter
    def standards_building_type(self, value: str) -> None:
        self._os_obj.setStandardsBuildingType(value)
