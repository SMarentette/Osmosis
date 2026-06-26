"""Wrapper + builder for openstudio.model.DefaultConstructionSet.

``Model.create_construction_set`` builds a ``DefaultConstructionSet`` from simple
IP performance targets — R-values for opaque surfaces, U-value + SHGC for
windows. Opaque surfaces are real two-layer mass constructions (a structural
gypsum face layer plus ``StandardOpaqueMaterial`` insulation sized to hit the
target R-value); windows use a ``SimpleGlazingSystem`` material that directly
accepts U-factor and SHGC, ensuring EnergyPlus reports values matching the
inputs. Only the *exterior* surface / sub-surface defaults are set.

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


# Structural face layer (1/2" gypsum board) — gives the assembly real mass.
# StandardOpaqueMaterial R = thickness / conductivity.
_STRUCTURAL = {
    "thickness": 0.0127,       # m  (1/2 inch)
    "conductivity": 0.16,      # W/m*K
    "density": 800.0,          # kg/m^3
    "specific_heat": 1090.0,   # J/kg*K
}
# Mineral-wool / fiberglass batt insulation — sized to hit the target R.
_INSULATION_CONDUCTIVITY = 0.043  # W/m*K
_INSULATION_DENSITY = 12.0        # kg/m^3
_INSULATION_SPECIFIC_HEAT = 840.0  # J/kg*K


def _layered_opaque(model, name: str, r_value_ip: float):
    """Two-layer mass construction: a structural face layer + sized insulation.

    Replaces the old single MasslessOpaqueMaterial. The structural layer (gypsum
    board) gives the assembly real mass; the insulation thickness is solved so
    the construction's total thermal resistance equals the target R-value, so it
    matches the input well within 2%.
    """
    target_r_si = _r_ip_to_si(r_value_ip)
    structural_r = _STRUCTURAL["thickness"] / _STRUCTURAL["conductivity"]
    insulation_r = target_r_si - structural_r
    if insulation_r <= 0:
        raise ValueError(
            f"R-{r_value_ip:g} is too low to build as a layered assembly: the "
            f"structural layer alone is R-{structural_r:.3f} m^2*K/W "
            f"(R-{structural_r / _r_ip_to_si(1.0):.2f} IP)."
        )

    structural = openstudio.model.StandardOpaqueMaterial(model)
    structural.setName(f"{name} Structural Layer")
    structural.setRoughness("MediumSmooth")
    structural.setThickness(_STRUCTURAL["thickness"])
    structural.setConductivity(_STRUCTURAL["conductivity"])
    structural.setDensity(_STRUCTURAL["density"])
    structural.setSpecificHeat(_STRUCTURAL["specific_heat"])

    insulation = openstudio.model.StandardOpaqueMaterial(model)
    insulation.setName(f"{name} Insulation")
    insulation.setRoughness("MediumRough")
    insulation.setConductivity(_INSULATION_CONDUCTIVITY)
    insulation.setThickness(insulation_r * _INSULATION_CONDUCTIVITY)
    insulation.setDensity(_INSULATION_DENSITY)
    insulation.setSpecificHeat(_INSULATION_SPECIFIC_HEAT)

    construction = openstudio.model.Construction(model)
    construction.setName(name)
    layers = openstudio.model.MaterialVector()
    layers.append(structural)   # outside face
    layers.append(insulation)
    construction.setLayers(layers)
    return construction


# --------------------------------------------------------------------------- #
# Double-pane window: real glass / gas / glass layers tuned to U-factor + SHGC
# --------------------------------------------------------------------------- #
#
# Center-of-glass physics (ISO 15099 / NFRC, the same basis EnergyPlus uses for
# its reported window U-factor and SHGC). Two knobs are solved independently:
#   - the low-e coating emissivity on the outer pane's gap-facing surface sets
#     U-factor (lower emissivity -> less gap radiation -> lower U);
#   - the panes' solar transmittance sets SHGC.
# U-factor does not depend on solar transmittance, and SHGC depends on the
# thermal resistances only through the (already-solved) inward-flowing
# fractions, so the two solves decouple: U first, then SHGC.

_SIGMA = 5.670374419e-8          # Stefan-Boltzmann, W/m^2*K^4
_T_MEAN = 283.0                  # K, representative gap mean temperature
_R_OUT = 1.0 / 30.0              # exterior air film, m^2*K/W (NFRC ~30 W/m^2*K)
_R_IN = 1.0 / 8.0               # interior air film, m^2*K/W (~8 W/m^2*K)

_GLASS_THICKNESS = 0.003         # m (3 mm)
_GLASS_CONDUCTIVITY = 1.0        # W/m*K
_GLASS_SOLAR_REFLECTANCE = 0.07  # per surface
_GLASS_BARE_EMISSIVITY = 0.84    # uncoated soda-lime glass

_GAP_GAS = "Argon"
_GAP_THICKNESS = 0.0127          # m (1/2 inch)
_GAP_CONDUCTIVITY = 0.016        # W/m*K, argon ~283 K (conduction-only, Nu~1)


def _gap_radiative_h(coat_emissivity: float) -> float:
    """Linearized radiative conductance across the gap (W/m^2*K).

    One gap surface carries the low-e coating; the other is bare glass.
    """
    eff = 1.0 / (1.0 / coat_emissivity + 1.0 / _GLASS_BARE_EMISSIVITY - 1.0)
    return 4.0 * _SIGMA * eff * _T_MEAN ** 3


def _window_resistances(coat_emissivity: float) -> list[float]:
    """Series resistances outside->inside for the given coating emissivity."""
    r_glass = _GLASS_THICKNESS / _GLASS_CONDUCTIVITY
    h_gap = _GAP_CONDUCTIVITY / _GAP_THICKNESS + _gap_radiative_h(coat_emissivity)
    return [_R_OUT, r_glass, 1.0 / h_gap, r_glass, _R_IN]


def _bisect(func, target, lo, hi, *, tol=1e-4, iterations=80) -> float:
    """Solve func(x) == target on [lo, hi]; func must be monotonic there."""
    f_lo, f_hi = func(lo) - target, func(hi) - target
    if f_lo * f_hi > 0:
        raise ValueError(
            f"target {target:g} is outside the achievable range "
            f"[{min(func(lo), func(hi)):g}, {max(func(lo), func(hi)):g}]."
        )
    for _ in range(iterations):
        mid = 0.5 * (lo + hi)
        f_mid = func(mid) - target
        if abs(f_mid) <= tol:
            return mid
        if f_lo * f_mid <= 0:
            hi = mid
        else:
            lo, f_lo = mid, f_mid
    return 0.5 * (lo + hi)


def _layered_window(model, name: str, u_value_ip: float, shgc: float):
    """SimpleGlazingSystem construction matching the target U-factor + SHGC.

    Uses OpenStudio's SimpleGlazing material (EnergyPlus
    WindowMaterial:SimpleGlazingSystem) which directly accepts U-factor and
    SHGC. EnergyPlus synthesizes equivalent double-pane optical/thermal
    properties internally, ensuring the reported U-factor and SHGC match the
    specified inputs.
    """
    target_u_si = _u_ip_to_si(u_value_ip)

    simple = openstudio.model.SimpleGlazing(model)
    simple.setName(f"{name} Glazing")
    simple.setUFactor(target_u_si)
    simple.setSolarHeatGainCoefficient(shgc)

    construction = openstudio.model.Construction(model)
    construction.setName(name)
    layers = openstudio.model.MaterialVector()
    layers.append(simple)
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
            ext.setWallConstruction(_layered_opaque(
                raw_model, f"{prefix} R-{wall_r_value_ip:g} Wall", wall_r_value_ip))
        if roof_r_value_ip is not None:
            ext.setRoofCeilingConstruction(_layered_opaque(
                raw_model, f"{prefix} R-{roof_r_value_ip:g} Roof", roof_r_value_ip))
        if floor_r_value_ip is not None:
            ext.setFloorConstruction(_layered_opaque(
                raw_model, f"{prefix} R-{floor_r_value_ip:g} Floor", floor_r_value_ip))
        cset.setDefaultExteriorSurfaceConstructions(ext)

    # Exterior windows — all-or-nothing (need both U-factor and SHGC).
    if window_u_value_ip is not None and window_shgc is not None:
        sub = openstudio.model.DefaultSubSurfaceConstructions(raw_model)
        sub.setName(f"{prefix} Exterior Windows")
        window = _layered_window(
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
