"""Wrappers for OpenStudio air loop objects."""

from __future__ import annotations

from enum import Enum

import openstudio

from .base import OsmObject
from .registry import register_custom_wrapper, wrap, wrap_collection
from .mermaid import (
    MermaidDiagram,
    build_mermaid_diagram,
    _idd_type,
    _is_node,
    _is_oa_system,
    _cast,
)


class SystemOutdoorAirMethod(Enum):
    """How a Controller:MechanicalVentilation combines zone ventilation into a
    single system outdoor-air rate.

    Each member's value is the exact string OpenStudio expects. Pass a member to
    :meth:`AirLoopHVAC.add_dcv` to set the method while enabling demand
    controlled ventilation::

        loop.add_dcv(SystemOutdoorAirMethod.PROPORTIONAL_CONTROL_BASED_ON_OCCUPANCY_SCHEDULE)
    """

    #: Sum each zone's required outdoor air; no diversity credit.
    ZONE_SUM = "ZoneSum"
    #: ASHRAE 62.1 Ventilation Rate Procedure (accounts for system efficiency).
    VENTILATION_RATE_PROCEDURE = "Standard62.1VentilationRateProcedure"
    #: 62.1 VRP with an upper limit applied.
    VENTILATION_RATE_PROCEDURE_WITH_LIMIT = "Standard62.1VentilationRateProcedureWithLimit"
    #: 62.1 Indoor Air Quality Procedure (CO2 based).
    INDOOR_AIR_QUALITY_PROCEDURE = "IndoorAirQualityProcedure"
    #: IAQP driven by a generic contaminant rather than CO2.
    INDOOR_AIR_QUALITY_PROCEDURE_GENERIC_CONTAMINANT = "IndoorAirQualityProcedureGenericContaminant"
    #: IAQP combining CO2 and generic contaminant control.
    INDOOR_AIR_QUALITY_PROCEDURE_COMBINED = "IndoorAirQualityProcedureCombined"
    #: Modulate proportionally to the zone occupancy schedule.
    PROPORTIONAL_CONTROL_BASED_ON_OCCUPANCY_SCHEDULE = "ProportionalControlBasedOnOccupancySchedule"
    #: Modulate proportionally to design occupancy.
    PROPORTIONAL_CONTROL_BASED_ON_DESIGN_OCCUPANCY = "ProportionalControlBasedOnDesignOccupancy"
    #: Modulate proportionally to the design outdoor-air rate.
    PROPORTIONAL_CONTROL_BASED_ON_DESIGN_OA_RATE = "ProportionalControlBasedOnDesignOARate"


# EnergyPlus fatals out unless the model carries the contaminant simulation a
# method depends on. The IAQP and ProportionalControl families drive outdoor air
# off the zone CO2 balance, so they need a ZoneAirContaminantBalance with
# ``Carbon Dioxide Concentration = Yes``.
_CO2_METHODS = frozenset(
    {
        SystemOutdoorAirMethod.INDOOR_AIR_QUALITY_PROCEDURE,
        SystemOutdoorAirMethod.INDOOR_AIR_QUALITY_PROCEDURE_COMBINED,
        SystemOutdoorAirMethod.PROPORTIONAL_CONTROL_BASED_ON_OCCUPANCY_SCHEDULE,
        SystemOutdoorAirMethod.PROPORTIONAL_CONTROL_BASED_ON_DESIGN_OCCUPANCY,
        SystemOutdoorAirMethod.PROPORTIONAL_CONTROL_BASED_ON_DESIGN_OA_RATE,
    }
)

# These additionally need a generic-contaminant simulation, which the current
# OpenStudio ZoneAirContaminantBalance API does not expose, so they cannot be
# made simulatable through this wrapper.
_GENERIC_CONTAMINANT_METHODS = frozenset(
    {
        SystemOutdoorAirMethod.INDOOR_AIR_QUALITY_PROCEDURE_GENERIC_CONTAMINANT,
        SystemOutdoorAirMethod.INDOOR_AIR_QUALITY_PROCEDURE_COMBINED,
    }
)

# EnergyPlus default outdoor CO2 level (ppm) used for the outdoor CO2 schedule.
_DEFAULT_OUTDOOR_CO2_PPM = 400.0


