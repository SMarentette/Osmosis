"""Wrapper for openstudio.model.Model"""
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeVar, overload

import openstudio

from .base import OsmObject
from .registry import get_wrapper_for_snake, resolve_sdk_class, wrap, wrap_collection
from .manager import ComponentManager, _names_match
from .space_type import SpaceType
from .default_schedule_set import DefaultScheduleSet
from .people_definition import PeopleDefinition
from .lights_definition import LightsDefinition
from .electric_equipment_definition import ElectricEquipmentDefinition
from .people import People
from .lights import Lights
from .electric_equipment import ElectricEquipment

if TYPE_CHECKING:
    from .plant_loop import PlantLoop
    from ._diagram_gallery import DiagramCollection
    from .standards.templates import SpaceTemplate, VentilationTemplate
    from .construction_set import DefaultConstructionSet
    from .construction import Construction
    from .infiltration import InfiltrationStandard
    from .weather_file import WeatherFile
    from .building import Building
    from .utility_cost import UtilityCost

# Lets get_by_name(SomeWrapper, ...) be typed as returning SomeWrapper.
_T = TypeVar("_T", bound=OsmObject)


class Model(OsmObject):

    @classmethod
    def new(cls) -> "Model":
        return cls(openstudio.model.Model())

    @classmethod
    def load(cls, path: str | Path) -> "Model":
        """Load model from an OSM file"""
        translator = openstudio.osversion.VersionTranslator()
        os_model = translator.loadModel(openstudio.toPath(str(path)))
        if os_model.is_initialized():
            model = cls(os_model.get())
            model._path = str(path)
            return model
        raise ValueError(f"Could not load model from {path}")

    def clone(self) -> "Model":
        """Return a deep, independent copy of this model.

        The clone shares no objects with the original, so mutating one leaves
        the other untouched — useful for running a base model through several
        variants (e.g. one per DCV method) without re-loading it each time::

            for dcv_type in dcv_types:
                variant = model.clone()
                apply_dcv(variant, dcv_type)
                run(variant)
        """
        cloned = self._os_obj.clone(True).to_Model()
        return Model(cloned)

    @property
    def building(self) -> "Building":
        """The model's Building singleton, wrapped as a typed Building object."""
        from .building import Building
        from .registry import wrap
        return wrap(self._os_obj.getBuilding())  # type: ignore[return-value]

    @property
    def name(self) -> str | None:
        """The building's name.

        An OpenStudio ``Model`` itself is unnamed (its ``name()`` is the
        Workspace accessor that takes a handle); by convention the model's name
        is the ``Building`` object's name, which this gets and sets.
        """
        try:
            value = self._os_obj.getBuilding().nameString().strip()
        except Exception:
            return None
        return value or None

    @name.setter
    def name(self, value: str) -> None:
        self._os_obj.getBuilding().setName(value)

    def save(self, path: str | Path, overwrite: bool = False):
        """Save model to an OSM file."""
        return self._os_obj.save(openstudio.toPath(str(path)), overwrite)

    def save_as(self, path: str | Path):
        """Save model to an OSM file without overwriting existing files.

        Args:
            path: Path to save the OSM file to

        Raises:
            RuntimeError: If the file already exists
        """
        import os
        if os.path.exists(path):
            raise RuntimeError(f"File already exists: {path}")
        return self.save(path, overwrite=False)

    def add_space_type(self, name: str | None = None,
                       template: SpaceType | None = None) -> SpaceType:
        """Create a new SpaceType in the model.

        Args:
            name: Optional name for the space type
            template: Optional template space type to copy properties from

        Returns:
            SpaceType: The new space type
        """
        if template:
            # Spacetype coming from a different model, clone it
            cloned_obj = template._os_obj.clone(self._os_obj)
            space_type_optional = cloned_obj.to_SpaceType()
            if space_type_optional.is_initialized():
                cloned_space_type = space_type_optional.get()
                space_type = SpaceType(cloned_space_type)
                if name:
                    space_type.name = name
                return space_type
            else:
                raise ValueError("Failed to clone space type")
        else:
            # Create empty space type
            space_type = SpaceType(openstudio.model.SpaceType(self._os_obj))
            if name:
                space_type.name = name
            return space_type

    def create_daily_schedule(
        self,
        name: str,
        hours: int,
    ) -> ScheduleRuleset:
        """Create a fractional daily ScheduleRuleset."""
        from .schedules import create_daily_schedule

        return create_daily_schedule(self, name, hours)

    def create_ruleset_schedule(
        self,
        name: str,
        default_value: float = 0.0,
        *,
        unit_type: str | None = None,
        lower_limit_value: float | None = 0.0,
        upper_limit_value: float | None = 1.0,
        numeric_type: str = "Continuous",
    ) -> ScheduleRuleset:
        """Create a ScheduleRuleset with a constant default day value."""
        from .schedules import create_ruleset_schedule

        return create_ruleset_schedule(
            self,
            name,
            default_value,
            unit_type=unit_type,
            lower_limit_value=lower_limit_value,
            upper_limit_value=upper_limit_value,
            numeric_type=numeric_type,
        )

    def create_constant_schedule(
        self,
        name: str,
        value: float,
        *,
        unit_type: str | None = None,
        lower_limit_value: float | None = None,
        upper_limit_value: float | None = None,
        numeric_type: str = "Continuous",
    ):
        """Create a constant schedule with optional schedule type limits."""
        from .schedules import create_constant_schedule

        return create_constant_schedule(
            self,
            name,
            value,
            unit_type=unit_type,
            lower_limit_value=lower_limit_value,
            upper_limit_value=upper_limit_value,
            numeric_type=numeric_type,
        )

    def load_space_templates(
        self,
        templates: "SpaceTemplate | list[SpaceTemplate]",
        *,
        display_names=None,
        sb_10: bool = False,
        name: str | None = None,
        schedule_set: DefaultScheduleSet | None = None,
    ) -> "SpaceType | list[SpaceType]":
        """Create one or more SpaceTypes from standard-scoped space templates.

        Idempotent by name: a SpaceType that already exists by the target name
        is reused, so re-running a load cell won't create "… 1"/"… 2" copies.

        Args:
            templates: A ``SpaceTemplate`` (e.g.
                ``SpaceTemplateStandards.NECB_2020.DWELLING_UNIT``) or a list of
                them. Each template carries its own standard.
            display_names: Optional name(s) for the created SpaceType(s) — a
                single string or a list parallel to ``templates``. Omit to name
                each after its catalog template.
            sb_10: NECB only — override lighting power density from the SB-10
                table when a fuzzy match scores above threshold.
            name: Convenience alias for ``display_names`` for a single template.
            schedule_set: A ``DefaultScheduleSet`` to set as each new
                SpaceType's default schedule set.

        Returns:
            The created ``SpaceType``, or a list when a list of templates was
            supplied.
        """
        from .standards.loader import load_space_templates

        return load_space_templates(
            self,
            templates,
            display_names=display_names,
            sb_10=sb_10,
            name=name,
            schedule_set=schedule_set,
        )

    # Singular alias (accepts one template or a list).
    load_space_template = load_space_templates

    def load_ventilation_templates(
        self,
        templates: "VentilationTemplate | list[VentilationTemplate]",
        *,
        display_names=None,
        name: str | None = None,
    ):
        """Create DesignSpecificationOutdoorAir spec(s) from ASHRAE 62.1 rates.

        Idempotent by name: an existing spec with the target name is reused, so
        re-running a load cell won't create "… 1"/"… 2" duplicates.

        Args:
            templates: A ``VentilationTemplate`` (e.g.
                ``VentilationStandard.ASHRAE_62_1_2019.OFFICES_OFFICE_SPACE``)
                or a list of them. Each template carries its own 62.1 edition.
            display_names: Optional name(s) for the created spec(s) — a single
                string or a list parallel to ``templates``. Omit to name each
                after its catalog template.
            name: Convenience alias for ``display_names`` for a single template.

        Returns:
            The created ``DesignSpecificationOutdoorAir``, or a list when a list
            of templates was supplied. Assign one with
            ``space.outdoor_air_definition = spec``.
        """
        from .standards.loader import load_ventilation_templates

        return load_ventilation_templates(
            self, templates, display_names=display_names, name=name
        )

    # Singular alias (accepts one template or a list).
    load_ventilation_template = load_ventilation_templates

    def create_schedule_set(
        self,
        name: str,
        schedules,
    ) -> DefaultScheduleSet:
        """Create a DefaultScheduleSet from a list of ``ScheduleTemplates``.

        Each schedule is built (or reused by name) and assigned to the matching
        slot by its catalog category. Schedules without a slot (Fan, Thermostat,
        Processes) are still created but left unassigned. Idempotent by name: an
        existing set with this name is returned unchanged (no duplicate).
        """
        from .standards.loader import create_schedule_set

        return create_schedule_set(self, name, schedules)

    def add_schedule(self, schedules):
        """Build ScheduleRuleset(s) from one or more ``ScheduleTemplates``.

        Idempotent by name: a schedule already in the model is reused rather
        than duplicated, so calling this twice won't create copies. Example::

            model.add_schedule(ScheduleTemplates.NECB_A_SERVICE_WATER_HEATING)

        Args:
            schedules: A ``ScheduleTemplates`` member or a list of them.

        Returns:
            The created/reused ``ScheduleRuleset``, or a list when a list was
            supplied.
        """
        from .standards.loader import add_schedule

        return add_schedule(self, schedules)

    # Plural alias (accepts one template or a list).
    add_schedules = add_schedule

    def create_construction_set(
        self,
        prefix: str,
        *,
        wall_r_value_ip: float | None = None,
        roof_r_value_ip: float | None = None,
        floor_r_value_ip: float | None = None,
        window_u_value_ip: float | None = None,
        window_shgc: float | None = None,
        name: str | None = None,
    ) -> "DefaultConstructionSet":
        """Build a DefaultConstructionSet from simple IP performance targets.

        Opaque surfaces are real two-layer mass constructions: a structural
        gypsum face layer plus StandardOpaqueMaterial insulation whose thickness
        is solved so the assembly's total thermal resistance equals the target
        R-value (matching the input well within 2%). Windows use a
        SimpleGlazingSystem material that directly accepts U-factor and SHGC,
        ensuring the simulation reports values matching the inputs. Only the
        exterior defaults are set. Each provided
        value is named ``"{prefix} R-{r:g} {Surface}"`` — e.g. ``"Office R-33
        Wall"`` — and the window ``"{prefix} U-{u:g} SHGC-{shgc:g} Window"``.

        Every field is optional; a ``None`` simply leaves that surface type
        undefined. Windows are all-or-nothing (need both U-factor and SHGC).
        Idempotent by name: a set named ``prefix`` (or ``name``) is reused.

        Args:
            prefix: Names the set and prefixes each construction (e.g. "Office").
            wall_r_value_ip: Exterior wall R-value, ft²·h·°F/Btu.
            roof_r_value_ip: Exterior roof R-value, ft²·h·°F/Btu.
            floor_r_value_ip: Exterior floor R-value, ft²·h·°F/Btu.
            window_u_value_ip: Window U-factor, Btu/(ft²·h·°F).
            window_shgc: Window solar heat gain coefficient, 0..1.
            name: Construction-set name; defaults to ``prefix``.

        Returns:
            The created (or reused) :class:`~osmosis.DefaultConstructionSet`.
            Call ``.assign_to(spaces)`` to apply it.
        """
        from .construction_set import create_construction_set

        return create_construction_set(
            self,
            prefix,
            wall_r_value_ip=wall_r_value_ip,
            roof_r_value_ip=roof_r_value_ip,
            floor_r_value_ip=floor_r_value_ip,
            window_u_value_ip=window_u_value_ip,
            window_shgc=window_shgc,
            name=name,
        )

    def add_opaque_construction(
        self,
        name: str,
        *,
        thermal_resistance: float,
        roughness: str = "MediumRough",
    ) -> "Construction":
        """Create a single-layer massless opaque construction (SI thermal R).

        Lower-level, per-surface SI counterpart to
        :meth:`create_construction_set`. Returns the wrapped
        :class:`~osmosis.construction.Construction`; call ``.assign_to(surface)``
        to apply it. See :func:`osmosis.construction.add_opaque_construction`.
        """
        from .construction import add_opaque_construction

        return add_opaque_construction(
            self, name, thermal_resistance=thermal_resistance, roughness=roughness
        )

    def add_glazing_construction(
        self,
        name: str,
        *,
        u_factor: float,
        shgc: float,
    ) -> "Construction":
        """Create a single-layer SimpleGlazing construction (SI U-factor).

        Lower-level, per-sub-surface SI counterpart to
        :meth:`create_construction_set`. Returns the wrapped
        :class:`~osmosis.construction.Construction`; call ``.assign_to(sub)`` to
        apply it. See :func:`osmosis.construction.add_glazing_construction`.
        """
        from .construction import add_glazing_construction

        return add_glazing_construction(self, name, u_factor=u_factor, shgc=shgc)

    def climate_zone_values(self) -> list[str]:
        """Return the climate-zone string values declared on the model.

        Reads ``ClimateZones.climateZones()`` and returns each zone's ``value()``
        (e.g. ``"5"``, ``"7A"``), so callers can resolve a model's climate zone
        without touching the OpenStudio SDK directly.
        """
        zones = self._os_obj.getClimateZones()
        return [zone.value() for zone in zones.climateZones()]

    def set_infiltration_standard(
        self,
        standard: "InfiltrationStandard",
        *,
        include_roofs: bool | None = None,
        ground_floor: str | None = None,
    ) -> dict:
        """Apply an infiltration standard's air-leakage rate to every space.

        Sets a ``SpaceInfiltrationDesignFlowRate`` on each space (replacing any
        existing infiltration) and returns a summary dict with the resolved
        rates (``IAWG``, ``I75``), envelope area ``S``, above-grade area ``A``,
        the OpenStudio design rate/method, and a per-space breakdown.

        Args:
            standard: An ``InfiltrationStandard`` member.
            include_roofs: Override whether roofs count toward the leakage area;
                defaults to the standard's value.
            ground_floor: Building-story name to treat as the ground floor;
                auto-detected when omitted.
        """
        from .infiltration import set_infiltration_standard

        return set_infiltration_standard(
            self, standard, include_roofs=include_roofs, ground_floor=ground_floor
        )

    def add_people(
        self,
        definition: PeopleDefinition,
        name: str | None = None,
    ) -> People:
        people = People(openstudio.model.People(definition.raw))
        if name:
            people.name = name
        return people

    def add_lights(
        self,
        definition: LightsDefinition,
        name: str | None = None,
    ) -> Lights:
        lights = Lights(openstudio.model.Lights(definition.raw))
        if name:
            lights.name = name
        return lights

    def add_electric_equipment(
        self,
        definition: ElectricEquipmentDefinition,
        name: str | None = None,
    ) -> ElectricEquipment:
        equipment = ElectricEquipment(
            openstudio.model.ElectricEquipment(definition.raw)
        )
        if name:
            equipment.name = name
        return equipment

    def add_exterior_lights(
        self,
        design_level_w: float,
        name: str | None = None,
        *,
        control_option: str = "AstronomicalClock",
        end_use_subcategory: str = "Exterior Lighting",
        schedule=None,
    ) -> OsmObject:
        """Create an ExteriorLights load driven at a fixed design level (W).

        Builds an ``ExteriorLightsDefinition`` at ``design_level_w`` watts and an
        ``ExteriorLights`` that references it. The lights run on ``schedule``
        when supplied (an Osmosis or raw SDK schedule), otherwise on the model's
        always-on discrete schedule.

        Args:
            design_level_w: Installed exterior lighting power, in watts.
            name: Name for the ExteriorLights; its definition is named
                ``"<name> Definition"``. Omit to keep the SDK defaults.
            control_option: ``"AstronomicalClock"`` or ``"ScheduleNameOnly"``.
            end_use_subcategory: End-use subcategory tag used in reporting.
            schedule: Schedule controlling the lights; defaults to always-on.

        Returns:
            The wrapped ExteriorLights object.
        """
        definition = openstudio.model.ExteriorLightsDefinition(self._os_obj)
        definition.setDesignLevel(float(design_level_w))
        if name:
            definition.setName(f"{name} Definition")

        if schedule is None:
            raw_schedule = self._os_obj.alwaysOnDiscreteSchedule()
        else:
            raw_schedule = OsmObject.unwrap(schedule)

        lights = openstudio.model.ExteriorLights(definition, raw_schedule)
        if name:
            lights.setName(name)
        lights.setControlOption(control_option)
        lights.setEndUseSubcategory(end_use_subcategory)
        return wrap(lights)

    @property
    def weather_file(self) -> "WeatherFile | None":
        """Return the model's WeatherFile, or None if not set."""
        from .weather_file import WeatherFile

        opt = self._os_obj.weatherFile()
        if not opt.is_initialized():
            return None
        return WeatherFile(opt.get())

    def set_weather_file(self, epw_path: str | Path) -> "WeatherFile":
        """Set the model's weather file from an EPW path."""
        from .weather_file import WeatherFile

        return WeatherFile.set_from_epw(self, epw_path)

    @property
    def utility_costs(self) -> list["OsmObject"]:
        """Wrapped ``UtilityCost:Tariff`` objects currently in the model."""
        return [
            wrap(obj)
            for obj in self._os_obj.getObjectsByType(
                openstudio.IddObjectType("OS_UtilityCost_Tariff")
            )
        ]

    @utility_costs.setter
    def utility_costs(self, utility_costs: "UtilityCost") -> None:
        """Write a :class:`~osmosis.utility_cost.UtilityCost` into the model.

        Replaces any tariffs a previous assignment added, so reassigning is
        safe to rerun::

            model.utility_costs = UtilityCost(
                Utility(utility_type=UtilityType.ELECTRICITY,
                        simple_rate=0.12, units=UtilityUnits.DOLLAR_PER_KWH),
            )
        """
        utility_costs.apply(self)

    def add_design_days(
        self,
        epw_path: str | Path | None = None,
        *,
        heating: bool = True,
        cooling: bool = True,
        clear_existing: bool = False,
    ) -> list:
        """Create ASHRAE design days from an EPW's DESIGN CONDITIONS header.

        Autosized components with no design day in the model are a fatal error in
        EnergyPlus, and design days normally arrive with a ``.ddy`` file. This
        reads the same ASHRAE numbers straight out of the EPW instead. Defaults
        to the model's own weather file.
        """
        from .design_day import add_design_days_from_epw

        return add_design_days_from_epw(
            self,
            epw_path,
            heating=heating,
            cooling=cooling,
            clear_existing=clear_existing,
        )

    def enable_sizing_calculations(
        self,
        *,
        zone: bool = True,
        system: bool = True,
        plant: bool = True,
    ) -> "Model":
        """Turn the SimulationControl sizing runs on (or off). Returns self.

        Plenty of models carry these switched off, and EnergyPlus then refuses to
        autosize at all: "a zone sizing run must be done". The run also needs at
        least one design day — see :meth:`add_design_days`.
        """
        control = self._os_obj.getSimulationControl()
        control.setDoZoneSizingCalculation(zone)
        control.setDoSystemSizingCalculation(system)
        control.setDoPlantSizingCalculation(plant)
        return self

    @property
    def air_loop(self):
        """Alias for air_loop_hvac for convenience."""
        return self.air_loop_hvac
        
    @property
    def air_loops(self) -> "DiagramCollection":
        """All air loops, as a gallery-aware collection (``.show()``)."""
        from ._diagram_gallery import DiagramCollection

        col = DiagramCollection(
            wrap(air_loop) for air_loop in self._os_obj.getAirLoopHVACs()
        )
        col._gallery_title = "Air Loops"
        return col

    @property
    def plant_loops(self) -> "DiagramCollection":
        """All plant loops, as a gallery-aware collection (``.show()``)."""
        from ._diagram_gallery import DiagramCollection

        col = DiagramCollection(
            wrap(plant_loop) for plant_loop in self._os_obj.getPlantLoops()
        )
        col._gallery_title = "Plant Loops"
        return col

    @property
    def plants(self) -> "DiagramCollection":
        """Alias for :attr:`plant_loops`."""
        return self.plant_loops

    @property
    def thermal_zones(self) -> "DiagramCollection":
        """All thermal zones, as a gallery-aware collection (``.show()``)."""
        from ._diagram_gallery import DiagramCollection

        col = DiagramCollection(
            wrap(zone) for zone in self._os_obj.getThermalZones()
        )
        col._gallery_title = "Thermal Zones"
        return col

    @property
    def schedule_rulesets(self) -> "DiagramCollection":
        """All ScheduleRulesets, as a gallery-aware collection (``.show()``).

        ``.show()`` renders a searchable list of every rule-based schedule, each
        plotted as a 24-hour step chart (Weekday / Saturday / Sunday toggles).
        """
        from ._diagram_gallery import DiagramCollection

        col = DiagramCollection(
            wrap(schedule) for schedule in self._os_obj.getScheduleRulesets()
        )
        col._gallery_title = "Schedules"
        return col

    @property
    def schedule_rules(self) -> "DiagramCollection":
        """Alias for :attr:`schedule_rulesets` (the rule-based schedules)."""
        return self.schedule_rulesets

    @property
    def schedule_constants(self) -> "DiagramCollection":
        """All ScheduleConstants, as a gallery-aware collection (``.show()``)."""
        from ._diagram_gallery import DiagramCollection

        col = DiagramCollection(
            wrap(schedule) for schedule in self._os_obj.getScheduleConstants()
        )
        col._gallery_title = "Constant Schedules"
        return col

    @property
    def air_loop_hvac_dedicated_outdoor_air_systems(self) -> "DiagramCollection":
        """All DOAS units, as a gallery-aware collection (``.show()``)."""
        from ._diagram_gallery import DiagramCollection

        col = DiagramCollection(
            wrap(doas)
            for doas in self._os_obj.getAirLoopHVACDedicatedOutdoorAirSystems()
        )
        col._gallery_title = "Dedicated Outdoor Air Systems"
        return col

    def get_plant_loop_by_name(self, name: str) -> PlantLoop | None:
        """Return the first plant loop with an exact name match."""
        return self.get_by_name("plant_loop", name)

    @overload
    def get_by_name(
        self, object_type: type[_T], name: str, *, case_sensitive: bool = True,
    ) -> _T | None: ...
    @overload
    def get_by_name(
        self, object_type, name: str, *, case_sensitive: bool = True,
    ) -> OsmObject | None: ...

    def get_by_name(
        self,
        object_type,
        name: str,
        *,
        case_sensitive: bool = True,
    ):
        """Return the first named object of a type or collection.

        The returned object is the concrete Osmosis wrapper (e.g. a ``Space``),
        not a bare ``OsmObject``. Pass a wrapper class (e.g.
        ``model.get_by_name(Space, ...)``) instead of the ``"Space"`` string to
        also get that type statically.

        Args:
            object_type: A wrapper class (e.g. ``Space``), a model attribute
                name, SDK type name, manager, or iterable collection. Examples:
                ``Space``, "plant_loop", "schedule_ruleset", or
                model.schedule_rulesets.  Pass ``OsmObject`` (or "*") to search
                every object in the model regardless of type.
            name: Object name to match.
            case_sensitive: Match names exactly by default.
        """
        for obj in self._objects_for_name_query(object_type):
            obj_name = getattr(obj, "name", None)
            if _names_match(obj_name, name, case_sensitive=case_sensitive):
                return obj
        return None

    @overload
    def require_by_name(
        self, object_type: type[_T], name: str, *, case_sensitive: bool = True,
    ) -> _T: ...
    @overload
    def require_by_name(
        self, object_type, name: str, *, case_sensitive: bool = True,
    ) -> OsmObject: ...

    def require_by_name(
        self,
        object_type,
        name: str,
        *,
        case_sensitive: bool = True,
    ):
        """Return a named object, raising KeyError when it is missing."""
        obj = self.get_by_name(
            object_type,
            name,
            case_sensitive=case_sensitive,
        )
        if obj is None:
            if self._is_wildcard_type(object_type):
                raise KeyError(f"No object named {name!r} was found in the model")
            if isinstance(object_type, str):
                type_name = object_type
            elif isinstance(object_type, type):
                type_name = object_type.__name__
            else:
                type_name = type(object_type).__name__
            raise KeyError(f"{type_name} named {name!r} was not found")
        return obj

    def collect_by_name(
        self,
        object_type,
        names: list[str],
        *,
        case_sensitive: bool = True,
    ) -> list[OsmObject]:
        """Return every object of a type whose name appears in *names*.

        Designed to pair with ``Model.floor_plan()``'s copy-code button, which
        produces ``model.collect_by_name(OsmObject.Space, [...])``.

        Args:
            object_type: A model attribute name, SDK type name, wrapper class
                (e.g. ``OsmObject.Space``), manager, or iterable collection.
            names: Names to match.  Order of the returned list follows the
                model's internal ordering, not the order of *names*.
            case_sensitive: Match names exactly by default.

        Returns:
            list[OsmObject]: Matched objects in model order.
        """
        if isinstance(object_type, type) and issubclass(object_type, OsmObject):
            object_type = object_type.__name__
        name_set = set(names) if case_sensitive else {n.lower() for n in names}
        result = []
        for obj in self._objects_for_name_query(object_type):
            obj_name = getattr(obj, "name", None)
            match = (
                obj_name in name_set
                if case_sensitive
                else (obj_name or "").lower() in name_set
            )
            if match:
                result.append(obj)
        return result

    def _objects_for_name_query(self, object_type) -> Iterable:
        # OsmObject itself (or "*") is a wildcard: search the whole model, which
        # reaches types with no collection of their own (e.g. surfaces).
        if self._is_wildcard_type(object_type):
            return self.iter_all_objects()

        # Accept a wrapper class (e.g. Space / OsmObject.Space) by its SDK name.
        if isinstance(object_type, type) and issubclass(object_type, OsmObject):
            object_type = object_type.__name__

        if isinstance(object_type, str):
            object_type = self._resolve_name_query_target(object_type)

        if isinstance(object_type, ComponentManager):
            return object_type

        if isinstance(object_type, Iterable):
            return object_type

        raise TypeError(
            "object_type must be a model attribute name, ComponentManager, "
            "or iterable collection"
        )

    @staticmethod
    def _is_wildcard_type(object_type) -> bool:
        """True for the tokens that mean "any type": ``OsmObject`` and "*"."""
        if object_type is OsmObject:
            return True
        return isinstance(object_type, str) and object_type.strip() in ("*", "OsmObject")

    def _resolve_name_query_target(self, object_type: str):
        snake_name = self._type_name_to_snake(object_type)
        candidates = [snake_name]

        if snake_name.endswith("s"):
            singular = snake_name[:-1]
            if singular not in candidates:
                candidates.append(singular)
        else:
            plural = f"{snake_name}s"
            if plural not in candidates:
                candidates.append(plural)
        if object_type not in candidates:
            candidates.append(object_type)

        for candidate in candidates:
            try:
                target = getattr(self, candidate)
            except (AttributeError, TypeError):
                continue
            if self._is_name_query_collection(target):
                return target

        # No Osmosis collection for this type: fall back to the SDK's own type
        # list, so any OpenStudio type is reachable by name (e.g. "Surface").
        objects = self._objects_of_sdk_type(object_type)
        if objects is not None:
            return objects

        raise AttributeError(
            f"'{type(self).__name__}' has no named object collection "
            f"or manager for '{object_type}'"
        )

    @staticmethod
    def _is_name_query_collection(target) -> bool:
        """True when a resolved attribute can be scanned for named objects.

        Attribute access on a Model can return an SDK method that still needs
        arguments (``model.surface`` -> ``_getSurface(handle)``); those are not
        collections and must not end the search.
        """
        if isinstance(target, ComponentManager):
            return True
        return isinstance(target, Iterable) and not isinstance(target, (str, bytes))

    def _objects_of_sdk_type(self, type_name: str) -> list[OsmObject] | None:
        """Wrapped objects of one SDK type, or None when the type is unknown."""
        sdk_class = resolve_sdk_class(type_name)
        if sdk_class is None:
            return None
        try:
            idd_type = sdk_class.iddObjectType()
        except Exception:
            return None
        return [
            wrap(obj)
            for obj in self._os_obj.modelObjects()
            if obj.iddObjectType() == idd_type
        ]

    @property
    def all_objects(self) -> list[OsmObject]:
        """Every object in the model, wrapped as its concrete Osmosis type."""
        return list(self.iter_all_objects())

    def iter_all_objects(self) -> Iterable[OsmObject]:
        """Yield every object in the model, wrapped, without building a list."""
        for obj in self._os_obj.modelObjects():
            yield wrap(obj)

    @staticmethod
    def _type_name_to_snake(name: str) -> str:
        import re

        name = name.replace(":", "_").replace("-", "_")
        name = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", name)
        name = re.sub(r"([a-z\d])([A-Z])", r"\1_\2", name)
        return re.sub(r"__+", "_", name).strip("_").lower()

    @property
    def zone_hvacs(self) -> list[OsmObject]:
        """Get all zone HVAC components in the model."""
        raw_components = self._os_obj.getZoneHVACComponents()
        return [wrap(component) for component in raw_components]

    def panel(
        self,
        object_type: str | None = None,
        types: list[str] | None = None,
        units: str = "SI",
        live: bool = True,
        height: int = 640,
        page_size: int | None = None,
        show_topology: bool = False,
    ):
        """Render a Panel spreadsheet editor over the live model.

        Returns a ``pn.viewable.Viewable``; in a notebook the bare return
        renders inline. Use ``.servable()`` or ``pn.serve(model.panel())``
        for a standalone app.

        Args:
            object_type: Initial OS:* type to display; defaults to first by name.
            types: Restrict the sidebar to these OS:* type names.
            units: ``"SI"`` (default) or ``"IP"`` display mode.
            live: ``True`` calls ``setString`` immediately on edit; ``False``
                stages edits in a pending map until Save is clicked.
            height: Pixel height of the grid widget.
            page_size: Rows per page (``None`` = fit all rows to height).
            show_topology: Show OS:Node/Connection/etc. objects (hidden by default).
        """
        from ._panel import build_panel
        return build_panel(
            self,
            object_type=object_type,
            types=types,
            units=units,
            live=live,
            height=height,
            page_size=page_size,
            show_topology=show_topology,
        )

    def autosize_all_objects(self) -> int:
        """Set every autosizable field on every model object to Autosize.

        Walks all model objects and calls each ``autosizeX()`` method they
        expose, so hard-sized capacities and flow rates become autosized.
        Returns the total number of fields switched to autosize.
        """
        count = 0
        for raw in self._os_obj.modelObjects():
            count += wrap(raw).autosize_all()
        return count

    def schematic(self, **kwargs):
        """Build a report-ready HVAC schematic of this model.

        Draws the engineering system an engineer expects to see - plant, DOAS,
        air handling systems, terminals and zone groups - rather than the
        OpenStudio object graph::

            schematic = model.schematic(style="default")
            schematic.save("hvac_schematic.svg")

        Keyword args are forwarded to
        :func:`osmosis.schematic.model_schematic`; ``view``, ``detail``,
        ``style``, ``zone_grouping``, ``title``, ``aliases`` and the report
        metadata options are the common ones. Returns a
        :class:`~osmosis.schematic.api.Schematic`, which renders itself in a
        notebook and carries ``graph``, ``summary()``, ``caption()`` and
        ``validate()``.
        """
        from .schematic import model_schematic

        return model_schematic(self, **kwargs)

    def show(self) -> None:
        """Render a "model at a glance" dashboard in a Jupyter notebook.

        An "Overview" tab summarizes the whole model: headline KPIs (floor
        area, zone/space/loop counts), a floor-area-and-internal-loads-by-
        space-type table beside its donut, a zone-equipment bar chart, and
        compact cards for the plant loops, air loops, and building envelope.
        Alongside it, Schedules / Zones / Air Loops / Plants tabs embed the
        full interactive galleries of ``model.schedule_constants``
        (sub-tabbed with ``model.schedule_rulesets``), ``model.thermal_zones``,
        ``model.air_loops`` (sub-tabbed with
        ``model.air_loop_hvac_dedicated_outdoor_air_systems``), and
        ``model.plants`` — each the same widget as calling that collection's
        own ``.show()``. Building every diagram is eager (one static HTML
        payload, no lazy server round-trip), so this can be slow to render on
        a model with many zones or schedules.
        """
        from .dashboard import render_model

        dashboard = render_model(self)
        try:
            from IPython.display import HTML, display

            display(HTML(dashboard._repr_html_()))
        except ImportError:
            print(dashboard._repr_html_())

    def floor_plan(
        self,
        theme: str = "dark",
        property_dict: dict[str, list[Any]] | None = None,
        show_surfaces: bool = True,
    ) -> None:
        """Render an interactive 2D/3D floor plan in a Jupyter notebook.

        Draws the building's spaces as a top-down plan (and an orbitable 3D
        view), one level at a time. A searchable list runs down the left and a
        properties/legend panel down the right; pan/zoom with the mouse, recolor
        via "Color by" (Space Type, Outdoor Air, Thermal Zone, plants,
        Construction Set, or any Additional Property), and click spaces (in the
        list, plan, or 3D) to multi-select and inspect them. The left list
        toggles between Spaces and Space Types — clicking a space type selects
        all of its spaces at once.

        The Properties panel has an Assign section: select one or more spaces
        (Ctrl-click, Shift-click, "Select filtered", or a Space Types row) and
        pick from a dropdown to reassign every selected space at once — Space
        Type or an Outdoor Air spec (DesignSpecificationOutdoorAir), plus any
        ``property_dict`` properties. Setting "Color by" to Construction Set
        adds a Construction Set dropdown there too. Changes are written straight
        to the live model and the plan recolors. Live assignment needs
        ``anywidget``.

        A "PDF Overlay" panel (bottom-right) imports a scanned drawing per
        level and lets you align it (opacity, scale, nudge, page) then Lock it.
        Overlays are stored in an ``overlay/`` folder beside the notebook —
        the same folder the lighting take-off uses, so alignment is shared.
        Requires ``anywidget`` (and ``PyMuPDF`` to render the PDF).

        Args:
            theme: "dark" (default) or "light".
            show_surfaces: When True (default), add a Surfaces tree to the
                inspector: select a single space and its surfaces/sub-surfaces
                — ``Space -> Surface -> SubSurface`` — are listed in the
                Properties panel. Clicking a row highlights that exact surface
                (in gold) in the 3D view, so you can see what each one is. Each
                surface row shows its type and outside boundary condition; each
                sub-surface row shows its type.
            property_dict: Optional ``{property_name: [allowed values]}``. Each
                named additional Space property gets an editable dropdown in
                the right-hand inspector, so clicking a space lets you assign
                one of the allowed values. The choice is written straight back
                to the space's additional properties, so afterwards
                ``group_zones_by_additional_space_property(name)`` returns the
                zones grouped by what you set. Example::

                    rtus = [f"RTU-{i}" for i in range(1, 10)]
                    model.floor_plan(property_dict={"hvac_system": rtus})
        """
        from .floor_plan import render_floor_plan

        # Normalize keys to the same convention the grouping lookup uses, so a
        # value assigned in the GUI is found by
        # group_zones_by_additional_space_property(name).
        normalized_props: dict[str, list[Any]] | None = None
        if property_dict:
            normalized_props = {
                self._normalize_additional_property_name(name): list(values)
                for name, values in property_dict.items()
            }

        title = (self.name or "Model") + " — Floor Plan"
        plan = render_floor_plan(
            self._os_obj, title=title, theme=theme,
            property_dict=normalized_props,
            show_surfaces=show_surfaces,
        )
        plan.show()

    @property
    def zone_hvac_equipment_lists(self) -> list[OsmObject]:
        """Get all zone HVAC equipment lists in the model."""
        return [wrap(eq) for eq in self._os_obj.getZoneHVACEquipmentLists()]

    @property
    def schedule_sets(self) -> list[DefaultScheduleSet]:
        """Get all DefaultScheduleSets in the model."""
        return [DefaultScheduleSet(item) for item in self._os_obj.getDefaultScheduleSets()]

    @staticmethod
    def _normalize_additional_property_name(name: str) -> str:
        import re

        return (
            re.sub(r"[^A-Za-z0-9]+", "_", name.strip())
            .strip("_")
            .lower()
        )

    def additional_space_properties(self) -> dict[str, list[Any]]:
        """Return available additional Space properties and their values.

        Returns:
            A dictionary keyed by additional property name. Each value is a
            sorted list of distinct values found on model spaces.
        """
        properties: dict[str, set[Any]] = {}

        for space in self.spaces:
            props = space.additional_properties
            for feature_name in props.feature_names:
                try:
                    value = props.get(feature_name)
                except Exception:
                    continue

                properties.setdefault(feature_name, set()).add(value)

        return {
            key: sorted(values, key=lambda value: str(value))
            for key, values in sorted(properties.items())
        }

    def group_zones_by_additional_space_property(
        self,
        property_name: str,
    ) -> AdditionalSpacePropertyZoneGroups:
        """Group unique thermal zones by a Space additional property value.

        If multiple spaces on the same ThermalZone have the same property
        value, the zone appears only once for that value.
        """
        normalized_property_name = self._normalize_additional_property_name(
            property_name
        )
        groups: AdditionalSpacePropertyZoneGroups = (
            AdditionalSpacePropertyZoneGroups()
        )
        seen_zone_ids: set[str] = set()

        for space in self.spaces:
            props = space.additional_properties
            value = props.get(normalized_property_name)
            if value is None:
                value = props.get(property_name)
            if value is None:
                continue

            zone = space.thermal_zone
            if zone is None:
                continue

            zone_id = zone.handle or str(zone.name) or repr(zone.raw)
            if zone_id in seen_zone_ids:
                continue

            seen_zone_ids.add(zone_id)
            groups.setdefault(value, []).append(zone)

        return groups

    def __getattr__(self, name: str) -> Any:
        """
        Enable snake_case access to camelCase attributes.

        First checks for a registered ComponentManager (e.g.
        model.coil_heating_electric), then falls back to camelCase
        attribute mapping and collection wrapping.
        """
        # --- ComponentManager dispatch ---
        result = get_wrapper_for_snake(name)
        if result is not None:
            sdk_name, wrapper_cls = result
            os_cls = getattr(openstudio.model, sdk_name, None)
            if os_cls is None:
                raise AttributeError(
                    f"Osmosis wrapper '{sdk_name}' is registered but "
                    f"openstudio.model.{sdk_name} does not exist in the "
                    f"installed SDK. Check your OpenStudio version."
                )
            return ComponentManager(self._os_obj, os_cls, wrapper_cls)

        # --- Existing camelCase / collection fallback ---
        original_name = name

        # If snake_case, convert to camelCase (x_ys -> xYs)
        if "_" in name:
            parts = name.split("_")
            if len(parts) > 1:
                name = parts[0] + "".join(p.title() for p in parts[1:])

        try:
            result = super().__getattr__(name)
        except AttributeError:
            # Fall back to original name error if conversion failed
            msg = (
                f"'{type(self).__name__}' has no attribute "
                f"'{original_name}'"
            )
            raise AttributeError(msg)

        if isinstance(result, (list, tuple)):
            if all(isinstance(item, OsmObject) for item in result):
                return result
            return wrap_collection(result)

        return result

    def __repr__(self) -> str:
        """Show model summary with counts of major object types."""
        try:
            return (
                f"Model(spaces={len(self.spaces)}, "
                f"zones={len(self.thermalZones)})"
            )
        except Exception:
            return "Model()"
class AdditionalSpacePropertyZoneGroups(dict):
    """Dictionary of additional-property values to unique thermal zones.

    The object behaves like a normal dict and is also callable for notebook
    convenience:

        grouped = model.group_zones_by_additional_space_property("hvac_system")
        vestibule_zones = grouped("vestibule")
    """

    def __call__(self, value: Any) -> list[OsmObject]:
        if value in self:
            return self[value]

        if isinstance(value, str):
            normalized_value = value.casefold()
            for key, zones in self.items():
                if isinstance(key, str) and key.casefold() == normalized_value:
                    return zones

        return []
