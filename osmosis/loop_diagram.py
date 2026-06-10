"""Interactive, OpenStudio-style SVG diagrams for HVAC loops.

This module renders an air or plant loop as a self-contained inline SVG laid
out like the OpenStudio loop editor: a rounded "racetrack" with the supply
side along the top, the demand side along the bottom, an outdoor-air branch,
and small circular nodes between components.

Unlike the Mermaid renderer (:mod:`osmosis.mermaid`), the SVG is generated
locally (no external ``mermaid.ink`` round-trip) and is fully interactive:
hovering a component shows a styled tooltip and clicking it pins a detail
panel listing every IDD field for that object.
"""

from __future__ import annotations

import html
import json
import re
import uuid
from dataclasses import dataclass, field

from .mermaid import (
    _cast,
    _idd_type,
    _is_mixer_splitter,
    _is_node,
    _is_oa_system,
    _is_unitary_system,
    _optional_get,
    _type_label,
)


# --------------------------------------------------------------------------- #
# Component introspection
# --------------------------------------------------------------------------- #

# IDD fields that describe wiring/identity rather than configuration. They add
# noise to tooltips and the detail panel, so they are filtered out.
_SKIP_FIELDS = frozenset({"handle", "name"})


def _pretty_value(value: str) -> str:
    value = value.strip()
    if not value:
        return ""
    if value.lower() == "autosize":
        return "Autosize"
    if value.lower() == "autocalculate":
        return "Autocalculate"
    return value


def _component_fields(raw) -> list[tuple[str, str]]:
    """Return ``(field_name, value)`` pairs for a model object.

    Uses the generic IDD/IDF interface so it works for any OpenStudio object.
    Empty values, handles, names, and node-wiring fields are skipped.
    """
    fields: list[tuple[str, str]] = []
    try:
        idd = raw.iddObject()
        num = raw.numFields()
    except (AttributeError, Exception):
        return fields

    for i in range(num):
        try:
            opt = idd.getField(i)
            name = opt.get().name() if opt.is_initialized() else ""
        except (AttributeError, Exception):
            name = ""
        if not name:
            continue
        key = name.strip().lower()
        if key in _SKIP_FIELDS or key.endswith("node name"):
            continue
        try:
            raw_val = raw.getString(i)
            value = raw_val.get() if raw_val.is_initialized() else ""
        except (AttributeError, Exception):
            value = ""
        value = _pretty_value(value)
        if value:
            fields.append((name.strip(), value))
    return fields


# Category drives the icon glyph and accent color. Order matters: the first
# matching predicate wins.
def _category(raw) -> str:
    idd = _idd_type(raw)
    if _is_node(raw):
        return "node"
    if "DedicatedOutdoorAirSystem" in idd:
        return "doas"
    if _is_oa_system(raw):
        return "oa"
    if idd == "OS:AirLoopHVAC":
        return "airloop"
    if _is_unitary_system(raw):
        return "unitary"
    if "Mixer" in idd or "Splitter" in idd:
        return "junction"
    if "HeatExchanger" in idd:
        return "erv"
    if "Fan" in idd:
        return "fan"
    if "Coil" in idd and "Cooling" in idd:
        return "coil_cooling"
    if "Coil" in idd and "Heating" in idd:
        return "coil_heating"
    if "Coil" in idd:
        return "coil"
    if "Humidifier" in idd or "EvaporativeCooler" in idd:
        return "coil_cooling"
    if "AirTerminal" in idd:
        return "terminal"
    if "ThermalZone" in idd or "Zone" == idd.removeprefix("OS:"):
        return "zone"
    if "SetpointManager" in idd or "AvailabilityManager" in idd or "Controller" in idd:
        return "manager"
    if "Pump" in idd:
        return "pump"
    if "Boiler" in idd:
        return "coil_heating"
    if "Chiller" in idd or "CoolingTower" in idd:
        return "coil_cooling"
    return "equipment"


# Accent colors per category (used for the icon badge + box top stripe).
_ACCENT = {
    "node": "#64748b",
    "boundary": "#475569",
    "oa": "#0e7490",
    "doas": "#0369a1",
    "airloop": "#1e40af",
    "unitary": "#7c3aed",
    "junction": "#64748b",
    "erv": "#0891b2",
    "fan": "#2563eb",
    "coil_cooling": "#0284c7",
    "coil_heating": "#dc2626",
    "coil": "#9333ea",
    "terminal": "#0d9488",
    "zone": "#16a34a",
    "manager": "#d97706",
    "pump": "#4f46e5",
    "equipment": "#475569",
}


@dataclass
class CompInfo:
    """A renderable component with everything the SVG/JS needs."""

    cid: str
    name: str
    type_label: str
    idd: str
    category: str
    fields: list[tuple[str, str]] = field(default_factory=list)
    children: list["CompInfo"] = field(default_factory=list)  # unitary parts

    @classmethod
    def from_raw(cls, raw, *, category: str | None = None) -> "CompInfo":
        return cls(
            cid="c" + uuid.uuid4().hex[:10],
            name=raw.nameString().strip(),
            type_label=_type_label(raw),
            idd=_idd_type(raw),
            category=category or _category(raw),
            fields=_component_fields(raw),
        )

    @classmethod
    def boundary(cls, label: str) -> "CompInfo":
        return cls(
            cid="b" + uuid.uuid4().hex[:10],
            name="",
            type_label=label,
            idd="",
            category="boundary",
            fields=[],
        )


def _unitary_parts(raw):
    obj = _cast(raw, "AirLoopHVACUnitarySystem")
    fan = _optional_get(obj.supplyFan())
    cooling = _optional_get(obj.coolingCoil())
    heating = _optional_get(obj.heatingCoil())
    supplemental = _optional_get(obj.supplementalHeatingCoil())

    parts = []
    blow_through = obj.fanPlacement() == "BlowThrough"
    if blow_through and fan:
        parts.append(fan)
    for part in (cooling, heating, supplemental):
        if part:
            parts.append(part)
    if not blow_through and fan:
        parts.append(fan)
    return parts


# --------------------------------------------------------------------------- #
# Loop model extraction
# --------------------------------------------------------------------------- #


@dataclass
class LoopModel:
    title: str
    supply: list[CompInfo]
    demand_branches: list[list[CompInfo]]
    oa_components: list[CompInfo] = field(default_factory=list)
    relief_components: list[CompInfo] = field(default_factory=list)
    has_oa: bool = False
    managers: list[CompInfo] = field(default_factory=list)
    supply_inlet: str = "Supply Inlet"
    supply_outlet: str = "Supply Outlet"
    demand_label: str = "Demand"
    demand_inlet: str = "Demand Inlet"
    demand_outlet: str = "Demand Outlet"
    # Plant-loop parallel supply branches. When ``supply_branches`` is set the
    # supply side is drawn as a splitter -> stacked branches -> mixer (with any
    # common equipment in ``supply_pre`` / ``supply_post``); otherwise the
    # linear ``supply`` chain is drawn.
    supply_pre: list[CompInfo] = field(default_factory=list)
    supply_branches: list[list[CompInfo]] = field(default_factory=list)
    supply_post: list[CompInfo] = field(default_factory=list)
    oa_node: CompInfo | None = None      # actual outdoor-air inlet node
    relief_node: CompInfo | None = None  # actual relief outlet node
    # When ``relief_lane`` is set (DOAS), a separate relief/exhaust lane is
    # drawn above the supply row: the served loops' return air passes through
    # ``relief_components`` (e.g. the shared ERV secondary side) and out to the
    # ``relief_air_label`` exhaust, rather than recirculating to the intake.
    relief_lane: bool = False
    relief_air_label: str = "Relief Air"
    relief_return_label: str = "From Air Loops"
    # When False, the supply row is drawn without a leading inlet chip; the
    # outdoor-air intake (``oa_components``) feeds the first supply item from
    # outside the loop instead (used by the DOAS).
    show_supply_inlet: bool = True


