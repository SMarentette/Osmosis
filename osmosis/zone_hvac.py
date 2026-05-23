"""Wrappers for OpenStudio zone HVAC objects."""

import openstudio

from .base import OsmObject
from .registry import register_custom_wrapper


class ZoneHVACComponent(OsmObject):
    """Common helpers for zone HVAC equipment wrappers."""

    @classmethod
    def _schedule(cls, raw_model, kwargs: dict):
        return OsmObject.unwrap(
            kwargs.pop("availability_schedule", None)
            or raw_model.alwaysOnDiscreteSchedule()
        )

    @classmethod
    def _required(cls, kwargs: dict, *names: str):
        values = []
        missing = []
        for name in names:
            value = kwargs.pop(name, None)
            if value is None:
                missing.append(name)
            else:
                values.append(OsmObject.unwrap(value))
        if missing:
            raise TypeError(
                f"{cls.__name__}.create() missing required kwarg(s): "
                f"{', '.join(missing)}"
            )
        return values

    def add_to_thermal_zone(self, zone) -> "ZoneHVACComponent":
        """Add this equipment to a thermal zone and return self."""
        self._os_obj.addToThermalZone(OsmObject.unwrap(zone))
        return self


@register_custom_wrapper("ZoneHVACUnitHeater")
class ZoneHVACUnitHeater(ZoneHVACComponent):
    @classmethod
    def _create_raw_for_manager(cls, raw_model, name, kwargs: dict):
        schedule = cls._schedule(raw_model, kwargs)
        fan, heating_coil = cls._required(kwargs, "fan", "heating_coil")
        return openstudio.model.ZoneHVACUnitHeater(
            raw_model,
            schedule,
            fan,
            heating_coil,
        )


@register_custom_wrapper("ZoneHVACBaseboardConvectiveWater")
class ZoneHVACBaseboardConvectiveWater(ZoneHVACComponent):
    @classmethod
    def _create_raw_for_manager(cls, raw_model, name, kwargs: dict):
        schedule = cls._schedule(raw_model, kwargs)
        heating_coil = kwargs.pop("heating_coil", None) or kwargs.pop("coil", None)
        if heating_coil is None:
            raise TypeError(
                f"{cls.__name__}.create() missing required kwarg: heating_coil"
            )
        return openstudio.model.ZoneHVACBaseboardConvectiveWater(
            raw_model,
            schedule,
            OsmObject.unwrap(heating_coil),
        )


@register_custom_wrapper("ZoneHVACFourPipeFanCoil")
class ZoneHVACFourPipeFanCoil(ZoneHVACComponent):
    @classmethod
    def _create_raw_for_manager(cls, raw_model, name, kwargs: dict):
        schedule = cls._schedule(raw_model, kwargs)
        fan, cooling_coil, heating_coil = cls._required(
            kwargs,
            "fan",
            "cooling_coil",
            "heating_coil",
        )
        return openstudio.model.ZoneHVACFourPipeFanCoil(
            raw_model,
            schedule,
            fan,
            cooling_coil,
            heating_coil,
        )


@register_custom_wrapper("ZoneHVACPackagedTerminalAirConditioner")
class ZoneHVACPackagedTerminalAirConditioner(ZoneHVACComponent):
    @classmethod
    def _create_raw_for_manager(cls, raw_model, name, kwargs: dict):
        schedule = cls._schedule(raw_model, kwargs)
        fan = kwargs.pop("fan", None) or kwargs.pop("supply_air_fan", None)
        heating_coil = kwargs.pop("heating_coil", None)
        cooling_coil = kwargs.pop("cooling_coil", None)
        missing = [
            key
            for key, value in (
                ("fan", fan),
                ("heating_coil", heating_coil),
                ("cooling_coil", cooling_coil),
            )
            if value is None
        ]
        if missing:
            raise TypeError(
                f"{cls.__name__}.create() missing required kwarg(s): "
                f"{', '.join(missing)}"
            )
        return openstudio.model.ZoneHVACPackagedTerminalAirConditioner(
            raw_model,
            schedule,
            OsmObject.unwrap(fan),
            OsmObject.unwrap(heating_coil),
            OsmObject.unwrap(cooling_coil),
        )


@register_custom_wrapper("ZoneHVACPackagedTerminalHeatPump")
class ZoneHVACPackagedTerminalHeatPump(ZoneHVACComponent):
    @classmethod
    def _create_raw_for_manager(cls, raw_model, name, kwargs: dict):
        schedule = cls._schedule(raw_model, kwargs)
        fan, heating_coil, cooling_coil, supplemental_heating_coil = cls._required(
            kwargs,
            "fan",
            "heating_coil",
            "cooling_coil",
            "supplemental_heating_coil",
        )
        return openstudio.model.ZoneHVACPackagedTerminalHeatPump(
            raw_model,
            schedule,
            fan,
            heating_coil,
            cooling_coil,
            supplemental_heating_coil,
        )


@register_custom_wrapper("ZoneHVACWaterToAirHeatPump")
class ZoneHVACWaterToAirHeatPump(ZoneHVACComponent):
    @classmethod
    def _create_raw_for_manager(cls, raw_model, name, kwargs: dict):
        schedule = cls._schedule(raw_model, kwargs)
        fan, heating_coil, cooling_coil, supplemental_heating_coil = cls._required(
            kwargs,
            "fan",
            "heating_coil",
            "cooling_coil",
            "supplemental_heating_coil",
        )
        return openstudio.model.ZoneHVACWaterToAirHeatPump(
            raw_model,
            schedule,
            fan,
            heating_coil,
            cooling_coil,
            supplemental_heating_coil,
        )
