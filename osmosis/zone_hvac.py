"""Wrappers for OpenStudio zone HVAC objects."""

import openstudio

from .base import OsmObject
from .registry import register_custom_wrapper

# Ordered lists of attribute names to probe for each component category.
# The __getattr__ magic on OsmObject resolves these to SDK getter methods,
# returning None when the method is not present on a given type.
_FAN_ATTRS = ("supply_air_fan", "fan", "exhaust_air_fan")
_HEATING_COIL_ATTRS = ("heating_coil", "supplemental_heating_coil")
_COOLING_COIL_ATTRS = ("cooling_coil",)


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

    def _sub_components(self, prefix: str, attrs: tuple) -> list:
        result = []
        for attr in attrs:
            try:
                val = getattr(self, attr)
            except AttributeError:
                continue
            if val is not None and type(val).__name__.startswith(prefix):
                result.append(val)
        return result

    @property
    def fans(self) -> list:
        """All fans on this zone HVAC component."""
        return self._sub_components("Fan", _FAN_ATTRS)

    @property
    def heating_coils(self) -> list:
        """All heating coils on this zone HVAC component."""
        return self._sub_components("CoilHeating", _HEATING_COIL_ATTRS)

    @property
    def cooling_coils(self) -> list:
        """All cooling coils on this zone HVAC component."""
        return self._sub_components("CoilCooling", _COOLING_COIL_ATTRS)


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


@register_custom_wrapper("ZoneHVACEnergyRecoveryVentilator")
class ZoneHVACEnergyRecoveryVentilator(ZoneHVACComponent):
    """Zone ERV with supply fan, exhaust fan, and a heat exchanger.

    ``fans`` returns both the supply and exhaust fans.
    ``heat_exchanger`` is accessible via the normal getter magic.

    Usage::

        erv = model.zone_hvac_energy_recovery_ventilators[0]
        erv.fans          # [FanOnOff(supply), FanOnOff(exhaust)]
        erv.heat_exchanger
    """

    @classmethod
    def _create_raw_for_manager(cls, raw_model, name, kwargs: dict):
        heat_exchanger, supply_air_fan, exhaust_air_fan = cls._required(
            kwargs,
            "heat_exchanger",
            "supply_air_fan",
            "exhaust_air_fan",
        )
        return openstudio.model.ZoneHVACEnergyRecoveryVentilator(
            raw_model,
            heat_exchanger,
            supply_air_fan,
            exhaust_air_fan,
        )


# --- Equipment with a model-only (or model + availability schedule) SDK
# constructor. Registering them as ZoneHVACComponent subclasses gives the
# isinstance check, the inherited fans/heating_coils/cooling_coils accessors,
# and a chainable add_to_thermal_zone. The generic ComponentManager fallback
# builds the raw object, so no _create_raw_for_manager is needed. Pass any
# extra fields as snake_case kwargs to create() and they apply as SDK setters.

@register_custom_wrapper("ZoneHVACBaseboardConvectiveElectric")
class ZoneHVACBaseboardConvectiveElectric(ZoneHVACComponent):
    """Electric convective baseboard (heating only)."""


@register_custom_wrapper("ZoneHVACBaseboardRadiantConvectiveElectric")
class ZoneHVACBaseboardRadiantConvectiveElectric(ZoneHVACComponent):
    """Electric radiant/convective baseboard (heating only)."""


@register_custom_wrapper("ZoneHVACBaseboardRadiantConvectiveWater")
class ZoneHVACBaseboardRadiantConvectiveWater(ZoneHVACComponent):
    """Hot-water radiant/convective baseboard (heating only)."""


@register_custom_wrapper("ZoneHVACCoolingPanelRadiantConvectiveWater")
class ZoneHVACCoolingPanelRadiantConvectiveWater(ZoneHVACComponent):
    """Chilled-water radiant/convective cooling panel (cooling only)."""


@register_custom_wrapper("ZoneHVACDehumidifierDX")
class ZoneHVACDehumidifierDX(ZoneHVACComponent):
    """Packaged DX zone dehumidifier."""


@register_custom_wrapper("ZoneHVACEvaporativeCoolerUnit")
class ZoneHVACEvaporativeCoolerUnit(ZoneHVACComponent):
    """Zone evaporative cooler unit with a supply fan."""


@register_custom_wrapper("ZoneHVACHighTemperatureRadiant")
class ZoneHVACHighTemperatureRadiant(ZoneHVACComponent):
    """High-temperature gas/electric radiant heater (heating only)."""


@register_custom_wrapper("ZoneHVACIdealLoadsAirSystem")
class ZoneHVACIdealLoadsAirSystem(ZoneHVACComponent):
    """Ideal loads air system — meets the zone load with unlimited capacity."""


