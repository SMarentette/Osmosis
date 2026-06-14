"""Build SpaceTypes and schedules from the bundled standards databases.

Two SQLite catalogs ship under ``osmosis/data``:

- ``necb_standards.db``    — Canadian NECB program-type loads + schedules.
- ``openstudio_standards.db`` — ASHRAE 90.1 / OpenStudio space types + schedules.

Templates hang off their standard and carry it with them, so loading needs only
the template::

    from osmosis import SpaceTemplateStandards, VentilationStandard, ScheduleTemplates

    spc = SpaceTemplateStandards.NECB_2020
    spc.show()                                   # searchable picker (values + code)
    model.load_space_templates([spc.DWELLING_UNIT, spc.CORRIDOR_OTHER])

    vent = VentilationStandard.ASHRAE_62_1_2019
    model.load_ventilation_templates(vent.OFFICES_OFFICE_SPACE)

    model.create_schedule_set(
        name="NECB A",
        schedules=ScheduleTemplates.necb_group("A"),
    )

A standard's templates are read from the database lazily on first access (and
tab-complete in a notebook). ``ScheduleTemplates`` is a flat catalog enum.
"""
from __future__ import annotations

from .enums import (
    SpaceTemplateStandards,
    VentilationStandard,
    ScheduleTemplates,
)
from .templates import SpaceTemplate, VentilationTemplate
from .loader import (
    load_space_templates,
    load_ventilation_templates,
    load_space_template,
    load_ventilation_template,
    create_schedule_set,
)

__all__ = [
    "SpaceTemplateStandards",
    "VentilationStandard",
    "ScheduleTemplates",
    "SpaceTemplate",
    "VentilationTemplate",
    "load_space_templates",
    "load_ventilation_templates",
    "load_space_template",
    "load_ventilation_template",
    "create_schedule_set",
]