def _enable_co2_simulation(raw_model):
    """Turn on the zone CO2 balance so CO2-driven ventilation methods can run.

    Sets ``Carbon Dioxide Concentration = Yes`` on the model's unique
    ZoneAirContaminantBalance and gives it a constant outdoor CO2 schedule when
    one is not already assigned. Idempotent.
    """
    balance = raw_model.getZoneAirContaminantBalance()
    balance.setCarbonDioxideConcentration(True)
    if not balance.outdoorCarbonDioxideSchedule().is_initialized():
        schedule = openstudio.model.ScheduleConstant(raw_model)
        schedule.setName(f"Outdoor CO2 {_DEFAULT_OUTDOOR_CO2_PPM:.0f} ppm")
        schedule.setValue(_DEFAULT_OUTDOOR_CO2_PPM)
        balance.setOutdoorCarbonDioxideSchedule(schedule)


def _attach_erv_to_oa_system(
    raw_oa_system,
    reference_node,
    sensible_effectiveness: float,
    latent_effectiveness: float,
    label: str,
):
    """Create an ERV on an OA system's outboard OA node with a pretreat SPM.

    ``reference_node`` is the supply node whose setpoint the
    SetpointManagerOutdoorAirPretreat tracks. Returns the raw heat exchanger.
    """
    raw_model = raw_oa_system.model()
    erv = openstudio.model.HeatExchangerAirToAirSensibleAndLatent(raw_model)
    erv.setName(f"{label} ERV")
    erv.setAvailabilitySchedule(raw_model.alwaysOnDiscreteSchedule())
    erv.autosizeNominalSupplyAirFlowRate()
    erv.setHeatExchangerType("Rotary")
    erv.setEconomizerLockout(True)
    erv.setSupplyAirOutletTemperatureControl(False)
    erv.setFrostControlType("None")
    erv.setNominalElectricPower(0.0)
    erv.setSensibleEffectivenessat100HeatingAirFlow(sensible_effectiveness)
    erv.setSensibleEffectivenessat100CoolingAirFlow(sensible_effectiveness)
    erv.setLatentEffectivenessat100HeatingAirFlow(latent_effectiveness)
    erv.setLatentEffectivenessat100CoolingAirFlow(latent_effectiveness)

    if openstudio.VersionString(openstudio.openStudioVersion()) >= (
        openstudio.VersionString("3.8.0")
    ):
        erv.assignHistoricalEffectivenessCurves()

    oa_node = raw_oa_system.outboardOANode()
    if not oa_node.is_initialized() or not erv.addToNode(oa_node.get()):
        erv.remove()
        raise ValueError("OpenStudio rejected adding the ERV to the OA system.")

    # The pretreat SPM references the mixed/return air streams, which only
    # exist once the OA system sits on an air loop. A standalone OA system
    # (e.g. one backing a DOAS) has neither, so the SPM is skipped.
    mixed_air = raw_oa_system.mixedAirModelObject()
    return_air = raw_oa_system.returnAirModelObject()
    if mixed_air.is_initialized() and return_air.is_initialized():
        spm_preheat = openstudio.model.SetpointManagerOutdoorAirPretreat(raw_model)
        spm_preheat.setName(f"{label} OA Preheat SPM")
        spm_preheat.setReferenceSetpointNode(reference_node)
        spm_preheat.setMixedAirStreamNode(mixed_air.get().to_Node().get())
        spm_preheat.setOutdoorAirStreamNode(raw_oa_system.outboardOANode().get())
        spm_preheat.setReturnAirStreamNode(return_air.get().to_Node().get())
        oa_after_erv = raw_oa_system.outdoorAirModelObject().get().to_Node().get()
        if not spm_preheat.addToNode(oa_after_erv):
            spm_preheat.remove()
            raise ValueError(
                "OpenStudio rejected adding the OA preheat setpoint manager."
            )

    return erv


def _is_unitary_system(comp) -> bool:
    """Return True when *comp* (wrapped or raw) is an AirLoopHVACUnitarySystem."""
    return type(comp).__name__ == "AirLoopHVACUnitarySystem"


