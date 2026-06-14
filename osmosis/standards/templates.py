"""Standard-scoped template value objects.

A template is obtained as an attribute of a standard, e.g.
``SpaceTemplateStandards.NECB_2020.ATRIUM_6_HEIGHT_12M`` or
``VentilationStandard.ASHRAE_62_1_2019.OFFICES_OFFICE_SPACE``. Each template
carries the standard it came from and the resolved catalog record, so loading
into a model needs only the template — no separate standard argument::

    model.load_space_templates(spc_tm_std.ATRIUM_6_HEIGHT_12M)
    model.load_ventilation_templates(vent_std.OFFICES_OFFICE_SPACE)
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from . import _db

if TYPE_CHECKING:
    from .enums import SpaceTemplateStandards, VentilationStandard


def _fmt(value: float) -> str:
    """Compact number for display (drop trailing .0, cap noise)."""
    if value == int(value):
        return str(int(value))
    return f"{value:.4g}"


@dataclass(frozen=True)
class SpaceTemplate:
    """A space-type template bound to a :class:`SpaceTemplateStandards` edition."""

    standard: "SpaceTemplateStandards"
    member: str                 # UPPER_SNAKE accessor name (e.g. "DWELLING_UNIT")
    record: "_db.SpaceRecord"

    @property
    def name(self) -> str:
        return self.record.name

    @property
    def slug(self) -> str:
        return _db.slugify(self.record.name)

    def values(self) -> list[tuple[str, str]]:
        """(label, formatted value) pairs for the picker / repr."""
        r = self.record
        out: list[tuple[str, str]] = []
        if r.lighting_w_ft2:
            out.append(("LPD", f"{_fmt(r.lighting_w_ft2)} W/ft²"))
        if r.plug_w_ft2:
            out.append(("EPD", f"{_fmt(r.plug_w_ft2)} W/ft²"))
        if r.gas_w_ft2:
            out.append(("Gas", f"{_fmt(r.gas_w_ft2)} W/ft²"))
        if r.people_per_1000ft2:
            out.append(("People", f"{_fmt(r.people_per_1000ft2)}/1000ft²"))
        if r.dhw_w_per_person:
            out.append(("DHW", f"{_fmt(r.dhw_w_per_person)} W/person"))
        return out

    def __repr__(self) -> str:
        return f"{type(self.standard).__name__}.{self.standard.name}.{self.member}"


@dataclass(frozen=True)
class VentilationTemplate:
    """An ASHRAE 62.1 ventilation template bound to a :class:`VentilationStandard`.

    (This is a per-standard value object, not the old global enum.)
    """

    standard: "VentilationStandard"
    member: str
    record: "_db.VentilationRecord"

    @property
    def name(self) -> str:
        return self.record.name        # "Primary - Secondary"

    def values(self) -> list[tuple[str, str]]:
        r = self.record
        out: list[tuple[str, str]] = []
        if r.rate_per_person_cfm:
            out.append(("Rp", f"{_fmt(r.rate_per_person_cfm)} cfm/person"))
        if r.rate_per_area:
            unit = r.rate_per_area_unit or "cfm/ft²"
            out.append(("Ra", f"{_fmt(r.rate_per_area)} {unit}"))
        if r.occupancy_per_1000ft2:
            out.append(("Occ", f"{_fmt(r.occupancy_per_1000ft2)}/1000ft²"))
        return out

    def __repr__(self) -> str:
        return f"{type(self.standard).__name__}.{self.standard.name}.{self.member}"
