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


SpaceTemplates = _build_space_templates()
ScheduleTemplates = _build_schedule_templates()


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
