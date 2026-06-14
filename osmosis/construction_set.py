"""Wrapper + builder for openstudio.model.DefaultConstructionSet.

``Model.create_construction_set`` builds a ``DefaultConstructionSet`` from simple
IP performance targets — R-values for opaque surfaces, U-value + SHGC for
windows — synthesizing single-layer "simple" constructions: one
``MasslessOpaqueMaterial`` per opaque surface and one ``SimpleGlazing`` per
window. Only the *exterior* surface / sub-surface defaults are set.

Constructions are named ``"{prefix} R-{r:g} {Surface}"`` (e.g. ``"Office R-33
Wall"``) and the window ``"{prefix} U-{u:g} SHGC-{shgc:g} Window"``. See
``construction-set-creation.md`` for the full reference this mirrors.
"""
from __future__ import annotations

import openstudio

from .base import OsmObject
from .registry import register_custom_wrapper


# --------------------------------------------------------------------------- #
# IP -> SI unit conversions (OpenStudio stores SI)
# --------------------------------------------------------------------------- #


def _convert(value: float, from_unit: str, to_unit: str, label: str) -> float:
    out = openstudio.convert(value, from_unit, to_unit)
    if not out.is_initialized():
        raise ValueError(f"Unable to convert {label} {value} from IP to SI.")
    return float(out.get())


def _r_ip_to_si(value: float) -> float:
    """ft^2*h*R/Btu -> m^2*K/W (thermal resistance)."""
    return _convert(value, "ft^2*h*R/Btu", "m^2*K/W", "R-value")


def _u_ip_to_si(value: float) -> float:
    """Btu/ft^2*h*R -> W/m^2*K (U-factor / thermal transmittance)."""
    return _convert(value, "Btu/ft^2*h*R", "W/m^2*K", "U-value")


# --------------------------------------------------------------------------- #
# Layer builders
# --------------------------------------------------------------------------- #


def _simple_opaque(model, name: str, r_value_ip: float):
    """Single-layer R-only construction (MasslessOpaqueMaterial)."""
    material = openstudio.model.MasslessOpaqueMaterial(model)
    material.setName(f"{name} Material")
    material.setThermalResistance(_r_ip_to_si(r_value_ip))  # m^2*K/W

    construction = openstudio.model.Construction(model)
    construction.setName(name)
    layers = openstudio.model.MaterialVector()
    layers.append(material)
    construction.setLayers(layers)
    return construction


def _simple_window(model, name: str, u_value_ip: float, shgc: float):
    """Single-layer window construction (SimpleGlazing: U-factor + SHGC)."""
    glazing = openstudio.model.SimpleGlazing(model)
    glazing.setName(f"{name} Glazing")
    glazing.setUFactor(_u_ip_to_si(u_value_ip))  # W/m^2*K
    glazing.setSolarHeatGainCoefficient(shgc)    # 0..1

    construction = openstudio.model.Construction(model)
    construction.setName(name)
    layers = openstudio.model.MaterialVector()
    layers.append(glazing)
    construction.setLayers(layers)
    return construction


def _validate(wall, roof, floor, window_u, window_shgc) -> None:
    for field, value in (
        ("wall_r_value_ip", wall), ("roof_r_value_ip", roof),
        ("floor_r_value_ip", floor), ("window_u_value_ip", window_u),
        ("window_shgc", window_shgc),
    ):
        if value is not None and value <= 0:
            raise ValueError(f"{field} must be > 0 (got {value}).")
    if window_shgc is not None and window_shgc > 1:
        raise ValueError(f"window_shgc must be <= 1 (got {window_shgc}).")


