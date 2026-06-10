"""Wrapper for openstudio.model.AirLoopHVACDedicatedOutdoorAirSystem"""

from __future__ import annotations

import openstudio

from .base import OsmObject
from .registry import (
    register_custom_wrapper,
    register_snake_alias,
    wrap,
    wrap_collection,
)
from .air_loop import _attach_erv_to_oa_system, _is_unitary_system, _coils_from_unitary, _fans_from_unitary
from .mermaid import _idd_type, _is_node


@register_custom_wrapper("AirLoopHVACDedicatedOutdoorAirSystem")
class AirLoopHVACDedicatedOutdoorAirSystem(OsmObject):
    """A dedicated outdoor air system (DOAS) serving multiple air loops.

    A DOAS wraps an AirLoopHVACOutdoorAirSystem whose outdoor-air path holds
    the pretreatment equipment (ERV, coils, fan) and supplies conditioned
    outdoor air to the OA systems of one or more AirLoopHVACs.

    The API mirrors :class:`~osmosis.air_loop.AirLoopHVAC` where it makes
    sense: ``add_to_supply`` places equipment along the outdoor-air path,
    ``add_manager`` targets the supply outlet node, and ``coils`` / ``fans`` /
    ``setpoint_managers`` / ``show`` behave the same way.

    Usage::

        doas = model.doas.create(name="DOAS-1")
        doas.add_erv(0.75, 0.6)
        doas.add_to_supply(clg_coil, htg_coil, fan)
        doas.add_air_loop(rtu_1, rtu_2)
        doas.show()
    """

    @staticmethod
    def _create_raw_for_manager(raw_model, name, kwargs):
        """Build the raw DOAS, creating its backing OA system when needed.

        The SDK constructor requires an AirLoopHVACOutdoorAirSystem; pass one
        with ``oa_system=...`` or let this create a controller + OA system
        named after the DOAS.
        """
        oa_system = kwargs.pop("oa_system", None)
        if oa_system is not None:
            raw_oa = OsmObject.unwrap(oa_system)
        else:
            label = name or "DOAS"
            controller = openstudio.model.ControllerOutdoorAir(raw_model)
            controller.setName(f"{label} OA Controller")
            raw_oa = openstudio.model.AirLoopHVACOutdoorAirSystem(
                raw_model, controller
            )
            raw_oa.setName(f"{label} OA System")
        return openstudio.model.AirLoopHVACDedicatedOutdoorAirSystem(raw_oa)

    # OA system / node properties

    @property
    def oa_system(self):
        """The wrapped AirLoopHVACOutdoorAirSystem backing this DOAS."""
        return wrap(self._raw_oa_system())

    def _raw_oa_system(self):
        return self._os_obj.airLoopHVACOutdoorAirSystem()

    @property
    def supply_inlet_node(self):
        """Wrapped outboard OA node where outdoor air enters the DOAS."""
        opt = self._raw_oa_system().outboardOANode()
        return wrap(opt.get()) if opt.is_initialized() else None

    @property
    def supply_outlet_node(self):
        """Wrapped node at the end of the OA path, feeding the served loops."""
        return wrap(self._raw_supply_outlet_node())

    def _raw_supply_outlet_node(self):
        obj = self._raw_oa_system().outdoorAirModelObject()
        if obj.is_initialized():
            opt = obj.get().to_Node()
            if opt.is_initialized():
                return opt.get()
        raise ValueError("The DOAS outdoor air system has no outlet node.")

    @property
    def relief_outlet_node(self):
        """Wrapped outboard relief node where exhaust air leaves the DOAS."""
        opt = self._raw_oa_system().outboardReliefNode()
        return wrap(opt.get()) if opt.is_initialized() else None

    # Construction methods (mirroring AirLoopHVAC)

    def add_to_supply(self, *components) -> "AirLoopHVACDedicatedOutdoorAirSystem":
        """
        Add components along the outdoor-air path in argument order.

        Each component is inserted upstream of the supply outlet node.
        doas.add_to_supply(erv, clg, fan)  →  outdoor air → erv → clg → fan → loops
        """
        for comp in components:
            raw = OsmObject.unwrap(comp)
            outlet = self._raw_supply_outlet_node()
            if not raw.addToNode(outlet):
                name = raw.nameString().strip()
                idd = _idd_type(raw)
                label = f"{idd} '{name}'" if name else idd
                raise ValueError(
                    f"OpenStudio rejected adding {label} to the DOAS "
                    "outdoor-air path."
                )
        return self

    def add_to_outdoor_air_intake(
        self, *components
    ) -> "AirLoopHVACDedicatedOutdoorAirSystem":
        """Add components at the outdoor-air intake, upstream of everything else.

        Unlike :meth:`add_to_supply` (which appends toward the loops), this
        inserts at the outboard OA node so the air hits these components first,
        straight off the outdoor air::

            doas.add_to_outdoor_air_intake(pre_cooling_coil)

        In ``show()`` these render on the intake coming in from outside the
        loop, ahead of the heat-recovery ERV. Components are placed so argument
        order runs outdoor-air-first.
        """
        # addToNode on the outboard OA node inserts immediately downstream of
        # it, so adding in reverse keeps argument order outdoor-air-first.
        for comp in reversed(components):
            raw = OsmObject.unwrap(comp)
            opt = self._raw_oa_system().outboardOANode()
            if not opt.is_initialized() or not raw.addToNode(opt.get()):
                name = raw.nameString().strip()
                idd = _idd_type(raw)
                label = f"{idd} '{name}'" if name else idd
                raise ValueError(
                    f"OpenStudio rejected adding {label} to the DOAS "
                    "outdoor-air intake."
                )
        return self

    def add_to_relief(self, *components) -> "AirLoopHVACDedicatedOutdoorAirSystem":
        """Add components along the relief (exhaust) path in argument order.

        Air returning from the served loops flows ``return → c1 → ... →
        outdoors``, so a relief fan or heat-exchanger secondary side can be
        placed here::

            doas.add_to_relief(relief_fan)
        """
        for comp in components:
            raw = OsmObject.unwrap(comp)
            opt = self._raw_oa_system().outboardReliefNode()
            if not opt.is_initialized() or not raw.addToNode(opt.get()):
                name = raw.nameString().strip()
                idd = _idd_type(raw)
                label = f"{idd} '{name}'" if name else idd
                raise ValueError(
                    f"OpenStudio rejected adding {label} to the DOAS "
                    "relief-air path."
                )
        return self

    def add_air_loop(self, *air_loops) -> "AirLoopHVACDedicatedOutdoorAirSystem":
        """Connect one or more AirLoopHVACs to be served by this DOAS.

        Each loop must already have its own outdoor air system.
        """
        for loop in air_loops:
            raw = OsmObject.unwrap(loop)
            name = raw.nameString().strip() or "the air loop"
            # The SDK accepts loops without an OA system and only fails at
            # translation time, so validate the requirement up front.
            if not raw.airLoopHVACOutdoorAirSystem().is_initialized():
                raise ValueError(
                    f"Cannot add {name!r} to this DOAS: the air loop must "
                    "have an AirLoopHVACOutdoorAirSystem on its supply side."
                )
            if not self._os_obj.addAirLoop(raw):
                raise ValueError(
                    f"OpenStudio rejected adding {name!r} to this DOAS."
                )
        return self

    def remove_air_loop(self, air_loop) -> "AirLoopHVACDedicatedOutdoorAirSystem":
        """Disconnect an AirLoopHVAC from this DOAS."""
        if not self._os_obj.removeAirLoop(OsmObject.unwrap(air_loop)):
            raise ValueError("OpenStudio rejected removing the air loop.")
        return self

    @property
    def air_loops(self) -> list[OsmObject]:
        """Wrapped AirLoopHVACs served by this DOAS."""
        return wrap_collection(self._os_obj.airLoops())

    def add_erv(
        self,
        sensible_effectiveness: float,
        latent_effectiveness: float,
        name: str | None = None,
    ):
        """Create and attach an ERV at the DOAS outdoor-air inlet."""
        label = name or self.name or "DOAS"
        erv = _attach_erv_to_oa_system(
            self._raw_oa_system(),
            self._raw_supply_outlet_node(),
            sensible_effectiveness,
            latent_effectiveness,
            label,
        )
        return wrap(erv)

    def add_manager(self, *managers, node=None) -> "AirLoopHVACDedicatedOutdoorAirSystem":
        """Add setpoint managers to the supply outlet node.

        Pass ``node=...`` to target a different OpenStudio node.
        """
        raw_node = (
            OsmObject.unwrap(node)
            if node is not None
            else self._raw_supply_outlet_node()
        )
        for manager in managers:
            raw = OsmObject.unwrap(manager)
            if not raw.addToNode(raw_node):
                name = raw.nameString().strip()
                idd = _idd_type(raw)
                label = f"{idd} '{name}'" if name else idd
                raise ValueError(
                    f"OpenStudio rejected adding {label} to the DOAS "
                    "manager node."
                )
        return self

    @property
    def setpoint_managers(self) -> list[OsmObject]:
        """Setpoint managers assigned to the supply outlet node."""
        return wrap_collection(self._raw_supply_outlet_node().setpointManagers())

    @property
    def supply_components(self) -> list[OsmObject]:
        """Wrapped components along the outdoor-air path, inlet first."""
        return wrap_collection(self._raw_oa_system().oaComponents())

    @property
    def relief_components(self) -> list[OsmObject]:
        """Equipment on the relief (exhaust) stream, return-air first (no nodes)."""
        return wrap_collection(
            [c for c in self._raw_oa_system().reliefComponents() if not _is_node(c)]
        )

    @property
    def coils(self) -> list[OsmObject]:
        """All coils on the DOAS outdoor-air path (direct only; see heating_coils / cooling_coils for coils inside unitary systems)."""
        return [
            component
            for component in self.supply_components
            if type(component).__name__.startswith("Coil")
        ]

    @property
    def fans(self) -> list[OsmObject]:
        """All fans on the DOAS outdoor-air path, including those inside unitary systems."""
        result = []
        for comp in self.supply_components:
            if type(comp).__name__.startswith("Fan"):
                result.append(comp)
            elif _is_unitary_system(comp):
                result.extend(_fans_from_unitary(comp))
        return result

    @property
    def unitary_systems(self) -> list[OsmObject]:
        """All AirLoopHVACUnitarySystem components on the outdoor-air path."""
        return [c for c in self.supply_components if _is_unitary_system(c)]

    @property
    def heating_coils(self) -> list[OsmObject]:
        """All heating coils on the outdoor-air path, including those inside unitary systems."""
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
        """All cooling coils on the outdoor-air path, including those inside unitary systems."""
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

    def show(self, width="100%") -> None:
        """Render the DOAS in a Jupyter notebook.

        Draws the same interactive SVG style as AirLoopHVAC.show(): the
        outdoor-air treatment chain along the top and the served air loops
        along the bottom. Hover a component for a tooltip and click it to pin
        a panel listing every IDD field.
        """
        from .loop_diagram import render_doas

        diagram = render_doas(self._os_obj, width=width)
        try:
            from IPython.display import HTML, display

            display(HTML(diagram._repr_html_()))
        except ImportError:
            print(diagram)


register_snake_alias("doas", "AirLoopHVACDedicatedOutdoorAirSystem")