def _supply_items(raw, *, include_oa: bool) -> tuple[list[CompInfo], list[CompInfo], list[CompInfo], bool, CompInfo | None, CompInfo | None]:
    """Return (supply_items, oa_components, relief_components, has_oa, oa_node, relief_node).

    ``oa_components`` are the equipment on the outdoor-air intake stream and
    ``relief_components`` the equipment on the relief (exhaust) stream, both in
    flow order with nodes and the OA system itself filtered out.
    """
    supply: list[CompInfo] = []
    oa_components: list[CompInfo] = []
    relief_components: list[CompInfo] = []
    has_oa = False
    oa_node: CompInfo | None = None
    relief_node: CompInfo | None = None

    # A DOAS serving this loop replaces the bare outdoor-air inlet node.
    try:
        raw_doas = _optional_get(raw.airLoopHVACDedicatedOutdoorAirSystem())
    except (AttributeError, Exception):
        raw_doas = None

    for comp in raw.supplyComponents():
        if _is_mixer_splitter(comp):
            continue
        if _is_oa_system(comp):
            has_oa = True
            if include_oa:
                oa_raw = _cast(comp, "AirLoopHVACOutdoorAirSystem")
                if raw_doas is not None:
                    oa_node = CompInfo.from_raw(raw_doas, category="doas")
                else:
                    try:
                        raw_oa = _optional_get(oa_raw.outboardOANode())
                        if raw_oa is not None:
                            label = raw_oa.nameString().strip() or "Outdoor Air"
                            oa_node = CompInfo(
                                cid="b" + uuid.uuid4().hex[:10],
                                name="",
                                type_label=label,
                                idd=_idd_type(raw_oa),
                                category="boundary",
                                fields=_component_fields(raw_oa),
                            )
                    except (AttributeError, Exception):
                        pass
                try:
                    raw_relief = _optional_get(oa_raw.outboardReliefNode())
                    if raw_relief is not None:
                        label = raw_relief.nameString().strip() or "Relief Air"
                        relief_node = CompInfo(
                            cid="b" + uuid.uuid4().hex[:10],
                            name="",
                            type_label=label,
                            idd=_idd_type(raw_relief),
                            category="boundary",
                            fields=_component_fields(raw_relief),
                        )
                except (AttributeError, Exception):
                    pass
                oa_handles: set = set()
                try:
                    for oc in oa_raw.oaComponents():
                        # Skip nodes and the mixer itself; the mixer is drawn
                        # once, on the supply chain (the OA branch drops into it).
                        if _is_node(oc) or _is_oa_system(oc):
                            continue
                        oa_handles.add(str(oc.handle()))
                        oa_components.append(CompInfo.from_raw(oc))
                except (AttributeError, Exception):
                    pass
                try:
                    # Relief-stream equipment (e.g. a relief fan), in flow order
                    # from the return air toward the outdoors. An air-to-air ERV
                    # spans both streams, so skip anything already shown on the
                    # intake to avoid drawing it twice.
                    for rc in oa_raw.reliefComponents():
                        if _is_node(rc) or _is_oa_system(rc):
                            continue
                        if str(rc.handle()) in oa_handles:
                            continue
                        relief_components.append(CompInfo.from_raw(rc))
                except (AttributeError, Exception):
                    pass
            # The OA mixer occupies a slot on the supply chain; the branch above
            # feeds into it.
            supply.append(CompInfo.from_raw(comp, category="oa"))
            continue
        if _is_unitary_system(comp):
            group = CompInfo.from_raw(comp, category="unitary")
            group.children = [CompInfo.from_raw(p) for p in _unitary_parts(comp)]
            supply.append(group)
            continue
        supply.append(CompInfo.from_raw(comp))

    return supply, oa_components, relief_components, has_oa, oa_node, relief_node


def extract_air_loop(raw, *, minimize_demand: bool = False) -> LoopModel:
    (
        supply,
        oa_components,
        relief_components,
        has_oa,
        oa_node,
        relief_node,
    ) = _supply_items(raw, include_oa=True)

    managers: list[CompInfo] = []
    try:
        for spm in raw.supplyOutletNode().setpointManagers():
            managers.append(CompInfo.from_raw(spm, category="manager"))
    except (AttributeError, Exception):
        pass

    branches: list[list[CompInfo]] = []
    zones = list(raw.thermalZones())
    if minimize_demand and zones:
        label = f"{len(zones)} Zone" if len(zones) == 1 else f"{len(zones)} Zones"
        summary = CompInfo(
            cid="z" + uuid.uuid4().hex[:10],
            name="",
            type_label=label,
            idd="",
            category="zone",
            fields=[("Zones", str(len(zones)))],
        )
        branches.append([summary])
    else:
        for zone in zones:
            branch: list[CompInfo] = []
            term = _zone_terminal(zone)
            if term is not None:
                branch.append(CompInfo.from_raw(term))
            branch.append(CompInfo.from_raw(zone, category="zone"))
            branches.append(branch)

    return LoopModel(
        title=raw.nameString().strip() or "Air Loop",
        supply=supply,
        demand_branches=branches,
        oa_components=oa_components,
        relief_components=relief_components,
        has_oa=has_oa,
        managers=managers,
        demand_label="Thermal Zones",
        oa_node=oa_node,
        relief_node=relief_node,
    )


def _zone_terminal(zone):
    """Best-effort lookup of the air terminal serving a thermal zone."""
    for getter in ("airLoopHVACTerminal", "airLoopHVACTerminals"):
        method = getattr(zone, getter, None)
        if method is None:
            continue
        try:
            result = method()
        except (AttributeError, Exception):
            continue
        term = _optional_get(result)
        if term is not None:
            return term
        if isinstance(result, (list, tuple)) and result:
            return result[0]
    return None


def _collapse_nodes(items: list[CompInfo]) -> list[CompInfo]:
    """Drop runs of consecutive node chips left behind by removed components."""
    out: list[CompInfo] = []
    for item in items:
        if item.category == "node" and out and out[-1].category == "node":
            continue
        out.append(item)
    return out


def extract_doas(raw) -> LoopModel:
    """Extract a renderable model from an AirLoopHVACDedicatedOutdoorAirSystem.

    The outdoor-air treatment chain renders as the supply side; the air loops
    served render as stacked demand branches. Treated outdoor air leaves the
    supply outlet to the loops, while the loops' return air is exhausted along
    a separate relief lane drawn above the supply row (passing through the
    shared ERV's secondary side rather than recirculating to the intake).
    """
    oa_raw = raw.airLoopHVACOutdoorAirSystem()

    inlet_label = "Outdoor Air"
    outlet_label = "Supply Outlet"
    comps = list(oa_raw.oaComponents())
    # Drop the leading outboard OA node; the intake is labelled "Outdoor Air".
    if comps and _is_node(comps[0]):
        comps = comps[1:]

    managers: list[CompInfo] = []
    for comp in comps:
        if not _is_node(comp):
            continue
        try:
            for spm in _cast(comp, "Node").setpointManagers():
                managers.append(CompInfo.from_raw(spm, category="manager"))
        except (AttributeError, Exception):
            pass

    # The node touching the OA system port becomes the supply outlet chip.
    if comps and _is_node(comps[-1]):
        outlet_label = comps[-1].nameString().strip() or outlet_label
        comps = comps[:-1]

    # The air-to-air heat exchanger (ERV / heat or enthalpy wheel) is the
    # boundary between the outdoor-air *intake* and the in-loop *treatment*: it
    # is lifted off the supply row onto the relief loop above, where it recovers
    # heat from the served loops' return air. Components upstream of it are the
    # intake (drawn coming in from outside the loop); components downstream are
    # the treatment on the supply row.
    erv_idx = next(
        (i for i, comp in enumerate(comps) if _category(comp) == "erv"), None
    )
    if erv_idx is not None:
        intake_raw = comps[:erv_idx]
        treatment_raw = comps[erv_idx + 1:]
    else:
        intake_raw, treatment_raw = [], comps

    oa_components = [
        CompInfo.from_raw(comp) for comp in intake_raw if not _is_node(comp)
    ]
    supply = _collapse_nodes([CompInfo.from_raw(comp) for comp in treatment_raw])

    # An outdoor-air mixing point heads the supply row (like the air loop's OA
    # System box): the intake drops into it from outside and the relief loop's
    # ERV connects down to it.
    mix = CompInfo(
        cid="oa" + uuid.uuid4().hex[:10],
        name="",
        type_label="OA Mixing",
        idd="",
        category="oa",
        fields=[],
    )
    supply = [mix] + supply

    # Relief (exhaust) stream, in flow order from the loops' return air toward
    # the outdoors. The shared air-to-air ERV is kept here so the diagram shows
    # it recovering heat from the return before exhausting.
    relief_components: list[CompInfo] = []
    try:
        for rc in oa_raw.reliefComponents():
            if _is_node(rc) or _is_oa_system(rc):
                continue
            relief_components.append(CompInfo.from_raw(rc))
    except (AttributeError, Exception):
        pass

    branches = [
        [CompInfo.from_raw(loop, category="airloop")]
        for loop in raw.airLoops()
    ]

    return LoopModel(
        title=raw.nameString().strip() or "DOAS",
        supply=supply,
        demand_branches=branches,
        oa_components=oa_components,
        relief_components=relief_components,
        relief_lane=True,
        show_supply_inlet=False,
        managers=managers,
        supply_inlet=inlet_label,
        supply_outlet=outlet_label,
        demand_label="Air Loops Served",
        demand_inlet="To Air Loops",
        demand_outlet="Return from Loops",
    )


def _to_hvac(model_obj):
    """Cast a ModelObject to HVACComponent, or return None."""
    if model_obj is None:
        return None
    cast = getattr(model_obj, "to_HVACComponent", None)
    if cast is None:
        return None
    try:
        opt = cast()
        return opt.get() if opt.is_initialized() else None
    except (AttributeError, Exception):
        return None


def _strip_edge_nodes(comps, *, left=True, right=True):
    """Drop boundary node objects adjacent to a splitter/mixer.

    The splitter and mixer are themselves drawn as junction "X" marks, so the
    connection nodes immediately touching them are redundant clutter.
    """
    comps = list(comps)
    if left and comps and _is_node(comps[0]):
        comps = comps[1:]
    if right and comps and _is_node(comps[-1]):
        comps = comps[:-1]
    return comps


def _branched_side(loop, side: str):
    """Return ``(pre, branches, post)`` of raw components for a loop side.

    ``pre``/``post`` are the common equipment before the splitter and after the
    mixer; ``branches`` is one list per parallel branch. Returns
    ``(None, [], [])`` when the side has fewer than two parallel branches, in
    which case the caller should fall back to a single linear chain.
    """
    try:
        splitter = getattr(loop, f"{side}Splitter")()
        mixer = getattr(loop, f"{side}Mixer")()
        outlets = list(splitter.outletModelObjects())
    except (AttributeError, Exception):
        return None, [], []

    if len(outlets) < 2:
        return None, [], []

    def _trace(start, end):
        a, b = _to_hvac(start), _to_hvac(end)
        if a is None or b is None:
            return []
        try:
            comps = getattr(loop, f"{side}Components")(a, b)
        except (AttributeError, Exception):
            return []
        return [c for c in comps if not _is_mixer_splitter(c)]

    try:
        inlet_node = getattr(loop, f"{side}InletNode")()
        outlet_node = getattr(loop, f"{side}OutletNode")()
    except (AttributeError, Exception):
        return None, [], []

    pre = _strip_edge_nodes(_trace(inlet_node, splitter), left=False, right=True)
    post = _strip_edge_nodes(_trace(mixer, outlet_node), left=True, right=False)

    branches = []
    for i in range(len(outlets)):
        start = _optional_get(splitter.outletModelObject(i))
        end = _optional_get(mixer.inletModelObject(i))
        branches.append(_strip_edge_nodes(_trace(start, end)))
    return pre, branches, post


