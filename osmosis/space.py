"""Wrapper for openstudio.model.Space."""
from __future__ import annotations

import openstudio

from .base import OsmObject
from .registry import register_custom_wrapper, wrap
from .space_type import _DHW_FEATURE


@register_custom_wrapper("Space")
class Space(OsmObject):

    @property
    def area(self) -> float:
        """Floor area in square meters."""
        return self._os_obj.floorArea()

    # ------------------------------------------------------------------
    # Read-only load metrics (assigning to these raises AttributeError)
    # ------------------------------------------------------------------

    @property
    def people_count(self) -> float:
        """Design number of people in the space."""
        return self._os_obj.numberOfPeople()

    @property
    def area_per_person(self) -> float:
        """Floor area per person (m^2/person)."""
        return self._os_obj.floorAreaPerPerson()

    @property
    def lighting_power_per_floor_area(self) -> float:
        """Lighting power density (W/m²)."""
        return self._os_obj.lightingPowerPerFloorArea()

    @lighting_power_per_floor_area.setter
    def lighting_power_per_floor_area(self, value: float) -> None:
        """Override this space's lighting power density (W/m²) in place.

        Replaces the space's lighting with a single space-level ``Lights`` load
        at the requested density **without cloning the space type**. The SDK's
        ``setLightingPowerPerFloorArea`` gives each overridden space its own copy
        of the space type in order to strip the inherited lights, which litters
        the model with duplicate space types when applied across many spaces.

        Instead, any lighting inherited from the (shared) space type is first
        pushed down to the space level for every space that uses that type — so
        their totals are unchanged — and then removed from the type. After that
        each space owns its lighting outright, so this one is set to ``value``
        with no new space types created.

        The lighting schedule is preserved (from the space's own lights or its
        space type's), falling back to the model's always-on discrete schedule.
        """
        model = self._os_obj.model()
        schedule = self._existing_lights_schedule() or model.alwaysOnDiscreteSchedule()

        # Detach lighting from the shared space type so overriding this one space
        # does not require a per-space space-type clone.
        self._detach_space_type_lights()

        for lights in list(self._os_obj.lights()):
            lights.remove()

        definition = openstudio.model.LightsDefinition(model)
        definition.setName(f"{self.name} Lights Definition")
        if not definition.setWattsperSpaceFloorArea(float(value)):
            definition.remove()
            raise ValueError(
                f"Could not set lighting power per floor area to {value!r} "
                f"on space {self.name!r}."
            )
        lights = openstudio.model.Lights(definition)
        lights.setName(f"{self.name} Lights")
        lights.setSchedule(schedule)
        lights.setSpace(self._os_obj)

    def _detach_space_type_lights(self) -> None:
        """Move space-type lighting down to the space level, then strip the type.

        Cloning the space type's ``Lights`` onto each of its spaces keeps every
        space's lighting total intact while freeing callers to override any one
        space without cloning the type itself. A no-op when the space has no
        space type or the type carries no lights (nothing to detach). Runs once
        per type: the first override migrates it, later overrides find it empty.
        """
        space_type = OsmObject._optional_value(self._os_obj.spaceType())
        if space_type is None:
            return
        type_lights = list(space_type.lights())
        if not type_lights:
            return

        model = self._os_obj.model()
        for space in space_type.spaces():
            if space.handle() == self._os_obj.handle():
                continue  # this space's lighting is about to be replaced
            for type_light in type_lights:
                moved = type_light.clone(model).to_Lights().get()
                moved.setSpace(space)
        for type_light in type_lights:
            type_light.remove()

    def _existing_lights_schedule(self):
        """The schedule of the space's first scheduled Lights, or its space
        type's, or None. Used to preserve the schedule when re-setting LPD."""
        sources = [self._os_obj.lights()]
        space_type = OsmObject._optional_value(self._os_obj.spaceType())
        if space_type is not None:
            sources.append(space_type.lights())
        for lights_list in sources:
            for lights in lights_list:
                sched = lights.schedule()
                if sched.is_initialized():
                    return sched.get()
        return None

    @property
    def electric_equipment_power_per_floor_area(self) -> float:
        """Electric equipment power density (W/m^2)."""
        return self._os_obj.electricEquipmentPowerPerFloorArea()

    @property
    def outdoor_air(self) -> float:
        """Total design outdoor air flow rate (m^3/s).

        Computed from the assigned DesignSpecificationOutdoorAir together with
        the space's people count, floor area and volume, honouring the spec's
        Outdoor Air Method ("Flow/Person", "Flow/Area", "Flow/Zone",
        "AirChanges/Hour", "Sum" or "Maximum").
        """
        spec = self._outdoor_air_spec()
        if spec is None:
            return 0.0

        per_person = spec.outdoorAirFlowperPerson() * self._os_obj.numberOfPeople()
        per_area = spec.outdoorAirFlowperFloorArea() * self._os_obj.floorArea()
        per_zone = spec.outdoorAirFlowRate()
        ach = spec.outdoorAirFlowAirChangesperHour() * self._os_obj.volume() / 3600.0
        components = [per_person, per_area, per_zone, ach]

        method = spec.outdoorAirMethod()
        if method == "Flow/Person":
            return per_person
        if method == "Flow/Area":
            return per_area
        if method == "Flow/Zone":
            return per_zone
        if method == "AirChanges/Hour":
            return ach
        if method == "Maximum":
            return max(components)
        # "Sum" and any unexpected value fall back to the total.
        return sum(components)

    @property
    def outdoor_air_per_person(self) -> float:
        """Outdoor air flow per person (m^3/s-person), 0.0 when unspecified."""
        spec = self._outdoor_air_spec()
        return spec.outdoorAirFlowperPerson() if spec is not None else 0.0

    @property
    def outdoor_air_per_floor_area(self) -> float:
        """Outdoor air flow per floor area (m^3/s-m^2), 0.0 when unspecified."""
        spec = self._outdoor_air_spec()
        return spec.outdoorAirFlowperFloorArea() if spec is not None else 0.0

    # ------------------------------------------------------------------
    # Load / specification definitions (getter + setter)
    # ------------------------------------------------------------------

    @property
    def people_definition(self):
        """PeopleDefinition for the space's first People load, or None."""
        return self._load_definition("people", "peopleDefinition")

    @people_definition.setter
    def people_definition(self, definition) -> None:
        self._set_load_definition(
            "people", "setPeopleDefinition", openstudio.model.People, definition
        )

    @property
    def lights_definition(self):
        """LightsDefinition for the space's first Lights load, or None."""
        return self._load_definition("lights", "lightsDefinition")

    @lights_definition.setter
    def lights_definition(self, definition) -> None:
        self._set_load_definition(
            "lights", "setLightsDefinition", openstudio.model.Lights, definition
        )

    @property
    def electric_equipment_definition(self):
        """ElectricEquipmentDefinition for the first ElectricEquipment load, or None."""
        return self._load_definition(
            "electricEquipment", "electricEquipmentDefinition"
        )

    @electric_equipment_definition.setter
    def electric_equipment_definition(self, definition) -> None:
        self._set_load_definition(
            "electricEquipment",
            "setElectricEquipmentDefinition",
            openstudio.model.ElectricEquipment,
            definition,
        )

    @property
    def outdoor_air_definition(self):
        """Assigned DesignSpecificationOutdoorAir, or None."""
        return wrap(self._outdoor_air_spec())

    @outdoor_air_definition.setter
    def outdoor_air_definition(self, specification) -> None:
        self._os_obj.setDesignSpecificationOutdoorAir(
            OsmObject.unwrap(specification)
        )

    @property
    def infiltration_definition(self):
        """First SpaceInfiltrationDesignFlowRate assigned to the space, or None."""
        loads = self._os_obj.spaceInfiltrationDesignFlowRates()
        return wrap(loads[0]) if loads else None

    @infiltration_definition.setter
    def infiltration_definition(self, infiltration) -> None:
        OsmObject.unwrap(infiltration).setSpace(self._os_obj)

    # ------------------------------------------------------------------
    # Misc
    # ------------------------------------------------------------------

    @property
    def space_type(self):
        """Assigned SpaceType, or None when no space type is set."""
        return wrap(OsmObject._optional_value(self._os_obj.spaceType()))

    @space_type.setter
    def space_type(self, space_type) -> None:
        self._os_obj.setSpaceType(OsmObject.unwrap(space_type))

    def reset_space_type(self) -> None:
        """Clear the assigned space type."""
        self._os_obj.resetSpaceType()

    @property
    def dhw_w_per_person(self) -> float | None:
        """Service-hot-water design load in W per person.

        Resolved from the space's own ``dhw_w_per_person`` additional property —
        which ``Model.floor_plan`` writes when you assign a SpaceType in the GUI
        — falling back to the assigned :class:`SpaceType`'s
        :attr:`~osmosis.space_type.SpaceType.dhw_load`. ``None`` when neither is
        set. Assigning a value writes the space's additional property; assigning
        ``None`` clears it.
        """
        own = self.additional_properties.get(_DHW_FEATURE)
        if own is not None:
            return float(own)
        st = self.space_type
        return st.dhw_load if st is not None else None

    @dhw_w_per_person.setter
    def dhw_w_per_person(self, value: float | None) -> None:
        props = self.additional_properties
        if value is None:
            if _DHW_FEATURE in props:
                delattr(props, _DHW_FEATURE)
            return
        setattr(props, _DHW_FEATURE, float(value))

    @property
    def thermal_zone(self):
        """The ThermalZone this space belongs to, or None when unassigned."""
        return wrap(OsmObject._optional_value(self._os_obj.thermalZone()))

    @thermal_zone.setter
    def thermal_zone(self, thermal_zone) -> None:
        self._os_obj.setThermalZone(OsmObject.unwrap(thermal_zone))

    def reset_thermal_zone(self) -> None:
        """Clear the assigned thermal zone."""
        self._os_obj.resetThermalZone()

    @property
    def story(self):
        """The BuildingStory this space belongs to, or None when unassigned."""
        return wrap(OsmObject._optional_value(self._os_obj.buildingStory()))

    @story.setter
    def story(self, story) -> None:
        self._os_obj.setBuildingStory(OsmObject.unwrap(story))

    def reset_story(self) -> None:
        """Clear the assigned building story."""
        self._os_obj.resetBuildingStory()

    def polygon_2d(self) -> list[tuple[float, float]]:
        """Get the 2D polygon representation of the space."""
        raw_polygon = self._os_obj.floorPrint()
        return [(point.x(), point.y()) for point in raw_polygon]

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _outdoor_air_spec(self):
        """Return the raw DesignSpecificationOutdoorAir, or None."""
        return OsmObject._optional_value(
            self._os_obj.designSpecificationOutdoorAir()
        )

    def _load_definition(self, loads_method: str, def_getter: str):
        """Return the wrapped definition of the space's first matching load."""
        loads = getattr(self._os_obj, loads_method)()
        if not loads:
            return None
        return wrap(getattr(loads[0], def_getter)())

    def _set_load_definition(
        self, loads_method: str, def_setter: str, load_cls, definition
    ) -> None:
        """Point the space's first matching load at ``definition``.

        When the space has no such load yet, a new one referencing the
        definition is created and assigned to the space.
        """
        raw_def = OsmObject.unwrap(definition)
        loads = getattr(self._os_obj, loads_method)()
        if loads:
            getattr(loads[0], def_setter)(raw_def)
        else:
            load_cls(raw_def).setSpace(self._os_obj)

    def _repr_html_(self) -> str:
        """Rich Jupyter display showing space details."""
        try:
            style = (
                "padding: 10px; border: 1px solid #ddd; "
                "border-radius: 5px;"
            )
            return (
                f"<div style=\"{style}\">"
                f"<strong>Space:</strong> {self.name}<br>"
                f"<em>Floor Area:</em> {self.floor_area:.2f} m^2<br>"
                f"</div>"
            )
        except Exception:
            return super()._repr_html_()
