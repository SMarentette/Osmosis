"""Wrapper for openstudio.model.ThermalZone"""
import openstudio

from .base import OsmObject
from .convert import Area
from .registry import (
    register_custom_wrapper,
    register_snake_alias,
    wrap,
    wrap_collection,
)


@register_custom_wrapper('ThermalZone')
class ThermalZone(OsmObject):

    @property
    def spaces(self) -> list:
        """Wrapped spaces assigned to this thermal zone."""
        return self._wrap_sdk_result(list(self._os_obj.spaces()))

    @property
    def air_loops(self) -> list:
        """Air loops (AirLoopHVAC) serving this zone, in connection order."""
        return wrap_collection(self._os_obj.airLoopHVACs())

    @property
    def level_name(self) -> str | None:
        """Name of the BuildingStory this zone sits on, or None when unset.

        Resolved from the zone's spaces; returns the story name of the first
        space that has one assigned.
        """
        for space in self._os_obj.spaces():
            story = OsmObject._optional_value(space.buildingStory())
            if story is not None:
                return story.nameString() or None
        return None

    @property
    def area(self) -> Area:
        """Total floor area of the zone, with ``.m2`` and ``.ft2`` accessors."""
        return Area(self._os_obj.floorArea())

    @property
    def equipment(self) -> list:
        """Wrapped zone equipment, in the zone's heating/cooling order.

        Defined explicitly because the base wrapper would otherwise treat the
        non-plural name ``equipment`` as a single value and return only the
        first item.
        """
        return wrap_collection(self._os_obj.equipment())

    @property
    def thermostat(self):
        """The zone's ThermostatSetpointDualSetpoint, or None when unset."""
        opt = self._os_obj.thermostatSetpointDualSetpoint()
        return wrap(opt.get()) if opt.is_initialized() else None

    @thermostat.setter
    def thermostat(self, thermostat) -> None:
        """Assign a ThermostatSetpointDualSetpoint to this zone."""
        self._os_obj.setThermostatSetpointDualSetpoint(OsmObject.unwrap(thermostat))

    @property
    def heating_thermostat_schedule(self):
        """The zone's heating setpoint temperature schedule, or None."""
        return self._thermostat_schedule("heatingSetpointTemperatureSchedule")

    @heating_thermostat_schedule.setter
    def heating_thermostat_schedule(self, schedule) -> None:
        """Set the heating setpoint schedule, creating a thermostat if needed."""
        self._ensure_thermostat().setHeatingSetpointTemperatureSchedule(
            OsmObject.unwrap(schedule)
        )

    @property
    def cooling_thermostat_schedule(self):
        """The zone's cooling setpoint temperature schedule, or None."""
        return self._thermostat_schedule("coolingSetpointTemperatureSchedule")

    @cooling_thermostat_schedule.setter
    def cooling_thermostat_schedule(self, schedule) -> None:
        """Set the cooling setpoint schedule, creating a thermostat if needed."""
        self._ensure_thermostat().setCoolingSetpointTemperatureSchedule(
            OsmObject.unwrap(schedule)
        )

    def _thermostat_schedule(self, accessor: str):
        opt = self._os_obj.thermostatSetpointDualSetpoint()
        if not opt.is_initialized():
            return None
        sched = getattr(opt.get(), accessor)()
        return wrap(sched.get()) if sched.is_initialized() else None

    def _ensure_thermostat(self):
        """Return the zone's dual-setpoint thermostat, creating one if absent."""
        opt = self._os_obj.thermostatSetpointDualSetpoint()
        if opt.is_initialized():
            return opt.get()
        thermostat = openstudio.model.ThermostatSetpointDualSetpoint(
            self._os_obj.model()
        )
        self._os_obj.setThermostatSetpointDualSetpoint(thermostat)
        return thermostat

    def outdoor_air_source(self):
        """The component supplying outdoor air to this zone.

        Returns the wrapped AirLoopHVAC serving the zone when it sits on one;
        otherwise the ZoneHVAC equipment that draws its own outdoor air (a
        PTAC, PTHP, four-pipe fan coil, water-to-air heat pump, unit
        ventilator, or energy recovery ventilator). Returns ``None`` when
        nothing supplies outdoor air to the zone.

        When the zone is served by more than one air loop, a list of wrapped
        air loops is returned instead of a single object.
        """
        air_loops = wrap_collection(self._os_obj.airLoopHVACs())
        if air_loops:
            return air_loops[0] if len(air_loops) == 1 else air_loops

        for raw_equipment in self._os_obj.equipment():
            equipment = wrap(raw_equipment)
            if self._introduces_outdoor_air(equipment):
                return equipment
        return None

    @staticmethod
    def _introduces_outdoor_air(equipment) -> bool:
        """True when a ZoneHVAC component brings outdoor air into the zone."""
        if type(equipment).__name__.endswith("EnergyRecoveryVentilator"):
            return True
        # OA-mixer-based equipment (PTAC/PTHP/fan coil/WSHP/unit ventilator)
        # exposes outdoorAirMixerName(); equipment without OA (baseboard,
        # unit heater) does not have the method at all.
        return callable(getattr(OsmObject.unwrap(equipment), "outdoorAirMixerName", None))

    def add_space(self, space):
        """Add a space to this zone"""
        space.thermal_zone = self

    def add_equipment(
        self,
        equipment,
        cooling_priority: int = 1,
        heating_priority: int = 1,
    ) -> "ThermalZone":
        """Add zone HVAC equipment to this zone with explicit priority.

        Priority 1 = first in the ZoneHVAC:EquipmentList — satisfied before any
        lower-priority equipment. Attaching equipment already on this zone
        (e.g. added via ``equipment.add_to_thermal_zone(zone)``) is safe and
        just updates its priority in place.

        Raises:
            ValueError: When OpenStudio rejects the attachment or either
                priority (for example, a priority beyond the zone's current
                equipment count).
        """
        raw_equipment = OsmObject.unwrap(equipment)
        if not raw_equipment.addToThermalZone(self._os_obj):
            raise ValueError(
                f"OpenStudio rejected adding '{raw_equipment.nameString()}' to "
                f"zone '{self._os_obj.nameString()}'."
            )
        if not self._os_obj.setCoolingPriority(raw_equipment, cooling_priority):
            raise ValueError(
                f"OpenStudio rejected cooling priority {cooling_priority} for "
                f"'{raw_equipment.nameString()}'."
            )
        if not self._os_obj.setHeatingPriority(raw_equipment, heating_priority):
            raise ValueError(
                f"OpenStudio rejected heating priority {heating_priority} for "
                f"'{raw_equipment.nameString()}'."
            )
        return self

    def show(self, width="100%") -> None:
        """Render this thermal zone in a Jupyter notebook.

        Draws an interactive, OpenStudio-style SVG with the zone at the bottom
        and every piece of conditioning equipment stacked above it. Each
        equipment card lists all of its components (fans, coils, heat
        exchangers, terminals). The thermostat heating and cooling setpoint
        schedules are always shown — an unset one is flagged in red — along
        with the humidistat schedules when one is present. Plant loops feeding
        a water coil and the air loop feeding a terminal connect with dashed
        links; equipment that draws its own outdoor air is marked as a "Zone
        Loop". Hover a component for a tooltip and click it to pin its IDD
        fields.
        """
        from .zone_diagram import render_thermal_zone
        from ._bridge import display_diagram

        diagram = render_thermal_zone(self._os_obj, width=width)
        display_diagram(diagram._repr_html_())

    def set_sizing_supply_air_temperatures(
        self,
        cooling: float,
        heating: float,
    ) -> OsmObject:
        """Set Sizing:Zone cooling and heating design supply air temperatures."""
        sizing_zone = self.sizing_zone
        sizing_zone.zone_cooling_design_supply_air_temperature_input_method = (
            "SupplyAirTemperature"
        )
        sizing_zone.zone_cooling_design_supply_air_temperature = cooling
        sizing_zone.zone_heating_design_supply_air_temperature_input_method = (
            "SupplyAirTemperature"
        )
        sizing_zone.zone_heating_design_supply_air_temperature = heating
        return sizing_zone

    def set_sequential_cooling_fraction(
        self,
        equipment,
        fraction: float,
    ) -> "ThermalZone":
        """Set this zone's sequential cooling fraction for a zone equipment item."""
        self._os_obj.setSequentialCoolingFraction(
            OsmObject.unwrap(equipment),
            fraction,
        )
        return self

    def set_sequential_heating_fraction(
        self,
        equipment,
        fraction: float,
    ) -> "ThermalZone":
        """Set this zone's sequential heating fraction for a zone equipment item."""
        self._os_obj.setSequentialHeatingFraction(
            OsmObject.unwrap(equipment),
            fraction,
        )
        return self

    def configure_dedicated_outdoor_air_sizing(
        self,
        low_setpoint_temperature: float,
        high_setpoint_temperature: float,
        control_strategy: str,
        heating_maximum_air_flow_fraction: float = 1.0,
    ) -> OsmObject:
        """Configure the zone sizing fields used by a dedicated outdoor air system."""
        sizing_zone = self.sizing_zone
        sizing_zone.account_for_dedicated_outdoor_air_system = True
        sizing_zone.dedicated_outdoor_air_system_control_strategy = control_strategy
        sizing_zone.dedicated_outdoor_air_low_setpoint_temperature_for_design = (
            low_setpoint_temperature
        )
        sizing_zone.dedicated_outdoor_air_high_setpoint_temperature_for_design = (
            high_setpoint_temperature
        )
        sizing_zone.heating_maximum_air_flow_fraction = (
            heating_maximum_air_flow_fraction
        )
        return sizing_zone


# Let ``model.zone`` reach the ThermalZone manager (model.zone.create(...)).
register_snake_alias("zone", "ThermalZone")
