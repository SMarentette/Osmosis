"""Public enums for the standards catalog.

Two *standard* enums expose their catalog as members you reach by attribute:

    spc_tm_std = SpaceTemplateStandards.NECB_2020
    spc_tm_std.ATRIUM_6_HEIGHT_12M          # -> SpaceTemplate
    spc_tm_std.show()                        # searchable picker (values + code)

    vent_std = VentilationStandard.ASHRAE_62_1_2019
    vent_std.OFFICES_OFFICE_SPACE            # -> VentilationTemplate
    vent_std.show()

Templates are scoped to the standard they came from and carry their catalog
record, so loading needs only the template (see :mod:`osmosis.standards.loader`).

``ScheduleTemplates`` remains a flat catalog enum (its members are valued
``(source, name)`` and consumed by ``create_schedule_set``).
"""
from __future__ import annotations

import inspect
from enum import Enum

from . import _db
from .templates import SpaceTemplate, VentilationTemplate


def _identifier(token: str) -> str:
    """Turn a slug into a valid uppercase enum/accessor member name."""
    name = token.upper()
    if not name:
        name = "UNNAMED"
    if name[0].isdigit():
        name = f"T_{name}"
    return name


def _accessor_prefix(member) -> str:
    """Best-effort: the variable the caller bound this standard to.

    Lets ``show()`` emit ``spc_tm_std.MEMBER`` (the user's name) when one is
    found in a calling frame, falling back to the canonical
    ``SpaceTemplateStandards.NECB_2020``.
    """
    canonical = f"{type(member).__name__}.{member.name}"
    try:
        for info in inspect.stack()[2:]:
            frame = info.frame
            for namespace in (frame.f_locals, frame.f_globals):
                for key, value in list(namespace.items()):
                    if (
                        value is member
                        and key.isidentifier()
                        and not key.startswith("_")
                    ):
                        return key
    except Exception:
        pass
    return canonical


# Per-member template catalogs, built lazily and cached (keyed by member).
_SPACE_CATALOG: dict = {}
_VENT_CATALOG: dict = {}


class SpaceTemplateStandards(Enum):
    """A code/version pair whose members are its space-type templates.

    ``SpaceTemplateStandards.NECB_2020.ATRIUM_6_HEIGHT_12M`` returns a
    :class:`~osmosis.standards.templates.SpaceTemplate` resolved against the
    NECB 2020 catalog.
    """

    NECB_2011 = ("NECB", "2011")
    NECB_2015 = ("NECB", "2015")
    NECB_2017 = ("NECB", "2017")
    NECB_2020 = ("NECB", "2020")
    ASHRAE_90_1_2004 = ("ASHRAE", "90.1-2004")
    ASHRAE_90_1_2019 = ("ASHRAE", "90.1-2019")

    @property
    def source(self) -> str:
        """``"NECB"`` or ``"ASHRAE"``."""
        return self.value[0]

    @property
    def version(self) -> str:
        """The catalog version key (e.g. ``"2020"`` or ``"90.1-2019"``)."""
        return self.value[1]

    def _catalog(self) -> dict:
        cat = _SPACE_CATALOG.get(self)
        if cat is None:
            cat = {}
            try:
                records = _db.space_records(self.source, self.version)
            except Exception:
                records = ()
            for rec in records:
                member = _identifier(_db.slugify(rec.name))
                cat.setdefault(member, SpaceTemplate(self, member, rec))
            # Synthetic "Void" template — present in every standard. All loads
            # are None, so the loader builds a SpaceType with zero internal
            # loads (no People/Lights/Equipment/DHW).
            void_rec = _db.SpaceRecord(
                source=self.source, version=self.version, name="Void"
            )
            cat.setdefault("VOID", SpaceTemplate(self, "VOID", void_rec))
            _SPACE_CATALOG[self] = cat
        return cat

    @property
    def templates(self) -> list[SpaceTemplate]:
        """All space templates for this standard, sorted by name."""
        return sorted(self._catalog().values(), key=lambda t: t.name.lower())

    def __getattr__(self, name: str) -> SpaceTemplate:
        if name.startswith("_"):
            raise AttributeError(name)
        cat = self._catalog()
        if name in cat:
            return cat[name]
        raise AttributeError(
            f"{self.name} has no template {name!r}. "
            f"Call {type(self).__name__}.{self.name}.show() to browse them."
        )

    def __dir__(self):
        return list(super().__dir__()) + list(self._catalog().keys())

    def show(self):
        """Searchable picker of this standard's templates (values + code)."""
        from ._picker import show_templates

        return show_templates(
            title=f"Space Templates — {self.name.replace('_', ' ')}",
            prefix=_accessor_prefix(self),
            templates=self.templates,
        )


