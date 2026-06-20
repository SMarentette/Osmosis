"""Wrapper + builders for openstudio.model.Construction.

Provides a Pythonic ``Construction`` wrapper and two single-layer "simple"
construction builders in SI units:

* :func:`add_opaque_construction` — one ``MasslessOpaqueMaterial`` (R-only).
* :func:`add_glazing_construction` — one ``SimpleGlazing`` (U-factor + SHGC).

These let callers create and assign constructions without importing
``openstudio`` or touching ``model.raw`` (see ``Model.add_opaque_construction`` /
``Model.add_glazing_construction``). ``Model.create_construction_set`` builds a
``DefaultConstructionSet`` from IP targets; this module is the lower-level,
per-surface SI equivalent used when assigning constructions object-by-object.
"""
from __future__ import annotations

import warnings

import openstudio

from .base import OsmObject
from .registry import register_custom_wrapper, wrap


@register_custom_wrapper("Construction")
class Construction(OsmObject):
    """Pythonic wrapper for openstudio.model.Construction."""

    @property
    def layers(self) -> list:
        """The construction's material layers, wrapped (outside -> inside).

        ``Construction.layers()`` hands back base ``Material`` proxies, so each
        layer is first resolved to its concrete subtype (e.g. ``SimpleGlazing``,
        ``MasslessOpaqueMaterial``) so attribute access (``u_factor``,
        ``thermal_resistance``, ...) reaches the real fields.
        """
        return [wrap(_concrete_material(layer)) for layer in self._os_obj.layers()]

    def set_layers(self, materials) -> "Construction":
        """Replace the layer set with ``materials`` (wrapped or raw). Chainable."""
        vector = openstudio.model.MaterialVector()
        for material in materials:
            vector.append(OsmObject.unwrap(material))
        self._os_obj.setLayers(vector)
        return self

    def assign_to(self, surface) -> bool:
        """Set this construction on a planar surface/sub-surface.

        Returns the SDK success flag so callers can count/verify assignments.
        """
        return bool(OsmObject.unwrap(surface).setConstruction(self._os_obj))


_BASE_MATERIAL_CASTS = {"Material", "ModelObject", "ParentObject", "ResourceObject"}
# Only probe casts to material-family types; avoids touching unrelated (and
# sometimes deprecated) SDK types that would log spurious warnings.
_MATERIAL_CAST_TOKENS = (
    "Material", "Glazing", "Gas", "Shade", "Blind", "Screen", "AirGap",
    "AirWall", "RoofVegetation",
)


def _concrete_material(raw_layer):
    """Resolve a base ``Material`` proxy to its most-derived concrete subtype.

    ``Construction.layers()`` returns base ``Material`` proxies whose IDD-derived
    name (e.g. ``MaterialNoMass``) does not match the SWIG cast suffix (e.g.
    ``MasslessOpaqueMaterial``), so the registry's generic cast can't specialize
    them. This probes the layer's ``to_*`` casts and returns the initialized one
    exposing the most methods (the concrete leaf type), falling back to the
    original proxy when none specialize.
    """
    best = None
    best_score = -1
    # Probing every to_* cast can touch deprecated SDK types; their deprecation
    # FutureWarnings are noise here, so suppress them during resolution.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for name in dir(raw_layer):
            if not name.startswith("to_") or name[3:] in _BASE_MATERIAL_CASTS:
                continue
            if not any(token in name for token in _MATERIAL_CAST_TOKENS):
                continue
            cast = getattr(raw_layer, name, None)
            if not callable(cast):
                continue
            try:
                optional = cast()
            except Exception:
                continue
            if not hasattr(optional, "is_initialized") or not optional.is_initialized():
                continue
            obj = optional.get()
            score = len(dir(obj))
            if score > best_score:
                best, best_score = obj, score
    return best if best is not None else raw_layer


def add_opaque_construction(
    model,
    name: str,
    *,
    thermal_resistance: float,
    roughness: str = "MediumRough",
) -> Construction:
    """Create a single-layer massless opaque construction (SI thermal R).

    Args:
        model: An Osmosis ``Model`` or raw SDK model.
        name: Construction name; the material is named ``"{name} Material"``.
        thermal_resistance: Layer thermal resistance, m²·K/W.
        roughness: Surface roughness label (default ``"MediumRough"``).
    """
    raw = OsmObject.unwrap(model)
    material = openstudio.model.MasslessOpaqueMaterial(raw)
    material.setName(f"{name} Material")
    material.setRoughness(roughness)
    material.setThermalResistance(thermal_resistance)

    construction = openstudio.model.Construction(raw)
    construction.setName(name)
    vector = openstudio.model.MaterialVector()
    vector.append(material)
    construction.setLayers(vector)
    return Construction(construction)


def add_glazing_construction(
    model,
    name: str,
    *,
    u_factor: float,
    shgc: float,
) -> Construction:
    """Create a single-layer SimpleGlazing construction (SI U-factor).

    Args:
        model: An Osmosis ``Model`` or raw SDK model.
        name: Construction name; the glazing is named ``"{name} Glazing"``.
        u_factor: Glazing U-factor, W/m²·K.
        shgc: Solar heat gain coefficient, 0..1.
    """
    raw = OsmObject.unwrap(model)
    glazing = openstudio.model.SimpleGlazing(raw)
    glazing.setName(f"{name} Glazing")
    glazing.setUFactor(u_factor)
    glazing.setSolarHeatGainCoefficient(shgc)

    construction = openstudio.model.Construction(raw)
    construction.setName(name)
    vector = openstudio.model.MaterialVector()
    vector.append(glazing)
    construction.setLayers(vector)
    return Construction(construction)