def extract_plant_loop(raw) -> LoopModel:
    def _chain(components) -> list[CompInfo]:
        items: list[CompInfo] = []
        for comp in components:
            if _is_mixer_splitter(comp):
                continue
            items.append(CompInfo.from_raw(comp))
        return items

    def _wrap_branches(branches) -> list[list[CompInfo]]:
        return [[CompInfo.from_raw(c) for c in branch] for branch in branches]

    managers: list[CompInfo] = []
    try:
        for spm in raw.loopTemperatureSetpointNode().setpointManagers():
            managers.append(CompInfo.from_raw(spm, category="manager"))
    except (AttributeError, Exception):
        pass
    try:
        for mgr in raw.availabilityManagers():
            managers.append(CompInfo.from_raw(mgr, category="manager"))
    except (AttributeError, Exception):
        pass

    # Supply side: render parallel branches when present, else a linear chain.
    sup_pre, sup_branches, sup_post = _branched_side(raw, "supply")
    if sup_pre is not None:
        supply = []
        supply_pre = [CompInfo.from_raw(c) for c in sup_pre]
        supply_branches = _wrap_branches(sup_branches)
        supply_post = [CompInfo.from_raw(c) for c in sup_post]
    else:
        supply = _chain(raw.supplyComponents())
        supply_pre, supply_branches, supply_post = [], [], []

    # Demand side: the existing branch renderer already stacks parallel paths.
    _, dem_branches, _ = _branched_side(raw, "demand")
    if dem_branches:
        demand_branches = _wrap_branches(dem_branches)
    else:
        demand_branches = [_chain(raw.demandComponents())]

    return LoopModel(
        title=raw.nameString().strip() or "Plant Loop",
        supply=supply,
        demand_branches=demand_branches,
        managers=managers,
        demand_label="Demand Side",
        supply_pre=supply_pre,
        supply_branches=supply_branches,
        supply_post=supply_post,
    )


# --------------------------------------------------------------------------- #
# SVG icons (drawn centered on 0,0, ~ -11..11)
# --------------------------------------------------------------------------- #


def _icon(category: str) -> str:
    s = '<g stroke="#ffffff" stroke-width="1.6" fill="none" ' \
        'stroke-linecap="round" stroke-linejoin="round">'
    e = "</g>"
    if category == "fan":
        return (
            '<g stroke="none" fill="#ffffff">'
            '<circle cx="0" cy="0" r="2.2"/>'
            '<path d="M0,-2.4 C5,-8 9,-4 2,-0.6 Z"/>'
            '<path d="M2.1,0.9 C8,3 5,8 0.8,2.1 Z"/>'
            '<path d="M-2.1,-0.9 C-8,-3 -5,-8 -0.8,-2.1 Z"/>'
            "</g>"
        )
    if category in ("coil_cooling",):
        return (
            s + '<path d="M0,-9 V9 M-7.8,-4.5 L7.8,4.5 M-7.8,4.5 L7.8,-4.5"/>'
            '<path d="M0,-9 l-2.2,2.2 M0,-9 l2.2,2.2 M0,9 l-2.2,-2.2 M0,9 l2.2,-2.2"/>' + e
        )
    if category == "coil_heating":
        return (
            '<path d="M0,9 C-7,3 5,2 0,-9 C0,-9 8,0 3.5,6 C5,2 2,1 0,9 Z" '
            'fill="#ffffff" stroke="none"/>'
        )
    if category == "coil":
        return s + '<path d="M-8,-5 C-2,-12 2,2 8,-5 M-8,5 C-2,-2 2,12 8,5"/>' + e
    if category == "node":
        return (
            '<g fill="none" stroke="#ffffff" stroke-width="1.6">'
            '<circle cx="0" cy="0" r="6.5"/>'
            '<path d="M-3.2,-3.2 L3.2,3.2 M-3.2,3.2 L3.2,-3.2"/></g>'
        )
    if category == "oa":
        return (
            s + '<path d="M-9,-4 H5 M-9,-4 l3,-2.5 M-9,-4 l3,2.5"/>'
            '<path d="M9,5 H-5 M9,5 l-3,-2.5 M9,5 l-3,2.5"/>' + e
        )
    if category == "doas":
        # A dedicated OA unit: air passes straight through a treatment box.
        return (
            s + '<rect x="-6" y="-6.5" width="12" height="13" rx="2"/>'
            '<path d="M-10.5,0 H8.5 M8.5,0 l-3,-2.5 M8.5,0 l-3,2.5"/>'
            '<path d="M-3,-3.5 V3.5 M0,-3.5 V3.5 M3,-3.5 V3.5" stroke-width="1.1"/>' + e
        )
    if category == "airloop":
        # An air loop: a small racetrack ring with a flow arrowhead.
        return (
            s + '<rect x="-8.5" y="-6" width="17" height="12" rx="6"/>'
            '<path d="M2.5,-6 l-3,-2.6 M2.5,-6 l-3,2.6"/>' + e
        )
    if category == "erv":
        return (
            s + '<rect x="-8" y="-8" width="16" height="16" rx="2"/>'
            '<path d="M-8,-8 L8,8 M-8,8 L8,-8"/>' + e
        )
    if category == "junction":
        return (
            '<path d="M-8,-7 L8,-2 L8,2 L-8,7 Z" fill="#ffffff" stroke="none"/>'
        )
    if category == "terminal":
        return (
            '<path d="M-8,-6 L8,-2 L8,2 L-8,6 Z" fill="#ffffff" stroke="none"/>'
        )
    if category == "zone":
        return (
            s + '<path d="M-8,9 V-1 L0,-8 L8,-1 V9 Z"/>'
            '<path d="M-2.5,9 V3 H2.5 V9"/>' + e
        )
    if category == "manager":
        return (
            '<g fill="#ffffff" stroke="none">'
            '<circle cx="0" cy="0" r="3"/>'
            '<path d="M0,-9 L1.4,-5.5 H-1.4 Z M0,9 L1.4,5.5 H-1.4 Z '
            'M-9,0 L-5.5,1.4 V-1.4 Z M9,0 L5.5,1.4 V-1.4 Z"/></g>'
        )
    if category == "pump":
        return (
            s + '<circle cx="0" cy="0" r="7.5"/>'
            '<path d="M0,0 L0,-7.5 M0,0 L6.5,3.8"/>' + e
        )
    if category == "unitary":
        return (
            s + '<rect x="-8.5" y="-7" width="17" height="14" rx="2"/>'
            '<path d="M-8.5,-1 H8.5"/>' + e
        )
    if category == "boundary":
        return (
            '<g fill="#ffffff" stroke="none"><circle cx="0" cy="0" r="2.5"/>'
            '<path d="M-9,0 H-4 M4,0 H9 M0,-9 V-4 M0,4 V9"/></g>'
        )
    # generic equipment
    return s + '<rect x="-7.5" y="-6" width="15" height="12" rx="2"/>' + e


# --------------------------------------------------------------------------- #
# Layout + SVG generation
# --------------------------------------------------------------------------- #

# Geometry constants (px).
COMP_W = 124
COMP_H = 66
CHILD_W = 104     # width of boxes nested inside a unitary-system group
OA_BOX_W = 108    # width of boxes on the outdoor-air branch
NODE_D = 30
H_GAP = 26
BAND = 118        # thickness of supply/demand bands of the racetrack
SIDE = 96         # thickness of the left/right bands
OA_H = 96         # height of the outdoor-air branch above the supply band
PAD = 18          # outer padding around the whole figure
CORNER_R = 16     # radius of the rounded pipe corners
BRANCH_ROW_H = COMP_H + 22  # vertical pitch of stacked parallel branches

# Approximate character widths (px) for the SVG fonts. SVG text cannot
# auto-ellipsize, so text budgets are derived from these estimates.
_TYPE_CHAR_W = 6.0   # 10.5px semi-bold
_NAME_CHAR_W = 5.2   # 9.5px regular


def _chip_w(label: str) -> float:
    """Width of a boundary chip sized to fit its label."""
    return max(96.0, 40.0 + len(label) * 6.2)


def _esc(text: str) -> str:
    return html.escape(text, quote=True)


def _ellipsize(text: str, width: int) -> str:
    """Trim *text* to *width* characters, ending with an ellipsis if cut."""
    text = text.strip()
    if len(text) <= width:
        return text
    return text[: max(1, width - 1)].rstrip() + "…"


def _wrap_label(text: str, width: int = 16, max_lines: int = 3) -> list[str]:
    """Greedy word-wrap that also splits words longer than *width*.

    Guarantees no returned line exceeds *width* characters; a trailing
    ellipsis marks any dropped text.
    """
    width = max(1, width)
    words: list[str] = []
    for word in text.split():
        while len(word) > width:
            words.append(word[:width])
            word = word[width:]
        words.append(word)

    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if len(candidate) > width and current:
            lines.append(current)
            current = word
        else:
            current = candidate
    if current:
        lines.append(current)
    if not lines:
        return [""]
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = _ellipsize(lines[-1] + "…", width)
    return lines


