"""Wrapper for OpenStudio GeneratorPhotovoltaic objects."""

from __future__ import annotations

import openstudio

from .base import OsmObject
from .registry import register_custom_wrapper


@register_custom_wrapper("GeneratorPhotovoltaic")
class GeneratorPhotovoltaic(OsmObject):
    """A photovoltaic generator.

    ``GeneratorPhotovoltaic`` has no plain ``Model`` constructor; the SDK
    builds it through the ``simple`` factory (which attaches a
    ``PhotovoltaicPerformanceSimple``). The manager's ``create`` routes here so
    ``model.generator_photovoltaic.create(...)`` works without touching the SDK.
    """

    @classmethod
    def _create_raw_for_manager(cls, raw_model, name, kwargs):
        return openstudio.model.GeneratorPhotovoltaic.simple(raw_model)