def _coils_from_unitary(wrapped_unitary) -> list:
    """Return wrapped coils contained inside a wrapped AirLoopHVACUnitarySystem."""
    coils = []
    for attr in ("heating_coil", "supplemental_heating_coil", "cooling_coil"):
        coil = getattr(wrapped_unitary, attr, None)
        if coil is not None:
            coils.append(coil)
    return coils


def _fans_from_unitary(wrapped_unitary) -> list:
    """Return wrapped fans contained inside a wrapped AirLoopHVACUnitarySystem."""
    fan = getattr(wrapped_unitary, "supply_fan", None)
    return [fan] if fan is not None else []


@register_custom_wrapper("AirLoopHVAC")
class AirLoopHVAC(OsmObject):
    
    # Node properties
    @property
    def supply_inlet_node(self):
        """Wrapped supply inlet node."""
        return wrap(self._os_obj.supplyInletNode())

    @property
    def supply_outlet_node(self):
        """Wrapped supply outlet node."""
        return wrap(self._os_obj.supplyOutletNode())

    @property
    def demand_inlet_node(self):
        """Wrapped demand inlet node."""
        return wrap(self._os_obj.demandInletNode())

    @property
    def demand_outlet_node(self):
        """Wrapped demand outlet node."""
        return wrap(self._os_obj.demandOutletNode())

    # Air loop construction methods

    def add_to_supply(self, *components) -> "AirLoopHVAC":
        """
        Add components to the supply side in argument order.

        Each component is inserted upstream of the supply outlet node.
        loop.add_to_supply(fan, htg, clg)  →  inlet → fan → htg → clg → outlet
        """
        outlet = self._os_obj.supplyOutletNode()
        for comp in components:
            raw = OsmObject.unwrap(comp)
            if not raw.addToNode(outlet):
                name = raw.nameString().strip()
                idd = _idd_type(raw)
                label = f"{idd} '{name}'" if name else idd
                raise ValueError(
                    f"OpenStudio rejected adding {label} to the supply side. "
                    "Some components, including multi-speed DX coils, must be "
                    "placed inside a parent HVAC component such as "
                    "AirLoopHVACUnitarySystem."
                )
        return self

    def add_branch(
        self,
        *zones,
        terminal=None,
        priority: int = 1,
    ) -> "AirLoopHVAC":
        """
        Add one or more thermal zones to the demand side.

        loop.add_branch(*zones)  or  loop.add_branch(zone_a, zone_b)
        """
        for zone in zones:
            raw_zone = OsmObject.unwrap(zone)
            raw_terminal = self._branch_terminal(
                raw_zone,
                terminal=terminal,
            )
            self._add_branch_for_zone(raw_zone, raw_terminal, priority)
        return self

    def add_branch_with_terminal(
        self,
        zone,
        terminal,
        priority: int = 1,
    ) -> "AirLoopHVAC":
        """Add a zone with an explicit air terminal."""
        self._add_branch_for_zone(
            OsmObject.unwrap(zone),
            OsmObject.unwrap(terminal),
            priority,
        )
        return self

    def remove_branch_for_zone(self, zone) -> "AirLoopHVAC":
        """Remove the demand branch serving *zone* from this air loop."""
        self._os_obj.removeBranchForZone(OsmObject.unwrap(zone))
        return self

    def add_availability_manager(self, *managers) -> "AirLoopHVAC":
        """Attach one or more availability managers to this air loop."""
        for manager in managers:
            self._os_obj.addAvailabilityManager(OsmObject.unwrap(manager))
        return self

    def add_outdoor_air_system(self, name: str | None = None):
        """Ensure an outdoor-air system exists on this loop and return it.

        Creates an ``AirLoopHVACOutdoorAirSystem`` (with its OA and mechanical
        ventilation controllers) on the supply inlet node when one is not
        already present. Returns the wrapped OA system either way.
        """
        return wrap(self._ensure_oa_system(name))

    def _branch_terminal(self, raw_zone, terminal=None):
        if terminal is not None:
            return OsmObject.unwrap(terminal)

        raw_model = self._os_obj.model()
        raw_terminal = openstudio.model.AirTerminalSingleDuctConstantVolumeNoReheat(
            raw_model,
            raw_model.alwaysOnDiscreteSchedule(),
        )
        raw_terminal.setName(f"{raw_zone.nameString()} Air Terminal")
        return raw_terminal

    def _add_branch_for_zone(self, raw_zone, raw_terminal, priority: int):
        # addBranchForZone moves the zone: adding it to a second loop silently
        # detaches it from the first. multiAddBranchForZone keeps the zone on
        # every loop it is already serving, so a zone can be fed by both a DOAS
        # / ERV and a primary AHU at once. Use it whenever the zone is already
        # on at least one air loop; fall back to the plain add otherwise so the
        # first attachment behaves exactly as before.
        already_served = len(raw_zone.airLoopHVACs()) > 0
        add_branch = (
            self._os_obj.multiAddBranchForZone
            if already_served
            else self._os_obj.addBranchForZone
        )
        if not add_branch(raw_zone, raw_terminal):
            raise ValueError("OpenStudio rejected adding the zone branch.")

        if not raw_zone.setCoolingPriority(raw_terminal, priority):
            raise ValueError("OpenStudio rejected the terminal cooling priority.")
        if not raw_zone.setHeatingPriority(raw_terminal, priority):
            raise ValueError("OpenStudio rejected the terminal heating priority.")

    def add_outdoor_air(self, oa_system, controller_oa, controller_mech_vent):
        """Wire an OA system, OA controller, and mechanical ventilation controller
        together and attach the system to this air loop's supply inlet node.

        Returns the wrapped OA system.
        """
        raw_oa_system = OsmObject.unwrap(oa_system)
        raw_controller_oa = OsmObject.unwrap(controller_oa)
        raw_controller_mech_vent = OsmObject.unwrap(controller_mech_vent)

        if not raw_controller_oa.setControllerMechanicalVentilation(raw_controller_mech_vent):
            raise ValueError("OpenStudio rejected the mechanical ventilation controller.")
        if not raw_oa_system.setControllerOutdoorAir(raw_controller_oa):
            raise ValueError("OpenStudio rejected the outdoor air controller.")
        if not raw_oa_system.addToNode(self._os_obj.supplyInletNode()):
            raise ValueError("OpenStudio rejected adding the OA system to this air loop.")

        return wrap(raw_oa_system)

    def add_erv(
        self,
        sensible_effectiveness: float,
        latent_effectiveness: float,
        oa_system=None,
        name: str | None = None,
    ):
        """Create and attach an ERV to this loop's outdoor air system."""
        raw_oa_system = (
            OsmObject.unwrap(oa_system)
            if oa_system is not None
            else self._ensure_oa_system(name)
        )

        loop_name = name or self.name or "Air Loop"
        erv = _attach_erv_to_oa_system(
            raw_oa_system,
            self._os_obj.supplyOutletNode(),
            sensible_effectiveness,
            latent_effectiveness,
            loop_name,
        )
        return wrap(erv)

    def add_dcv(
        self,
        method: SystemOutdoorAirMethod | None = None,
        name: str | None = None,
    ) -> "AirLoopHVAC":
        """Enable demand controlled ventilation (DCV) on this loop's OA system.

        DCV turns on the ``Demand Controlled Ventilation`` flag of the
        Controller:MechanicalVentilation so outdoor air is modulated with
        occupancy, cutting the amount of outdoor air conditioned during
        low-occupancy hours. An outdoor-air system is created when one does not
        already exist.

        Args:
            method: Optional :class:`SystemOutdoorAirMethod` setting how the
                controller combines each zone's ventilation requirement. Leave
                ``None`` to keep the model's existing method.
            name: Optional label used when an OA system has to be created.

        DCV only affects results when the zones served by the loop have a
        DesignSpecification:OutdoorAir with a non-zero per-person rate.

            loop.add_dcv(SystemOutdoorAirMethod.PROPORTIONAL_CONTROL_BASED_ON_OCCUPANCY_SCHEDULE)

        The CO2-driven methods (the IAQP and ProportionalControl families) only
        run in EnergyPlus when the model's zone CO2 balance is enabled, so this
        method turns that on automatically. The generic-contaminant methods
        cannot be made simulatable through the OpenStudio API and raise instead
        of producing an EnergyPlus fatal.

        Returns:
            This air loop for chaining.

        Raises:
            ValueError: if OpenStudio rejects the change, or the method requires
                a generic-contaminant simulation that OpenStudio cannot model.
        """
        raw_oa_system = self._ensure_oa_system(name)
        raw_model = raw_oa_system.model()
        mech_vent = raw_oa_system.getControllerOutdoorAir().controllerMechanicalVentilation()

        if method in _GENERIC_CONTAMINANT_METHODS:
            raise ValueError(
                f"{method.value!r} requires a generic-contaminant simulation that "
                "the OpenStudio ZoneAirContaminantBalance API does not expose, so "
                "it cannot be enabled through add_dcv. Choose a CO2-based method "
                "such as ProportionalControlBasedOnOccupancySchedule."
            )

        if not mech_vent.setDemandControlledVentilation(True):
            raise ValueError(
                "OpenStudio rejected enabling demand controlled ventilation."
            )
        if method is not None:
            if not mech_vent.setSystemOutdoorAirMethod(method.value):
                raise ValueError(
                    "OpenStudio rejected the system outdoor air method "
                    f"{method.value!r}."
                )
            # These methods drive ventilation off the zone CO2 balance; without
            # it EnergyPlus terminates with a severe error at input processing.
            if method in _CO2_METHODS:
                _enable_co2_simulation(raw_model)
        return self

    def add_to_outdoor_air_intake(self, *components) -> "AirLoopHVAC":
        """Add components along the outdoor-air intake path in argument order.

        An outdoor-air system is created on this loop when one does not yet
        exist. Each component is inserted upstream of the OA mixer, so air
        flows ``outdoor air → c1 → c2 → ... → mixer``::

            loop.add_to_outdoor_air_intake(erv, clg, htg, fan)

        Coils, heat exchangers (ERVs), fans, and setpoint managers can all be
        placed on the intake. Setpoint managers attach to the OA outlet node,
        which only exists once the intake holds at least one component.
        """
        raw_oa = self._ensure_oa_system()
        for comp in components:
            raw = OsmObject.unwrap(comp)
            node = self._oa_outlet_node_raw(raw_oa)
            if not raw.addToNode(node):
                raise ValueError(
                    f"OpenStudio rejected adding {self._label(raw)} to the "
                    "outdoor-air intake."
                )
        return self

    def add_to_relief(self, *components) -> "AirLoopHVAC":
        """Add components along the relief (exhaust) path in argument order.

        Air returning from the loop flows ``return → c1 → c2 → ... →
        outdoors``, so a relief fan or the secondary side of a heat exchanger
        can be placed here::

            loop.add_to_relief(relief_fan)
        """
        raw_oa = self._ensure_oa_system()
        for comp in components:
            raw = OsmObject.unwrap(comp)
            node = self._relief_node_raw(raw_oa)
            if not raw.addToNode(node):
                raise ValueError(
                    f"OpenStudio rejected adding {self._label(raw)} to the "
                    "relief-air path."
                )
        return self

    @property
    def outdoor_air_system(self):
        """The AirLoopHVACOutdoorAirSystem on this loop, or None."""
        raw = self._outdoor_air_system_raw()
        return wrap(raw) if raw is not None else None

    @property
    def oa_controller(self):
        """The ControllerOutdoorAir on this loop's OA system, or None.

        Convenience accessor so calling code can reach the OA controller
        directly off the air loop::

            oa_controller = rtu.oa_controller  # rtu is an AirLoopHVAC
            oa_controller.minimum_outdoor_air_flow_rate = 0.0
        """
        raw = self._outdoor_air_system_raw()
        if raw is None:
            return None
        return wrap(raw.getControllerOutdoorAir())

    @property
    def outdoor_air_components(self) -> list[OsmObject]:
        """Equipment on the outdoor-air intake stream, inlet first (no nodes)."""
        raw = self._outdoor_air_system_raw()
        if raw is None:
            return []
        return wrap_collection([c for c in raw.oaComponents() if not _is_node(c)])

    @property
    def relief_components(self) -> list[OsmObject]:
        """Equipment on the relief (exhaust) stream, return-air first (no nodes)."""
        raw = self._outdoor_air_system_raw()
        if raw is None:
            return []
        return wrap_collection([c for c in raw.reliefComponents() if not _is_node(c)])

    @property
    def outdoor_air_node(self):
        """Wrapped outboard OA node where outdoor air enters, or None."""
        raw = self._outdoor_air_system_raw()
        if raw is None:
            return None
        opt = raw.outboardOANode()
        return wrap(opt.get()) if opt.is_initialized() else None

    @property
    def relief_node(self):
        """Wrapped outboard relief node where exhaust air leaves, or None."""
        raw = self._outdoor_air_system_raw()
        if raw is None:
            return None
        opt = raw.outboardReliefNode()
        return wrap(opt.get()) if opt.is_initialized() else None

    @staticmethod
    def _label(raw) -> str:
        name = raw.nameString().strip()
        idd = _idd_type(raw)
        return f"{idd} '{name}'" if name else idd

    def _ensure_oa_system(self, name: str | None = None):
        """Return this loop's raw OA system, creating one if needed."""
        raw = self._outdoor_air_system_raw()
        if raw is not None:
            return raw
        raw_model = self._os_obj.model()
        loop_name = name or self.name or "Air Loop"
        raw_controller_oa = openstudio.model.ControllerOutdoorAir(raw_model)
        raw_controller_oa.setName(f"{loop_name} OA Controller")
        raw_controller_mech_vent = openstudio.model.ControllerMechanicalVentilation(
            raw_model
        )
        raw_controller_mech_vent.setName(f"{loop_name} MV Controller")
        raw_controller_oa.setControllerMechanicalVentilation(raw_controller_mech_vent)
        raw_oa = openstudio.model.AirLoopHVACOutdoorAirSystem(
            raw_model, raw_controller_oa
        )
        raw_oa.setName(f"{loop_name} OA System")
        raw_oa.addToNode(self._os_obj.supplyInletNode())
        return raw_oa

    def _oa_outlet_node_raw(self, raw_oa):
        """The node at the downstream end of the OA path, feeding the mixer."""
        obj = raw_oa.outdoorAirModelObject()
        if obj.is_initialized():
            node = obj.get().to_Node()
            if node.is_initialized():
                return node.get()
        raise ValueError("The outdoor air system has no outlet node.")

    def _relief_node_raw(self, raw_oa):
        """The outboard relief node where exhaust air leaves the OA system."""
        opt = raw_oa.outboardReliefNode()
        if opt.is_initialized():
            return opt.get()
        raise ValueError("The outdoor air system has no relief node.")

    def _outdoor_air_system_raw(self):
        for comp in self._os_obj.supplyComponents():
            if _is_oa_system(comp):
                return _cast(comp, "AirLoopHVACOutdoorAirSystem")
        return None

    @property
    def dedicated_outdoor_air_system(self):
        """The DOAS feeding this loop's OA system, or None when not connected."""
        opt = self._os_obj.airLoopHVACDedicatedOutdoorAirSystem()
        if not opt.is_initialized():
            return None
        return wrap(opt.get())

    @property
    def doas(self):
        """Short alias for :attr:`dedicated_outdoor_air_system`."""
        return self.dedicated_outdoor_air_system

    def add_manager(self, *managers, node=None) -> "AirLoopHVAC":
        """Add setpoint managers to the supply outlet node.

        Pass ``node=...`` to target a different OpenStudio node.
        """
        raw_node = (
            OsmObject.unwrap(node)
            if node is not None
            else self._os_obj.supplyOutletNode()
        )
        for manager in managers:
            raw = OsmObject.unwrap(manager)
            if not raw.addToNode(raw_node):
                from .mermaid import _idd_type
                name = raw.nameString().strip()
                idd = _idd_type(raw)
                label = f"{idd} '{name}'" if name else idd
                raise ValueError(
                    f"OpenStudio rejected adding {label} "
                    "to the air loop manager node."
                )
        return self

    @property
    def setpoint_managers(self) -> list[OsmObject]:
        """Get setpoint managers assigned to the supply outlet node."""
        return wrap_collection(self._os_obj.supplyOutletNode().setpointManagers())

    @property
    def coils(self) -> list[OsmObject]:
        """All supply-side coils on this air loop (direct only; see heating_coils / cooling_coils for coils inside unitary systems)."""
        return [
            component
            for component in self.supply_components
            if type(component).__name__.startswith("Coil")
        ]

    @property
    def fans(self) -> list[OsmObject]:
        """All supply-side fans on this air loop, including those inside unitary systems."""
        result = []
        for comp in self.supply_components:
            if type(comp).__name__.startswith("Fan"):
                result.append(comp)
            elif _is_unitary_system(comp):
                result.extend(_fans_from_unitary(comp))
        return result

    @property
    def unitary_systems(self) -> list[OsmObject]:
        """All AirLoopHVACUnitarySystem components on the supply side."""
        return [c for c in self.supply_components if _is_unitary_system(c)]

    @property
    def heating_coils(self) -> list[OsmObject]:
        """All heating coils on the supply side, including those inside unitary systems."""
        result = []
        for comp in self.supply_components:
            cname = type(comp).__name__
            if cname.startswith("CoilHeating"):
                result.append(comp)
            elif _is_unitary_system(comp):
                result.extend(
                    c for c in _coils_from_unitary(comp)
                    if type(c).__name__.startswith("CoilHeating")
                )
        return result

    @property
    def cooling_coils(self) -> list[OsmObject]:
        """All cooling coils on the supply side, including those inside unitary systems."""
        result = []
        for comp in self.supply_components:
            cname = type(comp).__name__
            if cname.startswith("CoilCooling"):
                result.append(comp)
            elif _is_unitary_system(comp):
                result.extend(
                    c for c in _coils_from_unitary(comp)
                    if type(c).__name__.startswith("CoilCooling")
                )
        return result

    def _build_mermaid(
        self,
        show_names: bool = True,
        minimize_demand: bool = False,
    ) -> str:
        """Build a Mermaid flowchart string for this air loop.

        Nodes render as circles ``(( ))``, equipment as rectangles ``[ ]``,
        system boundaries as stadiums ``([ ])``, and zones as double
        brackets ``[[ ]]``.
        """
        return build_mermaid_diagram(
            self._os_obj,
            show_names=show_names,
            minimize_demand=minimize_demand,
        )

    def show(
        self,
        show_names: bool = True,
        width="100%",
        zoomable: bool = True,
        minimize_demand: bool = False,
        demand_toggle: bool = True,
        engine: str = "svg",
    ) -> None:
        """Render the air loop in a Jupyter notebook.

        By default this draws an interactive, OpenStudio-style SVG "racetrack"
        loop: supply side along the top, demand zones along the bottom, an
        outdoor-air branch, and small circular nodes between components. Hover
        a component for a tooltip and click it to pin a panel listing every
        IDD field. Pass ``engine="mermaid"`` for the legacy Mermaid renderer.
        """
        if engine == "mermaid":
            self._show_mermaid(
                show_names=show_names,
                width=width if isinstance(width, int) else 3600,
                zoomable=zoomable,
                minimize_demand=minimize_demand,
                demand_toggle=demand_toggle,
            )
            return

        from .loop_diagram import render_air_loop
        from ._bridge import display_diagram

        diagram = render_air_loop(
            self._os_obj,
            minimize_demand=minimize_demand,
            width=width,
        )
        display_diagram(diagram._repr_html_())

    def _show_mermaid(
        self,
        show_names: bool = True,
        width=3600,
        zoomable: bool = True,
        minimize_demand: bool = False,
        demand_toggle: bool = True,
    ) -> None:
        """Render the air loop as a Mermaid diagram in a Jupyter notebook."""
        src = self._build_mermaid(
            show_names=show_names,
            minimize_demand=minimize_demand,
        )
        minimized_src = None
        if demand_toggle and not minimize_demand and list(self._os_obj.thermalZones()):
            minimized_src = self._build_mermaid(
                show_names=show_names,
                minimize_demand=True,
            )
        diagram = MermaidDiagram(
            src,
            width=width,
            zoomable=zoomable,
            minimized_source=minimized_src,
        )
        try:
            from IPython.display import HTML, display

            display(HTML(diagram._repr_html_()))
        except ImportError:
            print(src)