def create_construction_set(
    model,
    prefix: str,
    *,
    wall_r_value_ip: float | None = None,
    roof_r_value_ip: float | None = None,
    floor_r_value_ip: float | None = None,
    window_u_value_ip: float | None = None,
    window_shgc: float | None = None,
    name: str | None = None,
) -> "DefaultConstructionSet":
    """Build (or reuse) a DefaultConstructionSet from IP performance targets.

    See :meth:`osmosis.Model.create_construction_set`.
    """
    _validate(wall_r_value_ip, roof_r_value_ip, floor_r_value_ip,
              window_u_value_ip, window_shgc)

    raw_model = OsmObject.unwrap(model)
    set_name = (name or prefix).strip()
    key = set_name.lower()

    # Idempotent by normalized name: reuse an existing set, re-applying defaults.
    existing = {
        cs.nameString().strip().lower(): cs
        for cs in raw_model.getDefaultConstructionSets()
        if cs.nameString().strip()
    }
    cset = existing.get(key)
    if cset is None:
        cset = openstudio.model.DefaultConstructionSet(raw_model)
        cset.setName(set_name)

    # Exterior opaque surfaces (wall / roof / floor).
    if any(v is not None for v in (wall_r_value_ip, roof_r_value_ip, floor_r_value_ip)):
        ext = openstudio.model.DefaultSurfaceConstructions(raw_model)
        ext.setName(f"{prefix} Exterior Surfaces")
        if wall_r_value_ip is not None:
            ext.setWallConstruction(_simple_opaque(
                raw_model, f"{prefix} R-{wall_r_value_ip:g} Wall", wall_r_value_ip))
        if roof_r_value_ip is not None:
            ext.setRoofCeilingConstruction(_simple_opaque(
                raw_model, f"{prefix} R-{roof_r_value_ip:g} Roof", roof_r_value_ip))
        if floor_r_value_ip is not None:
            ext.setFloorConstruction(_simple_opaque(
                raw_model, f"{prefix} R-{floor_r_value_ip:g} Floor", floor_r_value_ip))
        cset.setDefaultExteriorSurfaceConstructions(ext)

    # Exterior windows — all-or-nothing (need both U-factor and SHGC).
    if window_u_value_ip is not None and window_shgc is not None:
        sub = openstudio.model.DefaultSubSurfaceConstructions(raw_model)
        sub.setName(f"{prefix} Exterior Windows")
        window = _simple_window(
            raw_model,
            f"{prefix} U-{window_u_value_ip:g} SHGC-{window_shgc:g} Window",
            window_u_value_ip, window_shgc)
        sub.setFixedWindowConstruction(window)
        sub.setOperableWindowConstruction(window)  # same object both slots
        cset.setDefaultExteriorSubSurfaceConstructions(sub)

    return DefaultConstructionSet(cset)


# --------------------------------------------------------------------------- #
# Assignment helper
# --------------------------------------------------------------------------- #


def _clear_surface_overrides(raw_space) -> None:
    """Drop hard surface/sub-surface constructions so the set governs."""
    try:
        for surface in raw_space.surfaces():
            if (hasattr(surface, "isConstructionDefaulted")
                    and not surface.isConstructionDefaulted()):
                surface.resetConstruction()
            for sub in surface.subSurfaces():
                if (hasattr(sub, "isConstructionDefaulted")
                        and not sub.isConstructionDefaulted()):
                    sub.resetConstruction()
    except Exception:
        pass


@register_custom_wrapper("DefaultConstructionSet")
class DefaultConstructionSet(OsmObject):
    """Pythonic wrapper for openstudio.model.DefaultConstructionSet."""

    def assign_to(self, spaces) -> "DefaultConstructionSet":
        """Set this as the default construction set on the given space(s).

        Accepts a single Space (Osmosis or raw) or any iterable of them — e.g.
        the result of ``model.collect_by_name(OsmObject.Space, [...])``. Hard
        surface/sub-surface construction overrides on each space are cleared so
        this set actually governs. Returns self for chaining.
        """
        if isinstance(spaces, OsmObject) or not hasattr(spaces, "__iter__"):
            spaces = [spaces]
        for sp in spaces:
            raw = OsmObject.unwrap(sp)
            raw.setDefaultConstructionSet(self._os_obj)
            _clear_surface_overrides(raw)
        return self

    # -- read-back of the exterior assemblies (for display) -------------------
    def _ext_surfaces(self):
        opt = self._os_obj.defaultExteriorSurfaceConstructions()
        return opt.get() if opt.is_initialized() else None

    def _ext_subsurfaces(self):
        opt = self._os_obj.defaultExteriorSubSurfaceConstructions()
        return opt.get() if opt.is_initialized() else None

    def _repr_html_(self) -> str:
        try:
            def cname(opt):
                return opt.get().nameString() if opt and opt.is_initialized() else "—"

            surf = self._ext_surfaces()
            sub = self._ext_subsurfaces()
            rows = []
            if surf is not None:
                rows.append(("Wall", cname(surf.wallConstruction())))
                rows.append(("Roof/Ceiling", cname(surf.roofCeilingConstruction())))
                rows.append(("Floor", cname(surf.floorConstruction())))
            if sub is not None:
                rows.append(("Window", cname(sub.fixedWindowConstruction())))

            body = "".join(
                f"<tr><td style='color:#64748b;padding:2px 10px 2px 0'>{k}</td>"
                f"<td style='font-weight:600'>{v}</td></tr>"
                for k, v in rows
            ) or "<tr><td style='color:#94a3b8'>No exterior defaults set</td></tr>"

            return (
                "<div style='padding:10px;border:1px solid #e2e8f0;"
                "border-radius:8px;font:13px/1.45 \"Segoe UI\",Arial,sans-serif'>"
                f"<strong>DefaultConstructionSet:</strong> {self.name}<br>"
                f"<table style='margin-top:6px;border-collapse:collapse'>{body}</table>"
                "</div>"
            )
        except Exception:
            return super()._repr_html_()