class _Svg:
    """Accumulates SVG fragments and tracks the per-component info map."""

    def __init__(self) -> None:
        self.parts: list[str] = []
        self.info: dict[str, dict] = {}

    def add(self, fragment: str) -> None:
        self.parts.append(fragment)

    def pipe(self, x1: float, y1: float, x2: float, y2: float) -> None:
        self.add(
            f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
            f'class="pipe"/>'
        )

    def corner(self, x: float, y: float, r: float, kind: str) -> None:
        """Draw a rounded pipe corner whose right-angle vertex is at (x, y).

        ``kind`` is one of ``tl``/``tr``/``bl``/``br`` (the rounded-rectangle
        corner position). The arc joins the trimmed horizontal and vertical
        pipe segments that meet at that corner.
        """
        if kind == "tl":      # horizontal exits right, vertical exits down
            d = f"M {x:.1f} {y + r:.1f} A {r:.1f} {r:.1f} 0 0 1 {x + r:.1f} {y:.1f}"
        elif kind == "tr":    # horizontal exits left, vertical exits down
            d = f"M {x - r:.1f} {y:.1f} A {r:.1f} {r:.1f} 0 0 1 {x:.1f} {y + r:.1f}"
        elif kind == "bl":    # horizontal exits right, vertical exits up
            d = f"M {x + r:.1f} {y:.1f} A {r:.1f} {r:.1f} 0 0 1 {x:.1f} {y - r:.1f}"
        else:                 # "br": horizontal exits left, vertical exits up
            d = f"M {x:.1f} {y - r:.1f} A {r:.1f} {r:.1f} 0 0 1 {x - r:.1f} {y:.1f}"
        self.add(f'<path d="{d}" class="pipe" fill="none"/>')

    def node(self, cx: float, cy: float, comp: CompInfo) -> None:
        self._register(comp)
        self.add(
            f'<g class="comp node-comp" data-cid="{comp.cid}" '
            f'transform="translate({cx:.1f},{cy:.1f})">'
            f'<circle r="{NODE_D / 2:.1f}" class="node-hit"/>'
            f'<circle r="9" fill="#e2e8f0" stroke="#475569" stroke-width="1.3"/>'
            f'<path d="M-4,-4 L4,4 M-4,4 L4,-4" stroke="#475569" '
            f'stroke-width="1.3" fill="none"/></g>'
        )

    def boundary_chip(
        self, cx: float, cy: float, comp: CompInfo, *, h: float = 40,
    ) -> None:
        """A small rounded pill with a node dot and centered label."""
        self._register(comp)
        label = comp.type_label
        w = _chip_w(label)
        x = cx - w / 2
        y = cy - h / 2
        self.add(f'<g class="comp" data-cid="{comp.cid}">')
        self.add(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h}" '
            f'rx="{h / 2:.0f}" class="chip"/>'
        )
        dot_x = x + 14
        self.add(
            f'<circle cx="{dot_x:.1f}" cy="{cy:.1f}" r="4.5" fill="#cbd2db" '
            f'stroke="#64748b" stroke-width="1.2"/>'
        )
        self.add(
            f'<text x="{x + 24:.1f}" y="{cy + 3.5:.1f}" class="t-chip">'
            f"{_esc(label)}</text>"
        )
        self.add("</g>")

    def box(
        self, cx: float, cy: float, comp: CompInfo, *,
        w: float = COMP_W, h: float = COMP_H,
    ) -> None:
        if comp.category == "boundary":
            self.boundary_chip(cx, cy, comp, h=min(h, 44))
            return
        self._register(comp)
        accent = _ACCENT.get(comp.category, "#475569")
        x = cx - w / 2
        y = cy - h / 2
        compact = h < 58   # short boxes get one type line and a centered badge
        self.add(f'<g class="comp" data-cid="{comp.cid}">')
        self.add(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h}" rx="7" '
            f'class="box" fill="#ffffff"/>'
        )
        self.add(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="6" rx="3" '
            f'fill="{accent}" class="stripe"/>'
        )
        # icon badge
        br = 11 if compact else 13
        bx = x + 6 + br
        by = y + (h / 2 + 2 if compact else 26)
        scale = 0.72 if compact else 0.82
        self.add(
            f'<circle cx="{bx:.1f}" cy="{by:.1f}" r="{br}" fill="{accent}"/>'
            f'<g transform="translate({bx:.1f},{by:.1f}) scale({scale})">'
            f"{_icon(comp.category)}</g>"
        )
        # text: budgets derived from the pixels actually available in the box
        tx = bx + br + 7
        type_budget = max(4, int((w - (tx - x) - 7) / _TYPE_CHAR_W))
        show_name = bool(comp.name) and comp.name != comp.type_label
        if compact:
            type_lines = _wrap_label(comp.type_label, width=type_budget, max_lines=1)
            ty = cy - 1.5 if show_name else cy + 4
        else:
            type_lines = _wrap_label(comp.type_label, width=type_budget, max_lines=2)
            ty = y + 22
        self.add(
            f'<text x="{tx:.1f}" y="{ty:.1f}" class="t-type">'
            + "".join(
                f'<tspan x="{tx:.1f}" dy="{0 if i == 0 else 11}">{_esc(line)}</tspan>'
                for i, line in enumerate(type_lines)
            )
            + "</text>"
        )
        if show_name:
            if compact:
                nx, ny = tx, cy + 10.5
            else:
                nx, ny = x + 11, y + h - 12
            name_budget = max(6, int((w - (nx - x) - 7) / _NAME_CHAR_W))
            self.add(
                f'<text x="{nx:.1f}" y="{ny:.1f}" class="t-name">'
                f"{_esc(_ellipsize(comp.name, name_budget))}</text>"
            )
        self.add("</g>")

    def group(self, cx: float, cy: float, comp: CompInfo, child_w: float) -> float:
        """Render a unitary system as a labeled container of child boxes.

        Returns the total width consumed.
        """
        self._register(comp)
        n = len(comp.children)
        inner_gap = 14
        pad_x = 14
        content_w = n * child_w + (n - 1) * inner_gap
        total_w = content_w + 2 * pad_x
        total_h = COMP_H + 30
        accent = _ACCENT.get("unitary")
        x = cx - total_w / 2
        y = cy - total_h / 2
        title = comp.type_label + (f" — {comp.name}" if comp.name else "")
        title_budget = max(8, int((total_w - 22) / _TYPE_CHAR_W))
        self.add(f'<g class="comp group" data-cid="{comp.cid}">')
        self.add(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{total_w:.1f}" height="{total_h}" '
            f'rx="9" class="group-box"/>'
        )
        self.add(
            f'<text x="{x + 11:.1f}" y="{y + 16:.1f}" class="group-title">'
            f"{_esc(_ellipsize(title, title_budget))}</text>"
        )
        start_x = x + pad_x + child_w / 2
        child_cy = y + 16 + (total_h - 16) / 2
        prev = None
        for i, child in enumerate(comp.children):
            ccx = start_x + i * (child_w + inner_gap)
            if prev is not None:
                self.pipe(prev, child_cy, ccx - child_w / 2, child_cy)
            self.box(ccx, child_cy, child, w=child_w, h=COMP_H - 6)
            prev = ccx + child_w / 2
        self.add("</g>")
        return total_w

    def chip(self, cx: float, cy: float, comp: CompInfo, *, w=92, h=46) -> None:
        self.box(cx, cy, comp, w=w, h=h)

    def _register(self, comp: CompInfo) -> None:
        self.info[comp.cid] = {
            "name": comp.name,
            "type": comp.type_label,
            "idd": comp.idd,
            "category": comp.category,
            "accent": _ACCENT.get(comp.category, "#475569"),
            "fields": comp.fields,
        }


def _item_width(comp: CompInfo, child_w: float) -> float:
    if comp.category == "node":
        return NODE_D
    if comp.category == "boundary":
        return _chip_w(comp.type_label)
    if comp.children:
        n = len(comp.children)
        return n * child_w + (n - 1) * 14 + 28
    return COMP_W


def _oa_item_width(comp: CompInfo) -> float:
    """Width of an item on the outdoor-air branch."""
    if comp.category == "boundary":
        return _chip_w(comp.type_label)
    if comp.category == "node":
        return NODE_D
    return OA_BOX_W


CHIP_W = 92        # width of inlet/outlet boundary chips
BRANCH_CLEAR = 40  # horizontal clearance between a splitter/mixer and branches


def _branch_chain_w(branches: list[list[CompInfo]]) -> float:
    """Width of the widest parallel branch chain."""
    max_len = max((len(b) for b in branches), default=1) or 1
    return max_len * COMP_W + (max_len - 1) * H_GAP


def _branched_span(pre, branches, post) -> float:
    """Horizontal width consumed by a branched (splitter/mixer) side."""
    return (
        2 * CHIP_W
        + (len(pre) + len(post)) * (COMP_W + H_GAP)
        + 2 * NODE_D                      # splitter + mixer
        + 2 * BRANCH_CLEAR                # clearance either side of branches
        + _branch_chain_w(branches)
        + 6 * H_GAP
    )


def _place_item(svg: "_Svg", comp: CompInfo, cx: float, cy: float, child_w=CHILD_W) -> None:
    """Draw a single component as a node, unitary group, or box."""
    if comp.category == "node":
        svg.node(cx, cy, comp)
    elif comp.children:
        svg.group(cx, cy, comp, child_w)
    else:
        svg.box(cx, cy, comp)


