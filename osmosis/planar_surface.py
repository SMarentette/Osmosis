"""Wrapper for openstudio.model.PlanarSurface"""
from __future__ import annotations

from .base import OsmObject
from .registry import register_custom_wrapper


@register_custom_wrapper('PlanarSurface')
class PlanarSurface(OsmObject):
    """Pythonic wrapper for openstudio.model.PlanarSurface.

    PlanarSurface is OpenStudio's base type for everything with planar
    geometry — ``Surface``, ``SubSurface``, ``ShadingSurface`` and
    ``InteriorPartitionSurface``. Passing it as the type token to
    ``Model.get_by_name`` / ``Model.require_by_name`` searches across all of
    them at once (backed by ``model.getPlanarSurfaces()``)::

        from osmosis import PlanarSurface

        surface = model.require_by_name(PlanarSurface, "Face_5")
        print(surface.gross_area, surface.vertices)

    The returned object is wrapped as its concrete type (e.g. a ``Surface``),
    so all of that type's SDK accessors are available via snake_case.
    """

    def _repr_html_(self) -> str:
        try:
            return f"<strong>PlanarSurface:</strong> {self.name}"
        except Exception:
            return super()._repr_html_()
