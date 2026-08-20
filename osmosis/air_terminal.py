"""Wrappers for OpenStudio air terminal objects."""

from __future__ import annotations

import openstudio

from .base import OsmObject
from .registry import register_custom_wrapper, wrap


class ReheatTerminal(OsmObject):
    """Terminal whose SDK constructor takes its reheat coil.

    These constructors are ``(Model, Schedule, coil)`` or ``(Model, coil)``, which
    the generic manager can't assemble on its own. ``create()`` accepts
    ``reheat_coil=`` (any coil type the terminal allows) and
    ``availability_schedule=``, defaulting to a hot water coil on the always-on
    schedule, matching the SDK's own defaults.
    """

    #: Whether this type's constructor takes an availability schedule.
    _takes_availability_schedule = True

    @classmethod
    def _create_raw_for_manager(cls, raw_model, name, kwargs):
        reheat_coil = kwargs.pop("reheat_coil", None)
        if reheat_coil is None:
            reheat_coil = kwargs.pop("coil", None)
        if reheat_coil is None:
            reheat_coil = openstudio.model.CoilHeatingWater(raw_model)
            if name:
                reheat_coil.setName(f"{name} Reheat Coil")
        else:
            reheat_coil = OsmObject.unwrap(reheat_coil)

        sdk_cls = getattr(openstudio.model, cls.__name__)
        if not cls._takes_availability_schedule:
            return sdk_cls(raw_model, reheat_coil)

        availability_schedule = kwargs.pop("availability_schedule", None)
        if availability_schedule is None:
            availability_schedule = kwargs.pop("schedule", None)
        if availability_schedule is None:
            availability_schedule = raw_model.alwaysOnDiscreteSchedule()
        else:
            availability_schedule = OsmObject.unwrap(availability_schedule)

        return sdk_cls(raw_model, availability_schedule, reheat_coil)

    @property
    def reheat_coil(self) -> OsmObject:
        """Wrapped reheat coil used by this terminal."""
        return wrap(self._os_obj.reheatCoil())


@register_custom_wrapper("AirTerminalSingleDuctVAVReheat")
class AirTerminalSingleDuctVAVReheat(ReheatTerminal):
    pass


@register_custom_wrapper("AirTerminalSingleDuctConstantVolumeReheat")
class AirTerminalSingleDuctConstantVolumeReheat(ReheatTerminal):
    pass


@register_custom_wrapper("AirTerminalSingleDuctVAVHeatAndCoolReheat")
class AirTerminalSingleDuctVAVHeatAndCoolReheat(ReheatTerminal):
    _takes_availability_schedule = False


@register_custom_wrapper("AirTerminalSingleDuctConstantVolumeFourPipeInduction")
class AirTerminalSingleDuctConstantVolumeFourPipeInduction(ReheatTerminal):
    _takes_availability_schedule = False

    @property
    def reheat_coil(self) -> OsmObject:
        """Wrapped heating coil used by this terminal."""
        return wrap(self._os_obj.heatingCoil())