def _render_loop_svg(model: LoopModel) -> tuple[str, dict, int, int]:
    svg = _Svg()
    child_w = CHILD_W

    supply_branched = bool(model.supply_branches)

    # Build the ordered supply row (with inlet/outlet boundary chips). The DOAS
    # omits the inlet chip: its outdoor air enters from outside the loop via the
    # intake branch instead.
    so = CompInfo.boundary(model.supply_outlet)
    lead = [CompInfo.boundary(model.supply_inlet)] if model.show_supply_inlet else []
    supply_row = lead + model.supply + [so]

    # Compute supply widths and total inner width.
    widths = [_item_width(c, child_w) for c in supply_row]
    supply_span = sum(widths) + H_GAP * (len(widths) - 1)
    supply_req = _branched_span(
        model.supply_pre, model.supply_branches, model.supply_post
    ) if supply_branched else supply_span

    # Demand layout: splitter + stacked branches + mixer (drawn right->left).
    n_branches = len(model.demand_branches)
    branch_lengths = [len(b) for b in model.demand_branches] or [0]
    max_branch_len = max(branch_lengths) if branch_lengths else 0
    demand_inner = (
        _chip_w(model.demand_inlet)
        + _chip_w(model.demand_outlet)
        + 2 * (NODE_D + 2 * BRANCH_CLEAR)  # splitter/mixer + clearances
        + max_branch_len * (COMP_W + H_GAP)
    )

    inner_w = max(supply_req, demand_inner, 360)

    # The DOAS relief lane (exhaust terminal + relief equipment + return
    # terminal) sits above the supply row; widen the canvas to fit it.
    if model.relief_lane:
        relief_lane = (
            [CompInfo.boundary(model.relief_air_label)]
            + model.relief_components
            + [CompInfo.boundary(model.relief_return_label)]
        )
        relief_lane_need = (
            sum(_oa_item_width(c) for c in relief_lane)
            + H_GAP * (len(relief_lane) - 1)
            + 40
        )
        inner_w = max(inner_w, relief_lane_need)

    # The outdoor-air intake chain is drawn to the left of the OA mixer (air
    # loop) or OA mixing box (DOAS); widen the canvas when the chain would
    # otherwise run off the left edge.
    if (model.has_oa or model.relief_lane) and not supply_branched:
        oa_chain = [model.oa_node or CompInfo.boundary("Outdoor Air")]
        oa_chain += model.oa_components
        oa_need = (
            sum(_oa_item_width(c) for c in oa_chain)
            + H_GAP * (len(oa_chain) - 1)
            + 46  # gap between the chain and the drop into the mixer
        )
        offset = None
        x_cursor = 0.0
        for comp, item_w in zip(supply_row, widths):
            if comp.category == "oa":
                offset = x_cursor + item_w / 2
                break
            x_cursor += item_w + H_GAP
        if offset is not None:
            span_start = PAD + SIDE + (inner_w - supply_span) / 2
            deficit = oa_need - (span_start + offset - PAD - 6)
            if deficit > 0:
                # Growing inner_w by 2*deficit shifts the centered supply row
                # right by exactly the deficit.
                inner_w += 2 * deficit

            # Air loop only: the relief chain runs to the right of the OA mixer;
            # grow the canvas so relief equipment is not clipped on the right.
            if model.has_oa:
                relief_chain = model.relief_components + [
                    model.relief_node or CompInfo.boundary("Relief Air")
                ]
                relief_need = (
                    36
                    + sum(_oa_item_width(c) for c in relief_chain)
                    + H_GAP * (len(relief_chain) - 1)
                )
                span_start = PAD + SIDE + (inner_w - supply_span) / 2
                oa_cx = span_start + offset
                right_deficit = (oa_cx + relief_need) - (
                    PAD * 2 + SIDE * 2 + inner_w - PAD - 6
                )
                if right_deficit > 0:
                    inner_w += 2 * right_deficit

    # The DOAS stacks two lanes above the loop (relief on top, OA intake just
    # above the supply); a plain air-loop OA branch needs only one.
    if model.relief_lane:
        oa_block = 184
    elif model.has_oa:
        oa_block = OA_H + 20
    else:
        oa_block = 0
    mgr_block = 78 if model.managers else 0

    # Supply band grows to fit stacked parallel branches (plant loops).
    n_sup_branches = len(model.supply_branches)
    supply_band_h = (
        max(BAND, n_sup_branches * BRANCH_ROW_H + 40) if supply_branched else BAND
    )

    # Vertical bands.
    band_top = PAD + oa_block
    top_y = band_top + supply_band_h / 2       # supply pipe center
    demand_band_h = max(BAND, n_branches * BRANCH_ROW_H + 40)

    # Lay out vertically: supply band, hollow middle, demand band.
    middle_h = 70 + mgr_block
    demand_band_top = band_top + supply_band_h + middle_h
    bottom_y = demand_band_top + demand_band_h / 2
    total_h = demand_band_top + demand_band_h + PAD

    total_w = PAD * 2 + SIDE * 2 + inner_w
    left_x = PAD + SIDE / 2
    right_x = total_w - PAD - SIDE / 2
    inner_left = PAD + SIDE
    inner_right = total_w - PAD - SIDE

    # --- racetrack band (ring) ---
    ring_x = PAD
    ring_y = band_top
    ring_w = total_w - 2 * PAD
    ring_h = (demand_band_top + demand_band_h) - band_top
    svg.add(
        f'<rect x="{ring_x}" y="{ring_y:.1f}" width="{ring_w}" height="{ring_h:.1f}" '
        f'rx="34" class="band-outer"/>'
    )
    hole_x = inner_left
    hole_y = band_top + supply_band_h
    hole_w = inner_right - inner_left
    hole_h = demand_band_top - hole_y
    if hole_h > 4 and hole_w > 4:
        svg.add(
            f'<rect x="{hole_x:.1f}" y="{hole_y:.1f}" width="{hole_w:.1f}" '
            f'height="{hole_h:.1f}" rx="10" class="band-hole"/>'
        )
        # supply/demand divider
        mid = hole_y + hole_h / 2
        svg.add(
            f'<line x1="{hole_x + 8:.1f}" y1="{mid:.1f}" x2="{hole_x + hole_w - 8:.1f}" '
            f'y2="{mid:.1f}" class="divider"/>'
        )
        svg.add(
            f'<text x="{hole_x + 14:.1f}" y="{mid - 7:.1f}" class="band-label">'
            f"Supply Equipment</text>"
        )
        svg.add(
            f'<text x="{hole_x + 14:.1f}" y="{mid + 16:.1f}" class="band-label">'
            f"{_esc(model.demand_label)}</text>"
        )

    # --- supply piping + components ---
    oa_cx = None  # x-center of the OA mixing box, shared with the relief loop
    so_cx = right_x - CORNER_R
    if supply_branched:
        so_cx = _render_supply_branched(
            svg, model, left_x, right_x, inner_left, inner_right, top_y
        )
    else:
        span_start = inner_left + (inner_w - supply_span) / 2
        svg.pipe(left_x + CORNER_R, top_y, span_start, top_y)
        x_cursor = span_start
        centers: list[float] = []
        for w in widths:
            centers.append(x_cursor + w / 2)
            x_cursor += w + H_GAP
        # connect along the row
        svg.pipe(span_start, top_y, span_start + supply_span, top_y)
        svg.pipe(span_start + supply_span, top_y, right_x - CORNER_R, top_y)

        for comp, cx, w in zip(supply_row, centers, widths):
            if comp.category == "node":
                svg.node(cx, top_y, comp)
            elif comp.category == "oa":
                oa_cx = cx
                svg.box(cx, top_y, comp)
            elif comp.children:
                svg.group(cx, top_y, comp, child_w)
            else:
                svg.box(cx, top_y, comp)
        so_cx = centers[-1]

    # --- outdoor air branch (rises above the OA mixer, feeds into it) ---
    if model.has_oa and oa_cx is not None:
        _render_oa(svg, model, oa_cx, band_top, top_y)

    # --- DOAS: outdoor-air intake (lower lane) + relief loop (upper lane) ---
    if model.relief_lane and oa_cx is not None:
        rel_y = PAD + 34
        oa_y = band_top - 60
        _render_doas_intake(svg, model, oa_cx, oa_y, top_y)
        _render_doas_relief(
            svg, model, inner_left, inner_right, rel_y, top_y, oa_cx
        )

    # --- managers (float in hollow middle, dashed link to supply outlet) ---
    if model.managers:
        my = band_top + supply_band_h + 6 + COMP_H / 2
        mgr_w = 176
        mx = inner_right - mgr_w / 2 - 8
        gap = 10
        for i, mgr in enumerate(model.managers):
            cxx = mx - i * (mgr_w + gap)
            svg.box(cxx, my, mgr, w=mgr_w, h=COMP_H)
        svg.add(
            f'<line x1="{so_cx:.1f}" y1="{top_y + COMP_H / 2:.1f}" '
            f'x2="{mx:.1f}" y2="{my - COMP_H / 2:.1f}" class="ctrl-link"/>'
        )

    # --- demand: splitter / branches / mixer (right -> left) ---
    if model.demand_branches and any(model.demand_branches):
        _render_demand(
            svg, model, inner_left, inner_right, bottom_y, demand_band_h,
            left_x, right_x,
        )

    # --- closing verticals + rounded corners ---
    svg.pipe(left_x, top_y + CORNER_R, left_x, bottom_y - CORNER_R)
    svg.pipe(right_x, top_y + CORNER_R, right_x, bottom_y - CORNER_R)
    svg.corner(left_x, top_y, CORNER_R, "tl")
    svg.corner(right_x, top_y, CORNER_R, "tr")
    svg.corner(left_x, bottom_y, CORNER_R, "bl")
    svg.corner(right_x, bottom_y, CORNER_R, "br")

    body = "\n".join(svg.parts)
    svg_str = (
        f'<svg viewBox="0 0 {total_w:.0f} {total_h:.0f}" '
        f'class="loop-svg" preserveAspectRatio="xMidYMid meet" '
        f'xmlns="http://www.w3.org/2000/svg">\n{body}\n</svg>'
    )
    return svg_str, svg.info, int(total_w), int(total_h)


