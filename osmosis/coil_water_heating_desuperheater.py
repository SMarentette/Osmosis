"""Wrapper for openstudio.model.CoilWaterHeatingDesuperheater."""

from __future__ import annotations

import warnings

import openstudio

from .base import OsmObject
from .registry import register_custom_wrapper


def _tank_setpoint_schedule(raw_tank):
    """Setpoint schedule of a mixed or stratified water heater, or None."""
    for getter in ("setpointTemperatureSchedule", "heater1SetpointTemperatureSchedule"):
        if hasattr(raw_tank, getter):
            return getattr(raw_tank, getter)()
    return None


@register_custom_wrapper("CoilWaterHeatingDesuperheater")
class CoilWaterHeatingDesuperheater(OsmObject):
    """Heat-reclaim coil that moves condenser heat into a water heater tank.

    Two things the SDK insists on and this wrapper handles:

    * The constructor takes a setpoint temperature schedule, and that schedule
      must carry ``Temperature`` type limits — the always-on schedules other
      component types default to are rejected. Pass
      ``setpoint_temperature_schedule=``, or a plain ``setpoint_temperature=``
      in C and the schedule gets built for you (default
      ``DEFAULT_SETPOINT_TEMPERATURE``).
    * The coil never joins a plant loop itself. It rejects heat into a water
      heater (``heat_rejection_target=`` / ``add_to_heat_rejection_target()``),
      and that tank is the object that goes on the loop.

    One EnergyPlus rule this wrapper warns about rather than enforcing: reclaim
    only runs while the tank is below the coil's *cut-in* temperature (setpoint
    minus dead band), so the tank's own setpoint has to sit below that cut-in or
    E+ disables the coil for the whole run. With the default 5 K dead band, a tank
    held at 27 C needs a coil setpoint above 32 C.

    ```python
    tank = model.water_heater_mixed.create(name="Pool Tank")
    pool_loop.add_supply(tank)
    desuper = model.coil_water_heating_desuperheater.create(
        name="AHU-1 Desuperheater",
        heating_source=dx_coil,
        heat_rejection_target=tank,
        setpoint_temperature=35.0,   # cut-in 30 C, above the 27 C tank setpoint
    )
    ```
    """

    # Reclaim is available up to this water temperature. A high setpoint means
    # "take whatever condenser heat is going"; lower it to cap the water temp.
    DEFAULT_SETPOINT_TEMPERATURE = 60.0

    _TARGET_KWARGS = ("heat_rejection_target", "water_heater", "tank")

    @classmethod
    def _create_raw_for_manager(cls, raw_model, name, kwargs: dict):
        schedule = cls._setpoint_schedule(raw_model, name, kwargs)
        try:
            raw = openstudio.model.CoilWaterHeatingDesuperheater(raw_model, schedule)
        except Exception as exc:
            # The SDK validates the schedule's type limits in the constructor and
            # throws a bare SystemError through SWIG; say what it actually wants.
            raise ValueError(
                f"OpenStudio refused schedule '{schedule.nameString()}' as the "
                "setpoint temperature schedule: this field needs Temperature type "
                'limits (model.create_constant_schedule(..., unit_type="Temperature")). '
                "Pass setpoint_temperature=<C> to have one built instead."
            ) from exc

        target = None
        for key in cls._TARGET_KWARGS:
            if kwargs.get(key) is not None:
                target = kwargs.pop(key)
                break
        if target is not None:
            raw_target = OsmObject.unwrap(target)
            if not raw.addToHeatRejectionTarget(raw_target):
                raw.remove()
                raise ValueError(
                    "OpenStudio rejected "
                    f"{raw_target.iddObjectType().valueDescription()} "
                    f"'{raw_target.nameString()}' as this desuperheater's heat "
                    "rejection target — it must be a water heater "
                    "(model.water_heater_mixed / model.water_heater_stratified)."
                )
            # create() applies the remaining kwargs after this returns, so read a
            # caller-supplied dead band rather than the constructor default.
            cls._warn_if_tank_setpoint_disables_reclaim(
                raw,
                raw_target,
                dead_band=kwargs.get("dead_band_temperature_difference"),
                name=name,
            )

        return raw

    @classmethod
    def _setpoint_schedule(cls, raw_model, name, kwargs: dict):
        """Raw Temperature schedule for the setpoint field, built if needed."""
        schedule = kwargs.pop("setpoint_temperature_schedule", None)
        if schedule is None:
            schedule = kwargs.pop("schedule", None)
        if schedule is not None:
            return OsmObject.unwrap(schedule)

        from .model import Model
        from .schedules import create_constant_schedule

        value = kwargs.pop("setpoint_temperature", cls.DEFAULT_SETPOINT_TEMPERATURE)
        schedule_name = kwargs.pop(
            "schedule_name",
            f"{name} Setpoint Temperature" if name else "Desuperheater Setpoint Temperature",
        )
        return OsmObject.unwrap(
            create_constant_schedule(
                Model(raw_model),
                schedule_name,
                value,
                unit_type="Temperature",
            )
        )

    @classmethod
    def _warn_if_tank_setpoint_disables_reclaim(
        cls, raw_coil, raw_tank, dead_band=None, name=None
    ):
        """Warn when the tank setpoint would keep this coil switched off.

        EnergyPlus reclaims only while the tank sits below the coil's cut-in
        temperature (setpoint minus dead band). A tank held at or above that
        cut-in disables the coil for the entire run — reported as a mid-run
        warning buried in eplusout.err, so say it here while it can still be fixed.
        Only checked when both temperatures are constant schedules.
        """
        coil_setpoint = cls._constant_value(raw_coil.setpointTemperatureSchedule())
        tank_setpoint = cls._constant_value(_tank_setpoint_schedule(raw_tank))
        if coil_setpoint is None or tank_setpoint is None:
            return

        if dead_band is None:
            dead_band = raw_coil.deadBandTemperatureDifference()
        cut_in = coil_setpoint - float(dead_band)
        if tank_setpoint < cut_in:
            return

        label = name or raw_coil.nameString()
        warnings.warn(
            f"EnergyPlus will disable desuperheater '{label}': its cut-in "
            f"temperature ({cut_in:g} C = setpoint {coil_setpoint:g} C - dead band "
            f"{float(dead_band):g} K) is at or below the {raw_tank.nameString()!r} "
            f"setpoint ({tank_setpoint:g} C). Raise setpoint_temperature above "
            f"{tank_setpoint + float(dead_band):g} C, or lower the tank setpoint.",
            stacklevel=3,
        )

    @staticmethod
    def _constant_value(schedule) -> float | None:
        """Value of a constant schedule, or None for anything else (incl. unset)."""
        schedule = OsmObject._optional_value(schedule)
        if schedule is None:
            return None
        constant = schedule.to_ScheduleConstant()
        return constant.get().value() if constant.is_initialized() else None

    def add_to_heat_rejection_target(self, target) -> "CoilWaterHeatingDesuperheater":
        """Reject reclaimed heat into a water heater tank. Returns self."""
        raw_target = OsmObject.unwrap(target)
        if not self._os_obj.addToHeatRejectionTarget(raw_target):
            raise ValueError(
                "OpenStudio rejected "
                f"{raw_target.iddObjectType().valueDescription()} "
                f"'{raw_target.nameString()}' as this desuperheater's heat "
                "rejection target — it must be a water heater "
                "(model.water_heater_mixed / model.water_heater_stratified)."
            )
        self._warn_if_tank_setpoint_disables_reclaim(self._os_obj, raw_target)
        return self

    @property
    def setpoint_temperature(self) -> float | None:
        """Setpoint value in C, or None when the schedule isn't a constant."""
        return self._constant_value(self._os_obj.setpointTemperatureSchedule())

    @setpoint_temperature.setter
    def setpoint_temperature(self, value: float) -> None:
        schedule = self._os_obj.setpointTemperatureSchedule()
        constant = schedule.to_ScheduleConstant()
        if constant.is_initialized():
            constant.get().setValue(value)
            return

        from .model import Model
        from .schedules import create_constant_schedule

        self._os_obj.setSetpointTemperatureSchedule(
            OsmObject.unwrap(
                create_constant_schedule(
                    Model(self._os_obj.model()),
                    f"{self._os_obj.nameString()} Setpoint Temperature",
                    value,
                    unit_type="Temperature",
                )
            )
        )