class VentilationStandard(Enum):
    """An ASHRAE 62.1 edition whose members are its ventilation templates.

    ``VentilationStandard.ASHRAE_62_1_2019.OFFICES_OFFICE_SPACE`` returns a
    :class:`~osmosis.standards.templates.VentilationTemplate`.
    """

    ASHRAE_62_1_1999 = "1999"
    ASHRAE_62_1_2004 = "2004"
    ASHRAE_62_1_2007 = "2007"
    ASHRAE_62_1_2010 = "2010"
    ASHRAE_62_1_2013 = "2013"
    ASHRAE_62_1_2016 = "2016"
    ASHRAE_62_1_2019 = "2019"
    ASHRAE_62_1_2022 = "2022"

    @property
    def year(self) -> str:
        """The edition year (e.g. ``"2019"``)."""
        return self.value

    def _catalog(self) -> dict:
        cat = _VENT_CATALOG.get(self)
        if cat is None:
            cat = {}
            try:
                records = _db.ventilation_records(self.year)
            except Exception:
                records = ()
            for rec in records:
                member = _identifier(_db.slugify(rec.name))
                cat.setdefault(member, VentilationTemplate(self, member, rec))
            _VENT_CATALOG[self] = cat
        return cat

    @property
    def templates(self) -> list[VentilationTemplate]:
        """All ventilation templates for this edition, sorted by name."""
        return sorted(self._catalog().values(), key=lambda t: t.name.lower())

    def __getattr__(self, name: str) -> VentilationTemplate:
        if name.startswith("_"):
            raise AttributeError(name)
        cat = self._catalog()
        if name in cat:
            return cat[name]
        raise AttributeError(
            f"{self.name} has no template {name!r}. "
            f"Call {type(self).__name__}.{self.name}.show() to browse them."
        )

    def __dir__(self):
        return list(super().__dir__()) + list(self._catalog().keys())

    def show(self):
        """Searchable picker of this edition's templates (values + code)."""
        from ._picker import show_templates

        return show_templates(
            title=f"Ventilation Templates — ASHRAE 62.1-{self.year}",
            prefix=_accessor_prefix(self),
            templates=self.templates,
        )


# --------------------------------------------------------------------------- #
# ScheduleTemplates — flat catalog enum (unchanged role)
# --------------------------------------------------------------------------- #
def _build_schedule_templates() -> type[Enum]:
    """One member per distinct schedule, valued ``(source, name)``."""
    members: dict[str, tuple[str, str]] = {}
    for rec in _db.schedule_records():
        member = _identifier(_db.slugify(rec.name))
        if member in members and members[member] != (rec.source, rec.name):
            member = _identifier(_db.slugify(f"{rec.source}_{rec.name}"))
        members.setdefault(member, (rec.source, rec.name))
    return Enum("ScheduleTemplates", members)


ScheduleTemplates = _build_schedule_templates()


import re as _re

# NECB schedules scoped to one letter group are named ``NECB-<LETTER>-…``;
# generic ones (e.g. ``NECB-Activity``, the People Activity level) carry no
# letter and apply to every group.
_LETTER_SCOPED = _re.compile(r"^NECB-[A-Z]-")


def _necb_group(cls, letter: str) -> list:
    """All NECB schedules for one letter group that belong in a schedule set.

    Includes the group's letter-scoped schedules (``NECB-C-…``) plus any generic
    NECB schedule that maps to a set slot but isn't tied to a letter — notably
    ``NECB-Activity`` (People Activity level), which is shared across all groups.
    """
    from ._db import schedule_records
    from .loader import _CATEGORY_SLOT

    token = str(letter).upper().replace("NECB", "").strip(" -_")
    prefix = f"NECB-{token}-"
    wanted = {
        rec.name
        for rec in schedule_records()
        if rec.source == "NECB"
        and rec.category in _CATEGORY_SLOT
        and (rec.name.startswith(prefix) or not _LETTER_SCOPED.match(rec.name))
    }
    members = [m for m in cls if m.value[0] == "NECB" and m.value[1] in wanted]
    return sorted(members, key=lambda m: m.value[1])


ScheduleTemplates.necb_group = classmethod(_necb_group)


def _schedule_show(cls):
    """Show a searchable picker of every schedule template (click to copy)."""
    from ._picker import show_enum

    return show_enum(
        cls, "ScheduleTemplates", "Schedule Templates",
        lambda m: f"{m.value[1]}  ·  {m.value[0]}",  # name · source
    )


ScheduleTemplates.show = classmethod(_schedule_show)