def _oa_flow_arrow(svg: _Svg, cx: float, cy: float, kind: str) -> None:
    """Draw a small filled triangle marking airflow direction on the OA branch."""
    s = 4.6
    if kind == "right":
        d = f"M {cx - s:.1f} {cy - s:.1f} L {cx + s:.1f} {cy:.1f} L {cx - s:.1f} {cy + s:.1f} Z"
    elif kind == "left":
        d = f"M {cx + s:.1f} {cy - s:.1f} L {cx - s:.1f} {cy:.1f} L {cx + s:.1f} {cy + s:.1f} Z"
    else:  # "down"
        d = f"M {cx - s:.1f} {cy - s:.1f} L {cx + s:.1f} {cy - s:.1f} L {cx:.1f} {cy + s:.1f} Z"
    svg.add(f'<path d="{d}" class="flow-arrow"/>')


def _render_doas_intake(svg: _Svg, model: LoopModel, oa_cx, oa_y, top_y):
    """Draw the outdoor-air intake coming in from outside the loop.

    Outdoor Air enters at the left, passes through any intake equipment (e.g. a
    pre-cooling coil added via ``add_to_outdoor_air_intake``), and drops down
    into the OA mixing box on the supply row.
    """
    src = CompInfo.boundary("Outdoor Air")
    chain = [src] + model.oa_components
    widths = [_oa_item_width(c) for c in chain]
    total = sum(widths) + H_GAP * (len(chain) - 1)
    x_cursor = oa_cx - 46 - total
    centers: list[float] = []
    for w in widths:
        centers.append(x_cursor + w / 2)
        x_cursor += w + H_GAP
    for (a, wa), (b, wb) in zip(zip(centers, widths), zip(centers[1:], widths[1:])):
        svg.pipe(a + wa / 2, oa_y, b - wb / 2, oa_y)
    last_right = centers[-1] + widths[-1] / 2
    svg.pipe(last_right, oa_y, oa_cx, oa_y)
    _oa_flow_arrow(svg, (last_right + oa_cx) / 2, oa_y, "right")
    for comp, cx, w in zip(chain, centers, widths):
        h = 44 if comp.category == "boundary" else 48
        svg.box(cx, oa_y, comp, w=w, h=h)

    # Drop from the intake down into the OA mixing box on the supply row.
    mix_top = top_y - COMP_H / 2
    svg.pipe(oa_cx, oa_y, oa_cx, mix_top)
    _oa_flow_arrow(svg, oa_cx, (oa_y + mix_top) / 2, "down")


def _render_doas_relief(
    svg: _Svg, model: LoopModel, inner_left, inner_right, rel_y, top_y, anchor_cx
):
    """Draw the DOAS relief loop above the outdoor-air treatment chain.

    The served loops' return air enters at the right (``relief_return_label``),
    flows right -> left through the relief equipment, and leaves at the left
    (``relief_air_label``) exhaust. The lane reads as the reverse of flow order
    (exhaust on the left, return on the right). The shared air-to-air ERV sits
    on this loop; a dashed heat-recovery connector ties it down to the OA mixing
    box on the supply row, showing it preconditions the incoming outdoor air
    with heat collected from the return.
    """
    exhaust = CompInfo.boundary(model.relief_air_label)
    ret = CompInfo.boundary(model.relief_return_label)

    # Lane order is left (exhaust) -> right (return): the reverse of the
    # return -> exhaust flow order held in ``relief_components``.
    lane = [exhaust] + list(reversed(model.relief_components)) + [ret]
    widths = [_oa_item_width(c) for c in lane]
    total = sum(widths) + H_GAP * (len(lane) - 1)
    start = inner_left + max(0.0, ((inner_right - inner_left) - total) / 2)

    centers: list[float] = []
    x = start
    for w in widths:
        centers.append(x + w / 2)
        x += w + H_GAP

    # Connecting pipe across the lane, with left-pointing flow arrows.
    for (a, wa), (b, wb) in zip(zip(centers, widths), zip(centers[1:], widths[1:])):
        svg.pipe(a + wa / 2, rel_y, b - wb / 2, rel_y)
        _oa_flow_arrow(svg, (a + wa / 2 + b - wb / 2) / 2, rel_y, "left")

    erv_lane_cx = None
    for comp, cx, w in zip(lane, centers, widths):
        h = 44 if comp.category == "boundary" else 48
        svg.box(cx, rel_y, comp, w=w, h=h)
        if comp.category == "erv":
            erv_lane_cx = cx

    # Dashed heat-recovery connector from the relief-loop ERV down to the OA
    # mixing box on the supply row (the ERV preconditions the incoming OA). The
    # elbow drops just above the supply row so it clears the intake lane between.
    link_cx = erv_lane_cx if erv_lane_cx is not None else (start + total / 2)
    if anchor_cx is not None:
        y_lane = rel_y + 24
        y_supply = top_y - COMP_H / 2
        y_mid = y_supply - 14
        svg.add(
            f'<path d="M {link_cx:.1f} {y_lane:.1f} V {y_mid:.1f} '
            f'H {anchor_cx:.1f} V {y_supply:.1f}" class="ctrl-link" fill="none"/>'
        )


def _render_oa(svg: _Svg, model: LoopModel, oa_cx, band_top, top_y):
    """Draw the outdoor-air and relief branches above the supply band.

    The intake chain (Outdoor Air source -> OA equipment) enters from the left
    and drops into the OA mixer; the relief chain (relief equipment -> Relief
    Air outlet) leaves to the right. Each item is sized individually so a DOAS
    box or a long node label never collides with its neighbours, and small
    arrowheads mark the airflow direction so the two streams read distinctly.
    """
    oa_y = band_top - OA_H / 2 - 4
    drop_x = oa_cx
    src = model.oa_node or CompInfo.boundary("Outdoor Air")
    relief = model.relief_node or CompInfo.boundary("Relief Air")

    # --- intake: Outdoor Air source + OA equipment, left of the drop ---
    chain = [src] + model.oa_components
    widths = [_oa_item_width(c) for c in chain]
    total = sum(widths) + H_GAP * (len(chain) - 1)
    x_cursor = drop_x - 46 - total
    centers: list[float] = []
    for item_w in widths:
        centers.append(x_cursor + item_w / 2)
        x_cursor += item_w + H_GAP
    for (a, wa), (b, wb) in zip(
        zip(centers, widths), zip(centers[1:], widths[1:])
    ):
        svg.pipe(a + wa / 2, oa_y, b - wb / 2, oa_y)
    last_right = centers[-1] + widths[-1] / 2
    svg.pipe(last_right, oa_y, drop_x, oa_y)
    for comp, cx, item_w in zip(chain, centers, widths):
        svg.box(cx, oa_y, comp, w=item_w, h=48)
    _oa_flow_arrow(svg, (last_right + drop_x) / 2, oa_y, "right")

    # --- drop from the branch down into the OA mixer on the supply row ---
    mixer_top = top_y - COMP_H / 2
    svg.pipe(drop_x, oa_y, drop_x, mixer_top)
    _oa_flow_arrow(svg, drop_x, (oa_y + mixer_top) / 2, "down")

    # --- relief: relief equipment + Relief Air outlet, right of the drop ---
    relief_chain = model.relief_components + [relief]
    rwidths = [_oa_item_width(c) for c in relief_chain]
    x_cursor = drop_x + 36
    rcenters: list[float] = []
    for item_w in rwidths:
        rcenters.append(x_cursor + item_w / 2)
        x_cursor += item_w + H_GAP
    first_left = rcenters[0] - rwidths[0] / 2
    svg.pipe(drop_x, oa_y, first_left, oa_y)
    _oa_flow_arrow(svg, (drop_x + first_left) / 2, oa_y, "right")
    for (a, wa), (b, wb) in zip(
        zip(rcenters, rwidths), zip(rcenters[1:], rwidths[1:])
    ):
        svg.pipe(a + wa / 2, oa_y, b - wb / 2, oa_y)
    for comp, cx, item_w in zip(relief_chain, rcenters, rwidths):
        svg.box(cx, oa_y, comp, w=item_w, h=48)


