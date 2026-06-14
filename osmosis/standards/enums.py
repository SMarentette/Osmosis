"""Public enums for the standards catalog.

``Standards`` is hand-written (a short, stable list).  ``SpaceTemplates`` and
``ScheduleTemplates`` are generated from the databases at import time so every
catalog row is a member.
"""
from __future__ import annotations

from enum import Enum

from . import _db


class Standards(Enum):
    """A code/version pair backing a catalog of space types and schedules."""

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


class VentilationStandard(Enum):
    """An ASHRAE 62.1 edition backing a ventilation-rate catalog."""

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


def _identifier(token: str) -> str:
    """Turn a slug into a valid uppercase enum member name."""
    name = token.upper()
    if not name:
        name = "UNNAMED"
    if name[0].isdigit():
        name = f"T_{name}"
    return name


def _build_space_templates() -> type[Enum]:
    """Union of every space type across both catalogs.

    A member's value is its slug; the loader matches that slug against the
    chosen standard's rows at call time (so the *same* member resolves to the
    NECB or ASHRAE row depending on the ``Standards`` passed in).
    """
    members: dict[str, str] = {}
    sources = (
        [("NECB", v) for v in _db._NECB_VERSIONS]
        + [("ASHRAE", "90.1-2019")]
    )
    for source, version in sources:
        try:
            records = _db.space_records(source, version)
        except Exception:
            continue
        for rec in records:
            slug = _db.slugify(rec.name)
            members.setdefault(_identifier(slug), slug)
    return Enum("SpaceTemplates", members)


def _build_schedule_templates() -> type[Enum]:
    """One member per distinct schedule, valued ``(source, name)``.

    The source travels with the member so ``create_schedule_set`` knows which
    database to read without a separate ``Standards`` argument.
    """
    members: dict[str, tuple[str, str]] = {}
    for rec in _db.schedule_records():
        member = _identifier(_db.slugify(rec.name))
        # NECB names already start with "NECB-"; only disambiguate a genuine
        # cross-source name collision by prefixing the source.
        if member in members and members[member] != (rec.source, rec.name):
            member = _identifier(_db.slugify(f"{rec.source}_{rec.name}"))
        members.setdefault(member, (rec.source, rec.name))
    return Enum("ScheduleTemplates", members)


def _build_ventilation_templates() -> type[Enum]:
    """Union of every ASHRAE 62.1 (primary, secondary) space type across years.

    A member's value is the ``(primary, secondary)`` pair; the loader matches it
    against the chosen :class:`VentilationStandard` year's rows at call time,
    falling back to the (edition-stable) secondary name when a primary category
    was renamed between editions.
    """
    members: dict[str, tuple[str, str]] = {}
    for year in _db.VENTILATION_YEARS:
        try:
            records = _db.ventilation_records(year)
        except Exception:
            continue
        for rec in records:
            member = _identifier(_db.slugify(rec.name))
            members.setdefault(member, (rec.primary, rec.secondary))
    return Enum("VentilationTemplate", members)


SpaceTemplates = _build_space_templates()
ScheduleTemplates = _build_schedule_templates()
VentilationTemplate = _build_ventilation_templates()


def _necb_group(cls, letter: str) -> list:
    """All NECB schedules for one letter group that belong in a schedule set.

    ``ScheduleTemplates.necb_group("A")`` returns the Occupancy, Lighting,
    Equipment and Service-Water-Heating members for ``NECB-A`` — i.e. exactly
    the schedules that map to a ``DefaultScheduleSet`` slot — so a whole set can
    be built in one call::

        model.create_schedule_set("NECB A", ScheduleTemplates.necb_group("A"))

    Accepts ``"A"``, ``"NECB-A"`` or ``"NECB_A"``.
    """
    from ._db import schedule_records
    from .loader import _CATEGORY_SLOT

    token = str(letter).upper().replace("NECB", "").strip(" -_")
    prefix = f"NECB-{token}-"
    wanted = {
        rec.name
        for rec in schedule_records()
        if rec.source == "NECB"
        and rec.name.startswith(prefix)
        and rec.category in _CATEGORY_SLOT
    }
    members = [m for m in cls if m.value[0] == "NECB" and m.value[1] in wanted]
    return sorted(members, key=lambda m: m.value[1])


ScheduleTemplates.necb_group = classmethod(_necb_group)
