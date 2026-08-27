"""Wrapper for openstudio.model.BuildingStory"""
from __future__ import annotations

from .base import OsmObject
from .registry import register_custom_wrapper, wrap


@register_custom_wrapper('BuildingStory')
class BuildingStory(OsmObject):
    """Pythonic wrapper for openstudio.model.BuildingStory"""

    def make_underground(self) -> list:
        """Put every exterior surface on this story into ground contact.

        Walks all spaces on the story and switches each surface whose outside
        boundary condition is ``"Outdoors"`` to ``"Ground"`` — exterior walls,
        exposed floors and exposed roofs alike. Any windows or doors on those
        surfaces are removed first, since sub-surfaces are not valid on a
        ground-contact surface. Interior surfaces (those adjacent to another
        space) are left untouched.

        The SDK clears sun and wind exposure automatically once a surface is
        set to ``"Ground"``.

        Returns the list of wrapped surfaces that were converted.
        """
        converted = []
        for raw_space in self._os_obj.spaces():
            for surface in raw_space.surfaces():
                if surface.outsideBoundaryCondition() != "Outdoors":
                    continue
                for sub_surface in list(surface.subSurfaces()):
                    sub_surface.remove()
                if surface.setOutsideBoundaryCondition("Ground"):
                    converted.append(wrap(surface))
        return converted

    def _repr_html_(self) -> str:
        try:
            return f"<strong>BuildingStory:</strong> {self.name}"
        except Exception:
            return super()._repr_html_()