def _render_supply_branched(
    svg: _Svg, model: LoopModel, left_x, right_x, inner_left, inner_right, top_y,
) -> float:
    """Draw a plant supply side as splitter -> stacked branches -> mixer.

    Flow runs left -> right: Supply Inlet, any common ``supply_pre`` equipment,
    the splitter, the parallel branches, the mixer, any common ``supply_post``
    equipment, and the Supply Outlet. Returns the x center of the supply-outlet
    chip (used to anchor the setpoint-manager link).
    """
    branches = model.supply_branches
    n = len(branches)
    pre, post = model.supply_pre, model.supply_post
    si = CompInfo.boundary(model.supply_inlet)
    so = CompInfo.boundary(model.supply_outlet)
    splitter = CompInfo(
        cid="ss" + uuid.uuid4().hex[:10], name="", type_label="Splitter",
        idd="", category="junction", fields=[],
    )
    mixer = CompInfo(
        cid="sm" + uuid.uuid4().hex[:10], name="", type_label="Mixer",
        idd="", category="junction", fields=[],
    )

    y = top_y
    chain_w = _branch_chain_w(branches)
    si_w = _chip_w(si.type_label)
    so_w = _chip_w(so.type_label)
    # Actual width the spine will consume, used to center it in the inner area.
    content = (
        si_w + so_w
        + (len(pre) + len(post)) * (COMP_W + H_GAP)
        + NODE_D + 3 * BRANCH_CLEAR
        + chain_w
        + H_GAP
    )
    avail = inner_right - inner_left
    start = inner_left + max(0.0, (avail - content) / 2)

    # Supply inlet chip, fed from the left rounded corner.
    si_x = start + si_w / 2
    svg.pipe(left_x + CORNER_R, y, si_x - si_w / 2, y)
    svg.box(si_x, y, si, h=46)
    prev_right = si_x + si_w / 2

    # Common pre-splitter equipment (e.g. the loop pump).
    for comp in pre:
        cx = prev_right + H_GAP + COMP_W / 2
        svg.pipe(prev_right, y, cx - COMP_W / 2, y)
        _place_item(svg, comp, cx, y)
        prev_right = cx + COMP_W / 2

    split_x = prev_right + BRANCH_CLEAR + NODE_D / 2
    svg.pipe(prev_right, y, split_x, y)

    branch_left = split_x + BRANCH_CLEAR
    branch_right = branch_left + chain_w
    mix_x = branch_right + BRANCH_CLEAR + NODE_D / 2

    # Stack the parallel branches vertically, centered on the supply pipe.
    total = n * BRANCH_ROW_H
    first_y = y - total / 2 + BRANCH_ROW_H / 2
    for bi, branch in enumerate(branches):
        by = first_y + bi * BRANCH_ROW_H
        svg.pipe(split_x, y, split_x, by)
        svg.pipe(mix_x, by, mix_x, y)
        items = branch
        if items:
            count = len(items)
            w = COMP_W
            cw = count * w + (count - 1) * H_GAP
            cstart = branch_left + (chain_w - cw) / 2 + w / 2
            cs = [cstart + i * (w + H_GAP) for i in range(count)]
            svg.pipe(split_x, by, cs[0] - w / 2, by)
            for i in range(count - 1):
                svg.pipe(cs[i] + w / 2, by, cs[i + 1] - w / 2, by)
            svg.pipe(cs[-1] + w / 2, by, mix_x, by)
            for comp, cx in zip(items, cs):
                _place_item(svg, comp, cx, by)
        else:
            svg.pipe(split_x, by, mix_x, by)

    svg.node(split_x, y, splitter)
    svg.node(mix_x, y, mixer)
    prev_right = mix_x

    # Common post-mixer equipment.
    for comp in post:
        cx = prev_right + H_GAP + COMP_W / 2
        svg.pipe(prev_right, y, cx - COMP_W / 2, y)
        _place_item(svg, comp, cx, y)
        prev_right = cx + COMP_W / 2

    so_x = prev_right + H_GAP + so_w / 2
    svg.pipe(prev_right, y, so_x - so_w / 2, y)
    svg.box(so_x, y, so, h=46)
    svg.pipe(so_x + so_w / 2, y, right_x - CORNER_R, y)
    return so_x


def _render_demand(
    svg: _Svg, model: LoopModel, inner_left, inner_right, bottom_y, band_h,
    left_x, right_x,
):
    branches = model.demand_branches
    n = len(branches)
    splitter = CompInfo(
        cid="s" + uuid.uuid4().hex[:10], name="", type_label="Splitter",
        idd="", category="junction", fields=[],
    )
    mixer = CompInfo(
        cid="m" + uuid.uuid4().hex[:10], name="", type_label="Mixer",
        idd="", category="junction", fields=[],
    )
    di = CompInfo.boundary(model.demand_inlet)
    do = CompInfo.boundary(model.demand_outlet)

    # x anchors (right -> left flow), sized to the actual chip labels
    di_w = _chip_w(di.type_label)
    do_w = _chip_w(do.type_label)
    di_x = inner_right - di_w / 2 - 2
    split_x = di_x - di_w / 2 - 26 - NODE_D / 2
    do_x = inner_left + do_w / 2 + 2
    mix_x = do_x + do_w / 2 + 26 + NODE_D / 2

    svg.box(di_x, bottom_y, di, h=46)
    svg.node(split_x, bottom_y, splitter)
    svg.node(mix_x, bottom_y, mixer)
    svg.box(do_x, bottom_y, do, h=46)

    svg.pipe(di_x - di_w / 2, bottom_y, split_x + NODE_D / 2, bottom_y)
    svg.pipe(mix_x - NODE_D / 2, bottom_y, do_x + do_w / 2, bottom_y)
    # connect the demand inlet/outlet out to the rounded side corners
    svg.pipe(right_x - CORNER_R, bottom_y, di_x + di_w / 2, bottom_y)
    svg.pipe(do_x - do_w / 2, bottom_y, left_x + CORNER_R, bottom_y)

    branch_left = mix_x + 40
    branch_right = split_x - 40
    branch_span = branch_right - branch_left

    # vertical stack of branches centered on bottom_y
    row_h = COMP_H + 22
    total = n * row_h
    first_y = bottom_y - total / 2 + row_h / 2
    for bi, branch in enumerate(branches):
        by = first_y + bi * row_h
        # Flow runs splitter (right) -> ... -> mixer (left). The branch list is
        # ordered inlet-first (terminal, zone), so reverse it to place the
        # terminal nearest the splitter.
        items = list(reversed(branch))
        if items:
            w = COMP_W
            count = len(items)
            chain_w = count * w + (count - 1) * H_GAP
            cstart = branch_left + (branch_span - chain_w) / 2 + w / 2
            cs = []
            for i in range(count):
                cs.append(cstart + i * (w + H_GAP))
            # splitter (right) -> rightmost item -> ... -> leftmost item -> mixer (left)
            svg.pipe(split_x, bottom_y, split_x, by)
            svg.pipe(split_x, by, cs[-1] + w / 2, by)
            for i in range(count - 1):
                svg.pipe(cs[i + 1] - w / 2, by, cs[i] + w / 2, by)
            svg.pipe(cs[0] - w / 2, by, mix_x, by)
            svg.pipe(mix_x, by, mix_x, bottom_y)
            for comp, cx in zip(items, cs):
                if comp.category == "node":
                    svg.node(cx, by, comp)
                else:
                    svg.box(cx, by, comp)


# --------------------------------------------------------------------------- #
# Interactive HTML wrapper
# --------------------------------------------------------------------------- #