@register_custom_wrapper("ZoneHVACLowTempRadiantVarFlow")
class ZoneHVACLowTempRadiantVarFlow(ZoneHVACComponent):
    """Low-temperature variable-flow hydronic radiant system.

    ``heating_coil`` (CoilHeatingLowTempRadiantVarFlow) and ``cooling_coil``
    (CoilCoolingLowTempRadiantVarFlow) are both optional — a floor may be
    heating-only, cooling-only, or both. Any coil's control temperature
    schedule must use Temperature-typed ScheduleTypeLimits.
    """

    @classmethod
    def _create_raw_for_manager(cls, raw_model, name, kwargs: dict):
        # Build via the model-only SDK constructor and attach whichever coils
        # were supplied; the 4-arg constructor would force a cooling coil.
        schedule = cls._schedule(raw_model, kwargs)
        radiant = openstudio.model.ZoneHVACLowTempRadiantVarFlow(raw_model)
        radiant.setAvailabilitySchedule(schedule)
        heating_coil = kwargs.pop("heating_coil", None)
        if heating_coil is not None:
            radiant.setHeatingCoil(OsmObject.unwrap(heating_coil))
        cooling_coil = kwargs.pop("cooling_coil", None)
        if cooling_coil is not None:
            radiant.setCoolingCoil(OsmObject.unwrap(cooling_coil))
        return radiant


@register_custom_wrapper("ZoneHVACTerminalUnitVariableRefrigerantFlow")
class ZoneHVACTerminalUnitVariableRefrigerantFlow(ZoneHVACComponent):
    """VRF indoor terminal unit (fan + DX heating/cooling coils).

    ``create()`` accepts an optional ``fan=`` (any HVACComponent — typically a
    FanSystemModel from ``model.fan_system_model.create()``) and optional
    ``cooling_coil=`` / ``heating_coil=`` (CoilCoolingDXVariableRefrigerantFlow /
    CoilHeatingDXVariableRefrigerantFlow). Any of the three left unset falls
    back to OpenStudio's own default for that piece. Passing none of them uses
    the SDK's plain single-argument constructor.
    """

    @classmethod
    def _create_raw_for_manager(cls, raw_model, name, kwargs: dict):
        fan = kwargs.pop("fan", None)
        cooling_coil = kwargs.pop("cooling_coil", None)
        heating_coil = kwargs.pop("heating_coil", None)

        if fan is None and cooling_coil is None and heating_coil is None:
            return openstudio.model.ZoneHVACTerminalUnitVariableRefrigerantFlow(
                raw_model
            )

        cooling_coil = (
            openstudio.model.CoilCoolingDXVariableRefrigerantFlow(raw_model)
            if cooling_coil is None
            else OsmObject.unwrap(cooling_coil)
        )
        heating_coil = (
            openstudio.model.CoilHeatingDXVariableRefrigerantFlow(raw_model)
            if heating_coil is None
            else OsmObject.unwrap(heating_coil)
        )
        fan = (
            openstudio.model.FanSystemModel(raw_model)
            if fan is None
            else OsmObject.unwrap(fan)
        )
        return openstudio.model.ZoneHVACTerminalUnitVariableRefrigerantFlow(
            raw_model, cooling_coil, heating_coil, fan
        )


@register_custom_wrapper("ZoneHVACUnitVentilator")
class ZoneHVACUnitVentilator(ZoneHVACComponent):
    """Unit ventilator with a supply fan and optional heating/cooling coils."""


# --- Equipment whose SDK constructor needs more than a schedule.

@register_custom_wrapper("ZoneHVACLowTemperatureRadiantElectric")
class ZoneHVACLowTemperatureRadiantElectric(ZoneHVACComponent):
    """Low-temperature electric radiant system (heating only)."""

    @classmethod
    def _create_raw_for_manager(cls, raw_model, name, kwargs: dict):
        schedule = cls._schedule(raw_model, kwargs)
        heating_temperature_schedule = (
            kwargs.pop("heating_temperature_schedule", None)
            or kwargs.pop("heating_setpoint_temperature_schedule", None)
        )
        if heating_temperature_schedule is None:
            raise TypeError(
                f"{cls.__name__}.create() missing required kwarg: "
                "heating_temperature_schedule"
            )
        return openstudio.model.ZoneHVACLowTemperatureRadiantElectric(
            raw_model,
            schedule,
            OsmObject.unwrap(heating_temperature_schedule),
        )


@register_custom_wrapper("ZoneHVACLowTempRadiantConstFlow")
class ZoneHVACLowTempRadiantConstFlow(ZoneHVACComponent):
    """Low-temperature constant-flow hydronic radiant system.

    Requires prebuilt ``heating_coil`` and ``cooling_coil`` (their water
    temperature schedules must use Temperature-typed ScheduleTypeLimits).
    Optional ``hydronic_tubing_length`` sets the tube length in metres.
    """

    @classmethod
    def _create_raw_for_manager(cls, raw_model, name, kwargs: dict):
        schedule = cls._schedule(raw_model, kwargs)
        heating_coil, cooling_coil = cls._required(
            kwargs, "heating_coil", "cooling_coil"
        )
        length = kwargs.pop("hydronic_tubing_length", None)
        ctor = openstudio.model.ZoneHVACLowTempRadiantConstFlow
        if length is None:
            try:
                return ctor(raw_model, schedule, heating_coil, cooling_coil)
            except TypeError:
                length = 100.0
        return ctor(raw_model, schedule, heating_coil, cooling_coil, length)
