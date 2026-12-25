"""Wrappers for OpenStudio plant loop objects."""

from __future__ import annotations

from .base import OsmObject
from .registry import register_custom_wrapper, wrap, wrap_collection
from ._idd import _idd_type


@register_custom_wrapper("PlantLoop")
class PlantLoop(OsmObject):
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

    @property
    def loop_temperature_setpoint_node(self):
        """Wrapped plant loop temperature setpoint node."""
        return wrap(self._os_obj.loopTemperatureSetpointNode())

    def add_supply(self, *components) -> "PlantLoop":
        """Add components to the supply side in argument order."""
        for component in components:
            raw = OsmObject.unwrap(component)
            if not self._os_obj.addSupplyBranchForComponent(raw):
                raise ValueError(
                    f"OpenStudio rejected adding {_component_label(raw)} "
                    f"to the plant loop supply side.{_attach_hint(raw)}"
                )
        return self

    def add_demand(self, *components) -> "PlantLoop":
        """Add components to the demand side in argument order."""
        for component in components:
            raw = OsmObject.unwrap(component)
            if not self._os_obj.addDemandBranchForComponent(raw):
                raise ValueError(
                    f"OpenStudio rejected adding {_component_label(raw)} "
                    f"to the plant loop demand side.{_attach_hint(raw)}"
                )
        return self

    def add_pump(self, *pumps) -> "PlantLoop":
        """Add pumps to the supply inlet node of this plant loop."""
        raw_node = self._os_obj.supplyInletNode()
        for pump in pumps:
            raw = OsmObject.unwrap(pump)
            if not raw.addToNode(raw_node):
                raise ValueError(
                    f"OpenStudio rejected adding {_component_label(raw)} "
                    "to the plant loop supply inlet node."
                )
        return self

    def add_manager(self, *managers, node=None) -> "PlantLoop":
        """Add setpoint managers to the loop temperature setpoint node.

        Pass ``node=...`` to target a different OpenStudio node.
        """
        raw_node = (
            OsmObject.unwrap(node)
            if node is not None
            else self._os_obj.loopTemperatureSetpointNode()
        )
        for manager in managers:
            raw = OsmObject.unwrap(manager)
            if not raw.addToNode(raw_node):
                raise ValueError(
                    f"OpenStudio rejected adding {_component_label(raw)} "
                    "to the plant loop manager node."
                )
        return self

    @property
    def pumps(self) -> list[OsmObject]:
        """Get all pumps on this plant loop (supply side)."""
        return [
            c for c in self.supply_components if "Pump" in _idd_type(c._os_obj)
        ]

    @property
    def supply_components(self) -> list[OsmObject]:
        """Get all supply-side plant loop components."""
        return wrap_collection(self._os_obj.supplyComponents())

    @property
    def demand_components(self) -> list[OsmObject]:
        """Get all demand-side plant loop components."""
        return wrap_collection(self._os_obj.demandComponents())

    @property
    def setpoint_managers(self) -> list[OsmObject]:
        """Get setpoint managers assigned to the loop temperature node."""
        return wrap_collection(
            self._os_obj.loopTemperatureSetpointNode().setpointManagers()
        )

    @property
    def availability_managers(self) -> list[OsmObject]:
        """Get availability managers assigned to this plant loop."""
        return wrap_collection(self._os_obj.availabilityManagers())

def _component_label(raw) -> str:
    name = raw.nameString().strip()
    idd = _idd_type(raw)
    return f"{idd} '{name}'" if name else idd


# Types that read like plant equipment but connect through another object, with
# the route to take instead. Keyed by IDD object name.
_ATTACH_HINTS = {
    "OS:Coil:WaterHeating:Desuperheater": (
        " A desuperheater is not a plant component: it rejects heat into a water"
        " heater (create it with heat_rejection_target=<tank>, or call"
        " coil.add_to_heat_rejection_target(tank)), and the tank is what goes on"
        " the loop."
    ),
    "OS:Coil:Heating:Desuperheater": (
        " A desuperheater is an air-side coil: put it on an air loop supply side"
        " and point it at its heating source, not on a plant loop."
    ),
}


def _attach_hint(raw) -> str:
    return _ATTACH_HINTS.get(_idd_type(raw), "")