_CSS = """
.osm-loop {{ box-sizing: border-box; background: #e9ecef; border: 1px solid #c2c7cf;
  border-radius: 8px; padding: 8px; position: relative;
  font: 12px "Segoe UI", Arial, sans-serif; color: #1f2933; }}
.osm-loop * {{ box-sizing: border-box; }}
.osm-loop .toolbar {{ display: flex; gap: 4px; align-items: center; margin-bottom: 6px;
  user-select: none; }}
.osm-loop .toolbar .title {{ font-weight: 600; margin-right: 8px; font-size: 13px; }}
.osm-loop .toolbar .spacer {{ flex: 1 1 auto; }}
.osm-loop .toolbar button {{ cursor: pointer; border: 1px solid #aeb7c2; border-radius: 4px;
  padding: 3px 9px; background: #f4f6f9; color: #1f2933; font: inherit; }}
.osm-loop .toolbar button:hover {{ background: #fff; border-color: #4b5563; }}
.osm-loop .viewport {{ overflow: auto; background: #dfe3e8; border-radius: 6px;
  max-height: 640px; }}
.osm-loop .canvas {{ transform-origin: 0 0; }}
.osm-loop svg.loop-svg {{ display: block; }}
.osm-loop .band-outer {{ fill: #c7ccd3; stroke: #b3b9c2; stroke-width: 1; }}
.osm-loop .band-hole {{ fill: #dfe3e8; stroke: none; }}
.osm-loop .divider {{ stroke: #8b93a0; stroke-width: 1; stroke-dasharray: 5 4; }}
.osm-loop .band-label {{ fill: #5b6470; font-size: 11px; }}
.osm-loop .pipe {{ stroke: #3f4753; stroke-width: 2.4; stroke-linecap: round; }}
.osm-loop .flow-arrow {{ fill: #3f4753; stroke: none; }}
.osm-loop .ctrl-link {{ stroke: #d97706; stroke-width: 1.6; stroke-dasharray: 4 3; }}
.osm-loop .box {{ stroke: #9aa3b0; stroke-width: 1.1; filter: drop-shadow(0 1px 1px rgba(0,0,0,0.12)); }}
.osm-loop .chip {{ fill: #eef2f7; stroke: #9aa3b0; stroke-width: 1.1; }}
.osm-loop .t-chip {{ font-size: 10.5px; font-weight: 600; fill: #3f4753; }}
.osm-loop .comp:hover .chip {{ stroke: #2563eb; stroke-width: 1.7; }}
.osm-loop .comp.selected .chip {{ stroke: #2563eb; stroke-width: 2.2; }}
.osm-loop .group-box {{ fill: #f5f3ff; stroke: #7c3aed; stroke-width: 1.2; stroke-dasharray: 4 3; }}
.osm-loop .group-title {{ fill: #6d28d9; font-size: 10.5px; font-weight: 600; }}
.osm-loop .t-type {{ font-size: 10.5px; font-weight: 600; fill: #1f2933; }}
.osm-loop .t-name {{ font-size: 9.5px; fill: #5b6470; }}
.osm-loop .comp {{ cursor: pointer; }}
.osm-loop .comp .box, .osm-loop .comp .node-hit {{ transition: filter .1s; }}
.osm-loop .comp:hover .box {{ stroke: #2563eb; stroke-width: 1.8; }}
.osm-loop .node-hit {{ fill: transparent; }}
.osm-loop .comp.selected .box {{ stroke: #2563eb; stroke-width: 2.2; }}
.osm-loop .tooltip {{ position: absolute; z-index: 20; pointer-events: none;
  max-width: 290px; background: #1f2933; color: #f3f4f6; border-radius: 6px;
  padding: 8px 10px; font-size: 11px; line-height: 1.4; opacity: 0;
  transition: opacity .08s; box-shadow: 0 4px 14px rgba(0,0,0,0.3); }}
.osm-loop .tooltip.show {{ opacity: 1; }}
.osm-loop .tooltip .tt-type {{ font-weight: 700; }}
.osm-loop .tooltip .tt-name {{ color: #93c5fd; margin-bottom: 4px; }}
.osm-loop .tooltip table {{ border-collapse: collapse; }}
.osm-loop .tooltip td {{ padding: 1px 0; vertical-align: top; }}
.osm-loop .tooltip td.k {{ color: #cbd5e1; padding-right: 8px; white-space: nowrap; }}
.osm-loop .tooltip td.v {{ color: #f8fafc; }}
.osm-loop .tooltip .more {{ color: #94a3b8; font-style: italic; margin-top: 3px; }}
.osm-loop .panel {{ margin-top: 8px; background: #fff; border: 1px solid #c2c7cf;
  border-radius: 6px; padding: 0; display: none; max-height: 280px; overflow: auto; }}
.osm-loop .panel.show {{ display: block; }}
.osm-loop .panel .ph {{ display: flex; align-items: center; gap: 8px; padding: 8px 10px;
  position: sticky; top: 0; background: #f4f6f9; border-bottom: 1px solid #e2e6eb; }}
.osm-loop .panel .ph .dot {{ width: 12px; height: 12px; border-radius: 3px; flex: none; }}
.osm-loop .panel .ph .pt {{ font-weight: 700; }}
.osm-loop .panel .ph .pn {{ color: #5b6470; }}
.osm-loop .panel .ph .px {{ margin-left: auto; cursor: pointer; border: none;
  background: none; font-size: 16px; color: #5b6470; line-height: 1; }}
.osm-loop .panel table {{ width: 100%; border-collapse: collapse; font-size: 11.5px; }}
.osm-loop .panel td {{ padding: 4px 10px; border-bottom: 1px solid #eef1f5; vertical-align: top; }}
.osm-loop .panel td.k {{ color: #5b6470; width: 48%; }}
.osm-loop .panel td.v {{ color: #111827; font-weight: 500; }}
.osm-loop .panel .empty {{ padding: 12px; color: #5b6470; }}
"""

_JS = r"""
(function() {{
  var root = document.getElementById("{wid}");
  if (!root) return;
  var data = JSON.parse(root.querySelector('script.osm-data').textContent);
  var viewport = root.querySelector('.viewport');
  var canvas = root.querySelector('.canvas');
  var tooltip = root.querySelector('.tooltip');
  var panel = root.querySelector('.panel');
  var zoom = 1;

  function applyZoom() {{ canvas.style.transform = 'scale(' + zoom + ')'; }}
  root.querySelector('[data-act="in"]').onclick = function() {{ zoom = Math.min(3, zoom*1.25); applyZoom(); }};
  root.querySelector('[data-act="out"]').onclick = function() {{ zoom = Math.max(0.25, zoom/1.25); applyZoom(); }};
  root.querySelector('[data-act="reset"]').onclick = function() {{ zoom = 1; applyZoom(); }};
  root.querySelector('[data-act="fit"]').onclick = function() {{
    var svg = canvas.querySelector('svg');
    var vb = svg.viewBox.baseVal;
    zoom = Math.min((viewport.clientWidth - 8) / vb.width, 1.5);
    applyZoom();
  }};

  function fieldsTable(fields, limit) {{
    if (!fields.length) return '';
    var rows = fields;
    var more = 0;
    if (limit && fields.length > limit) {{ rows = fields.slice(0, limit); more = fields.length - limit; }}
    var html = '<table>';
    rows.forEach(function(f) {{
      html += '<tr><td class="k">' + esc(f[0]) + '</td><td class="v">' + esc(f[1]) + '</td></tr>';
    }});
    html += '</table>';
    if (more) html += '<div class="more">+' + more + ' more field' + (more>1?'s':'') + ' — click to view</div>';
    return html;
  }}
  function esc(s) {{ var d = document.createElement('div'); d.textContent = s; return d.innerHTML; }}

  function showTooltip(info, evt) {{
    var html = '<div class="tt-type">' + esc(info.type) + '</div>';
    if (info.name) html += '<div class="tt-name">' + esc(info.name) + '</div>';
    html += fieldsTable(info.fields, 6);
    if (!info.fields.length && !info.name) html += '<div class="more">No editable fields</div>';
    tooltip.innerHTML = html;
    tooltip.classList.add('show');
    moveTooltip(evt);
  }}
  function moveTooltip(evt) {{
    var r = root.getBoundingClientRect();
    var x = evt.clientX - r.left + 14;
    var y = evt.clientY - r.top + 14;
    var tw = tooltip.offsetWidth, th = tooltip.offsetHeight;
    if (x + tw > r.width) x = evt.clientX - r.left - tw - 14;
    if (y + th > r.height) y = Math.max(4, evt.clientY - r.top - th - 14);
    tooltip.style.left = x + 'px';
    tooltip.style.top = y + 'px';
  }}
  function hideTooltip() {{ tooltip.classList.remove('show'); }}

  function showPanel(info) {{
    var html = '<div class="ph"><span class="dot" style="background:' + info.accent + '"></span>';
    html += '<span class="pt">' + esc(info.type) + '</span>';
    if (info.name) html += '<span class="pn">' + esc(info.name) + '</span>';
    html += '<button class="px" title="Close">×</button></div>';
    if (info.fields.length) html += fieldsTable(info.fields, 0);
    else html += '<div class="empty">No editable fields for this object.</div>';
    panel.innerHTML = html;
    panel.classList.add('show');
    panel.querySelector('.px').onclick = function() {{ closePanel(); }};
  }}
  function closePanel() {{
    panel.classList.remove('show');
    var sel = root.querySelector('.comp.selected');
    if (sel) sel.classList.remove('selected');
  }}

  root.querySelectorAll('.comp').forEach(function(el) {{
    var info = data[el.getAttribute('data-cid')];
    if (!info) return;
    el.addEventListener('mouseenter', function(e) {{ showTooltip(info, e); }});
    el.addEventListener('mousemove', moveTooltip);
    el.addEventListener('mouseleave', hideTooltip);
    el.addEventListener('click', function(e) {{
      e.stopPropagation();
      var prev = root.querySelector('.comp.selected');
      if (prev) prev.classList.remove('selected');
      el.classList.add('selected');
      hideTooltip();
      showPanel(info);
    }});
  }});
}})();
"""


class LoopDiagram:
    """IPython-displayable interactive SVG loop diagram."""

    def __init__(self, model: LoopModel, width: int | str = "100%"):
        self.model = model
        self.width = width
        self._svg, self._info, self._w, self._h = _render_loop_svg(model)

    def __str__(self) -> str:
        return self._svg

    def _repr_mimebundle_(self, include=None, exclude=None):
        return {"text/html": self._repr_html_()}

    def _repr_html_(self) -> str:
        wid = "osm-loop-" + uuid.uuid4().hex
        # JSON for the info map; escape "</" so it can't terminate the script.
        payload = json.dumps(self._info, ensure_ascii=False).replace("</", "<\\/")
        css = _CSS.format(wid=wid)
        js = _JS.format(wid=wid)
        width_css = f"{self.width}px" if isinstance(self.width, int) else self.width
        return f"""
<div id="{wid}" class="osm-loop" style="max-width:{_esc(width_css)};">
  <style>{css}</style>
  <div class="toolbar">
    <span class="title">{_esc(self.model.title)}</span>
    <span class="spacer"></span>
    <button data-act="out" title="Zoom out">−</button>
    <button data-act="reset" title="Actual size">100%</button>
    <button data-act="in" title="Zoom in">+</button>
    <button data-act="fit" title="Fit width">Fit</button>
  </div>
  <div class="viewport"><div class="canvas">{self._svg}</div></div>
  <div class="tooltip"></div>
  <div class="panel"></div>
  <script class="osm-data" type="application/json">{payload}</script>
  <script>{js}</script>
</div>
"""


def render_air_loop(raw, *, minimize_demand: bool = False, width="100%") -> LoopDiagram:
    return LoopDiagram(extract_air_loop(raw, minimize_demand=minimize_demand), width=width)


def render_plant_loop(raw, *, width="100%") -> LoopDiagram:
    return LoopDiagram(extract_plant_loop(raw), width=width)


def render_doas(raw, *, width="100%") -> LoopDiagram:
    return LoopDiagram(extract_doas(raw), width=width)
