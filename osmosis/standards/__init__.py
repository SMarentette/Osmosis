"""Build SpaceTypes and schedules from the bundled standards databases.

Two SQLite catalogs ship under ``osmosis/data``:

- ``necb_standards.db``    — Canadian NECB program-type loads + schedules.
- ``openstudio_standards.db`` — ASHRAE 90.1 / OpenStudio space types + schedules.

This package exposes three enums and the loader functions used by
:class:`osmosis.Model`:

    from osmosis import Standards, SpaceTemplates, ScheduleTemplates

    standard = Standards.NECB_2020
    model.load_space_template(standard, SpaceTemplates.STORAGE_ROOM_LT_5_M2)
    model.create_schedule_set(
        name="NECB A",
        schedules=[ScheduleTemplates.NECB_A_OCCUPANCY,
                   ScheduleTemplates.NECB_A_FAN],
    )

``SpaceTemplates`` and ``ScheduleTemplates`` are generated at import time from
the databases, so every catalog row is an enum member (and tab-completes in a
notebook).
"""
from __future__ import annotations

from .enums import (
    Standards,
    SpaceTemplates,
    ScheduleTemplates,
    VentilationStandard,
    VentilationTemplate,
)
from .loader import (
    load_space_template,
    create_schedule_set,
    load_ventilation_template,
)

__all__ = [
    "Standards",
    "SpaceTemplates",
    "ScheduleTemplates",
    "VentilationStandard",
    "VentilationTemplate",
    "load_space_template",
    "create_schedule_set",
    "load_ventilation_template",
]
