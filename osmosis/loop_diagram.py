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

import builtins
import html
import json
import re
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import Any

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
# Edit store — keeps raw SDK objects alive for in-panel editing
# --------------------------------------------------------------------------- #


@dataclass
class _EditEntry:
    """One editable field, registered so JS panel edits reach the SDK object.

    ``diagram_id``/``idd_type``/``field_name`` let an edit in one diagram be
    *broadcast* to the matching field of every same-typed component in the
    other selected diagrams of a gallery (see ``_osmosis_apply_edit_broadcast``).
    """

    raw: Any
    idx: int
    diagram_id: str | None
    idd_type: str
    field_name: str


# Maps a short UUID (field_id) -> _EditEntry. Populated by
# _component_fields_editable; consumed by the apply functions below.
_EDIT_STORE: dict[str, _EditEntry] = {}

# Diagram id in effect while a diagram is being extracted, so every field
# registered during that extraction is tagged with its owning diagram. Set via
# ``_diagram_context``; ``None`` for a standalone (non-gallery) diagram.
_CURRENT_DIAGRAM_ID: str | None = None


@contextmanager
def _diagram_context(diagram_id: str | None):
    """Tag every field registered during extraction with *diagram_id*."""
    global _CURRENT_DIAGRAM_ID
    prev = _CURRENT_DIAGRAM_ID
    _CURRENT_DIAGRAM_ID = diagram_id
    try:
        yield
    finally:
        _CURRENT_DIAGRAM_ID = prev


def _set_entry(entry: _EditEntry, value: str) -> bool:
    try:
        return bool(entry.raw.setString(entry.idx, value))
    except Exception:
        return False


def _osmosis_apply_edit(field_id: str, value: str) -> bool:
    """Apply a single field edit from the diagram panel to the live model.

    Called by JS via ``Jupyter.notebook.kernel.execute()``; registered in
    ``builtins`` so it is reachable without an import statement in that call.
    Returns True when the SDK accepted the new value.
    """
    entry = _EDIT_STORE.get(field_id)
    if entry is None:
        return False
    return _set_entry(entry, value)


def _osmosis_apply_edit_broadcast(
    field_id: str, value: str, diagram_ids_json: str = "",
) -> int:
    """Apply an edit to its field and broadcast it across selected diagrams.

    The edited field is written, then the same value is written to every field
    that shares the source's IDD object type *and* field name in any *other*
    diagram whose id is in ``diagram_ids_json`` (a JSON array of diagram ids).
    Same-type siblings within the source's own diagram are left untouched, so
    only the field the user actually edited changes there. Returns the number
    of fields written (including the source).
    """
    entry = _EDIT_STORE.get(field_id)
    if entry is None:
        return 0

    count = 1 if _set_entry(entry, value) else 0

    try:
        selected = set(json.loads(diagram_ids_json)) if diagram_ids_json else set()
    except (ValueError, TypeError):
        selected = set()

    for other_id, other in _EDIT_STORE.items():
        if other_id == field_id:
            continue
        if other.diagram_id is None or other.diagram_id not in selected:
            continue
        if other.diagram_id == entry.diagram_id:
            continue  # don't touch same-type siblings in the source diagram
        if other.idd_type == entry.idd_type and other.field_name == entry.field_name:
            if _set_entry(other, value):
                count += 1
    return count


# Register globally so JS-generated kernel.execute() calls need no import.
builtins._osmosis_apply_edit = _osmosis_apply_edit  # type: ignore[attr-defined]
builtins._osmosis_apply_edit_broadcast = _osmosis_apply_edit_broadcast  # type: ignore[attr-defined]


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


# Fallback unit lookup when IddField.units() is unavailable in the Python binding.
# Order matters: more specific patterns come first.
_FIELD_UNIT_HINTS: list[tuple[str, str]] = [
    ("temperature",    "C"),
    ("humidity ratio", "kgWater/kgDryAir"),
    ("mass flow rate", "kg/s"),
    ("flow rate",      "m3/s"),
    ("pressure",       "Pa"),
    ("capacity",       "W"),
    ("rated power",    "W"),
    ("fan power",      "W"),
]


def _field_unit_str(idd, i: int) -> str:
    """Return the E+ SI unit string for IDD field index *i*, or ``''``.

    Tries the IDD binding's ``units()`` accessor first; falls back to a
    field-name pattern table so units are populated even when the Python
    binding does not expose ``IddField.units()``.
    """
    try:
        opt = idd.getField(i)
        if not opt.is_initialized():
            return ""
        fobj = opt.get()
        # Primary: IDD-reported unit (handles OptionalString or plain str)
        try:
            u = fobj.units()
            if hasattr(u, "is_initialized"):
                result = u.get() if u.is_initialized() else ""
            else:
                result = str(u) if u else ""
            if result:
                return result
        except (AttributeError, Exception):
            pass
        # Fallback: derive from field name
        try:
            name = fobj.name().lower()
        except (AttributeError, Exception):
            return ""
        for substr, unit in _FIELD_UNIT_HINTS:
            if substr in name:
                return unit
    except (AttributeError, Exception):
        pass
    return ""


def _component_fields_editable(
    raw,
) -> tuple[list[tuple[str, str]], list[str], list[str]]:
    """Like ``_component_fields`` but also registers each field in ``_EDIT_STORE``.

    Returns ``(fields, field_ids, field_units)`` where ``field_ids[i]`` is the
    key that ``_osmosis_apply_edit`` uses to look up the raw object + field
    index for ``fields[i]``, and ``field_units[i]`` is the E+ SI unit string
    (e.g. ``"W"``, ``"m3/s"``, ``"C"``) for display-unit conversion.
    """
    fields: list[tuple[str, str]] = []
    field_ids: list[str] = []
    field_units: list[str] = []
    try:
        idd = raw.iddObject()
        num = raw.numFields()
    except (AttributeError, Exception):
        return fields, field_ids, field_units

    idd_type = _idd_type(raw)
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
            fid = "f" + uuid.uuid4().hex[:10]
            _EDIT_STORE[fid] = _EditEntry(
                raw=raw,
                idx=i,
                diagram_id=_CURRENT_DIAGRAM_ID,
                idd_type=idd_type,
                field_name=name.strip(),
            )
            fields.append((name.strip(), value))
            field_ids.append(fid)
            field_units.append(_field_unit_str(idd, i))
    return fields, field_ids, field_units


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
    if "WaterHeater" in idd:
        return "water_heater"
    if "WaterUse" in idd:
        return "water"
    if "Boiler" in idd:
        return "coil_heating"
    if "Chiller" in idd or "CoolingTower" in idd:
        return "coil_cooling"
    return "equipment"


# Accent colors per category (used for the icon badge + box top stripe).
_ACCENT = {
    "node": "#64748b",
    "boundary": "#475569",
    "endpoint": "#475569",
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
    "water": "#0891b2",
    "water_heater": "#b45309",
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
    # Parallel to fields: UUID keys into _EDIT_STORE. Empty string = read-only.
    field_ids: list[str] = field(default_factory=list)
    field_units: list[str] = field(default_factory=list)
    children: list["CompInfo"] = field(default_factory=list)  # unitary parts
    # For a setpoint manager: the name of the node it controls. Set only where
    # the extractor knows it (the DOAS walks its outdoor-air chain node by
    # node), and used by the renderer to pin the manager under that node
    # instead of parking it in the shared manager row.
    control_target: str = ""

    @classmethod
    def from_raw(cls, raw, *, category: str | None = None) -> "CompInfo":
        fields, field_ids, field_units = _component_fields_editable(raw)
        return cls(
            cid="c" + uuid.uuid4().hex[:10],
            name=raw.nameString().strip(),
            type_label=_type_label(raw),
            idd=_idd_type(raw),
            category=category or _category(raw),
            fields=fields,
            field_ids=field_ids,
            field_units=field_units,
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

    @classmethod
    def endpoint(cls, label: str) -> "CompInfo":
        """A loop endpoint (supply/demand inlet or outlet) — a real connection
        node, drawn as a node dot with a sleek label floating above the pipe
        (rather than a boxed pill)."""
        return cls(
            cid="e" + uuid.uuid4().hex[:10],
            name="",
            type_label=label,
            idd="",
            category="endpoint",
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
    # When True the supply/demand inlet and outlet are real connection nodes,
    # drawn as a node dot with a sleek label floating above the pipe. When False
    # (the DOAS, whose "inlet"/"outlet" are descriptive boundaries, not nodes)
    # they are drawn as labelled pills instead.
    endpoint_nodes: bool = True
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
    # Sizing parameters surfaced by clicking the central supply/demand divider:
    # Sizing:Plant for a plant loop, Sizing:System for an air loop, the
    # Controller:OutdoorAir for a DOAS.
    sizing_title: str = ""
    sizing_idd: str = ""
    sizing_fields: list[tuple[str, str]] = field(default_factory=list)
    sizing_field_ids: list[str] = field(default_factory=list)
    sizing_field_units: list[str] = field(default_factory=list)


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
                        # Skip the OA system itself; it is drawn on the
                        # supply chain. Keep nodes so their names are visible.
                        if _is_oa_system(oc):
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
                        if _is_oa_system(rc):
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


def _sizing_fields(obj) -> tuple[list[tuple[str, str]], list[str], list[str]]:
    """IDD fields (edit-store IDs, and E+ unit strings) of a sizing object, safely.

    Returns ``(fields, field_ids, field_units)``; all lists are empty on any failure.
    """
    if obj is None:
        return [], [], []
    try:
        return _component_fields_editable(obj)
    except (AttributeError, Exception):
        return [], [], []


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
        # Trace actual demand branch components (including nodes) via the
        # splitter/mixer so all connection nodes are visible.
        _, dem_branches, _ = _branched_side(
            raw, "demand", min_branches=1, keep_branch_nodes=True
        )
        if dem_branches:
            for branch_raw in dem_branches:
                branch: list[CompInfo] = []
                for comp in branch_raw:
                    if _is_mixer_splitter(comp):
                        continue
                    branch.append(CompInfo.from_raw(comp))
                branches.append(branch)
        else:
            # Fallback: just list zones with their terminals
            for zone in zones:
                branch = []
                term = _zone_terminal(zone)
                if term is not None:
                    branch.append(CompInfo.from_raw(term))
                branch.append(CompInfo.from_raw(zone, category="zone"))
                branches.append(branch)

    try:
        sizing = raw.sizingSystem()
    except (AttributeError, Exception):
        sizing = None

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
        sizing_title="System Sizing",
        sizing_idd=_idd_type(sizing) if sizing is not None else "",
        sizing_fields=(_sf := _sizing_fields(sizing))[0],
        sizing_field_ids=_sf[1],
        sizing_field_units=_sf[2],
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

    # Setpoint managers, tied to the node each one controls. A DOAS carries one
    # per controlled component (the forward translator does not add the
    # SetpointManager:MixedAir objects it would add on an ordinary air loop), so
    # they are pinned under their own node rather than listed in a row.
    title = raw.nameString().strip() or "DOAS"
    managers: list[CompInfo] = []
    for comp in comps:
        if not _is_node(comp):
            continue
        node_name = comp.nameString().strip()
        try:
            node_spms = list(_cast(comp, "Node").setpointManagers())
        except (AttributeError, Exception):
            continue
        for spm in node_spms:
            mgr = CompInfo.from_raw(spm, category="manager")
            mgr.control_target = node_name
            # The loop name is already the diagram title and the chip's type
            # line already says it is a setpoint manager; repeating either just
            # pushes the informative half of the name out of the box.
            if title and mgr.name.startswith(title):
                mgr.name = mgr.name[len(title):].strip(" -:") or mgr.name
            for suffix in (" Setpoint Manager", " SPM"):
                if mgr.name.endswith(suffix):
                    mgr.name = mgr.name[: -len(suffix)].strip() or mgr.name
                    break
            managers.append(mgr)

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

    def _shorten(info: CompInfo) -> CompInfo:
        """Drop the header's own name from a component label.

        Every component on a DOAS is normally named "<header> <role>", so the
        boxes would otherwise all show the same truncated prefix ("MUA-01/MUA-02
        OA He...") instead of the role that tells them apart.
        """
        if title and info.name.startswith(title):
            info.name = info.name[len(title):].strip(" -:") or info.name
        return info

    oa_components = [
        _shorten(CompInfo.from_raw(comp)) for comp in intake_raw
    ]
    supply = [_shorten(CompInfo.from_raw(comp)) for comp in treatment_raw]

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
            if _is_oa_system(rc):
                continue
            relief_components.append(_shorten(CompInfo.from_raw(rc)))
    except (AttributeError, Exception):
        pass

    branches = [
        [CompInfo.from_raw(loop, category="airloop")]
        for loop in raw.airLoops()
    ]

    # A DOAS has no sizing object of its own; surface the outdoor-air
    # controller (min/max OA flow, economizer) instead.
    try:
        controller = oa_raw.getControllerOutdoorAir()
    except (AttributeError, Exception):
        controller = None

    return LoopModel(
        title=title,
        supply=supply,
        demand_branches=branches,
        oa_components=oa_components,
        relief_components=relief_components,
        relief_lane=True,
        show_supply_inlet=False,
        endpoint_nodes=False,
        managers=managers,
        supply_inlet=inlet_label,
        supply_outlet=outlet_label,
        demand_label="Air Loops Served",
        demand_inlet="To Air Loops",
        demand_outlet="Return from Loops",
        sizing_title="Outdoor Air Controller",
        sizing_idd=_idd_type(controller) if controller is not None else "",
        sizing_fields=(_sf2 := _sizing_fields(controller))[0],
        sizing_field_ids=_sf2[1],
        sizing_field_units=_sf2[2],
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


def _branched_side(loop, side: str, *, min_branches: int = 2,
                   keep_branch_nodes: bool = False):
    """Return ``(pre, branches, post)`` of raw components for a loop side.

    ``pre``/``post`` are the common equipment before the splitter and after the
    mixer; ``branches`` is one list per parallel branch. Returns
    ``(None, [], [])`` when the side has fewer than ``min_branches`` parallel
    branches, in which case the caller should fall back to a single linear
    chain. When ``keep_branch_nodes`` is set, each branch keeps the connection
    nodes around its equipment so their names stay visible.
    """
    try:
        splitter = getattr(loop, f"{side}Splitter")()
        mixer = getattr(loop, f"{side}Mixer")()
        outlets = list(splitter.outletModelObjects())
    except (AttributeError, Exception):
        return None, [], []

    if len(outlets) < min_branches:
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

    pre = _trace(inlet_node, splitter)
    post = _trace(mixer, outlet_node)

    branches = []
    for i in range(len(outlets)):
        start = _optional_get(splitter.outletModelObject(i))
        end = _optional_get(mixer.inletModelObject(i))
        traced = _trace(start, end)
        branches.append(traced)
    return pre, branches, post


def extract_plant_loop(raw) -> LoopModel:
    def _chain(components) -> list[CompInfo]:
        items: list[CompInfo] = []
        for comp in components:
            if _is_mixer_splitter(comp):
                continue
            items.append(CompInfo.from_raw(comp))
        return items

    def _wrap_branches(branches, *, drop_nodes: bool = False) -> list[list[CompInfo]]:
        return [
            [
                CompInfo.from_raw(c)
                for c in branch
                if not (drop_nodes and _is_node(c))
            ]
            for branch in branches
        ]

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

    def _wrap_chain(components) -> list[CompInfo]:
        # Keep connection nodes (their names matter) but drop the splitter/mixer
        # junctions, which are drawn separately as "X" marks.
        return [
            CompInfo.from_raw(c) for c in components if not _is_mixer_splitter(c)
        ]

    # Supply side: render parallel branches when present, else a linear chain.
    # Keep all nodes so their names are visible for inspection.
    sup_pre, sup_branches, sup_post = _branched_side(raw, "supply",
                                                      keep_branch_nodes=True)
    if sup_pre is not None:
        supply = []
        supply_pre = _wrap_chain(sup_pre)
        supply_branches = _wrap_branches(sup_branches, drop_nodes=False)
        supply_post = _wrap_chain(sup_post)
    else:
        supply = _chain(raw.supplyComponents())
        supply_pre, supply_branches, supply_post = [], [], []

    # Demand side: a single coil is the common case. Treat one branch like a
    # branch too (min_branches=1) and keep its connection nodes so their names
    # show; the renderer spaces nodes at their true width so the piping stays
    # continuous instead of breaking up.
    _, dem_branches, _ = _branched_side(
        raw, "demand", min_branches=1, keep_branch_nodes=True
    )
    if dem_branches:
        demand_branches = _wrap_branches(dem_branches)
    else:
        demand_branches = [_wrap_chain(raw.demandComponents())]

    try:
        sizing = raw.sizingPlant()
    except (AttributeError, Exception):
        sizing = None

    return LoopModel(
        title=raw.nameString().strip() or "Plant Loop",
        supply=supply,
        demand_branches=demand_branches,
        managers=managers,
        demand_label="Demand Side",
        supply_pre=supply_pre,
        supply_branches=supply_branches,
        supply_post=supply_post,
        sizing_title="Plant Sizing",
        sizing_idd=_idd_type(sizing) if sizing is not None else "",
        sizing_fields=(_sf3 := _sizing_fields(sizing))[0],
        sizing_field_ids=_sf3[1],
        sizing_field_units=_sf3[2],
    )


# --------------------------------------------------------------------------- #
# SVG icons (drawn centered on 0,0, ~ -11..11)
# --------------------------------------------------------------------------- #


def _icon(category: str) -> str:
    s = '<g stroke="#ffffff" stroke-width="1.6" fill="none" ' \
        'stroke-linecap="round" stroke-linejoin="round">'
    e = "</g>"
    if category == "fan":
        # An axial fan: a ring with four swept blades around a hub.
        blade = "M0,0 Q 6.5,-1.4 8,-8 Q 1.8,-6.4 0,0 Z"
        return (
            s + '<circle cx="0" cy="0" r="9.2"/>' + e
            + '<g fill="#ffffff" stroke="none">'
            + f'<path d="{blade}"/>'
            + f'<g transform="rotate(90)"><path d="{blade}"/></g>'
            + f'<g transform="rotate(180)"><path d="{blade}"/></g>'
            + f'<g transform="rotate(270)"><path d="{blade}"/></g>'
            + '<circle cx="0" cy="0" r="1.7"/>'
            + "</g>"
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
        # A centrifugal pump: a circle with an impeller triangle pointing in the
        # direction of flow.
        return (
            s + '<circle cx="0" cy="0" r="8.5"/>' + e
            + '<path d="M-2.6,-5 L6,0 L-2.6,5 Z" fill="#ffffff" stroke="none"/>'
        )
    if category == "water":
        # Water use connections: a water droplet.
        return (
            '<path d="M0,-9 C5.2,-2.5 5.6,3.6 0,7.6 C-5.6,3.6 -5.2,-2.5 0,-9 Z" '
            'fill="#ffffff" stroke="none"/>'
        )
    if category == "water_heater":
        # A storage water heater: a tank with a flame at the base.
        return (
            s + '<rect x="-6" y="-8.5" width="12" height="17" rx="3"/>'
            '<path d="M-6,-2.5 H6"/>' + e
            + '<path d="M0,1 C2.2,3 1.2,5.4 0,6 C-1.2,5.4 -2.2,3 0,1 Z" '
            'fill="#ffffff" stroke="none"/>'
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
NODE_D = 24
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


def _manager_chip_label(mgr: CompInfo) -> str:
    """Chip label for a manager pinned under the node it controls.

    Drops the "Setpoint Manager" prefix: the lane, the accent colour and the
    dashed drop to the node already say what it is, and the remaining words
    (e.g. "Outdoor Air Reset") are the part a reader needs.
    """
    label = mgr.type_label
    for prefix in ("Setpoint Manager ", "SetpointManager "):
        if label.startswith(prefix):
            return label[len(prefix):] or label
    return label


def _chip_w(label: str) -> float:
    """Width of a boundary chip sized to fit its label."""
    return max(48.0, 18.0 + len(label) * 5.0)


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
        label = _ellipsize((comp.name or comp.type_label or "").strip(), 22)
        text = (
            f'<text x="0" y="22" text-anchor="middle" class="t-node">'
            f'{_esc(label)}</text>'
            if label
            else ""
        )
        self.add(
            f'<g class="comp node-comp" data-cid="{comp.cid}" '
            f'transform="translate({cx:.1f},{cy:.1f})">'
            f'<circle r="{NODE_D / 2:.1f}" class="node-hit"/>'
            f'<circle r="7" fill="#e2e8f0" stroke="#475569" stroke-width="1.3"/>'
            f'<path d="M-3,-3 L3,3 M-3,3 L3,-3" stroke="#475569" '
            f'stroke-width="1.3" fill="none"/>{text}</g>'
        )

    def boundary_chip(
        self, cx: float, cy: float, comp: CompInfo, *, h: float = 24,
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
        dot_x = x + 10
        self.add(
            f'<circle cx="{dot_x:.1f}" cy="{cy:.1f}" r="3.5" fill="#cbd2db" '
            f'stroke="#64748b" stroke-width="1.0"/>'
        )
        self.add(
            f'<text x="{x + 18:.1f}" y="{cy + 3.5:.1f}" class="t-chip">'
            f"{_esc(label)}</text>"
        )
        self.add("</g>")

    def endpoint_label(
        self, cx: float, cy: float, w: float, comp: CompInfo,
    ) -> None:
        """A loop endpoint (supply/demand inlet or outlet) drawn as a plain
        label floating above the pipe.

        These are boundary markers, not inspectable node objects, so they carry
        no click target — the pipe runs straight through underneath, matching
        the non-interactive OA-node label on the air loop.
        """
        # Keep the loop pipe continuous through the label's slot.
        self.pipe(cx - w / 2, cy, cx + w / 2, cy)
        label = comp.type_label
        if label:
            self.add(
                f'<text x="{cx:.1f}" y="{cy - 13:.1f}" text-anchor="middle" '
                f'class="t-endpoint">{_esc(label)}</text>'
            )

    def gauge(self, cx: float, cy: float, comp: CompInfo, accent: str) -> None:
        """A setpoint dial mounted on a loop pipe, tied to *comp*.

        Marks where a setpoint manager controls the loop. It shares its
        component id with the manager's box, so hovering or clicking either one
        surfaces the same details.
        """
        self.add(f'<g class="comp gauge" data-cid="{comp.cid}">')
        self.add(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="13" class="gauge-bg"/>')
        # A 180-degree dial arc across the top, with a needle and hub.
        self.add(
            f'<path d="M {cx - 8:.1f} {cy + 3:.1f} A 8 8 0 0 1 {cx + 8:.1f} '
            f'{cy + 3:.1f}" class="gauge-arc" style="stroke:{accent}"/>'
        )
        self.add(
            f'<path d="M {cx:.1f} {cy + 3:.1f} L {cx + 4.5:.1f} {cy - 5.5:.1f}" '
            f'class="gauge-needle" style="stroke:{accent}"/>'
        )
        self.add(f'<circle cx="{cx:.1f}" cy="{cy + 3:.1f}" r="1.8" fill="{accent}"/>')
        self.add("</g>")

    def oa_arrow(
        self, cx: float, cy: float, label: str, direction: str = "right",
    ) -> None:
        """A sleek arrow indicator for outdoor air intake or relief exhaust.

        ``direction`` is 'right' (intake flowing into the loop) or 'left'
        (relief flowing out to exhaust).
        """
        # Arrow dimensions
        shaft_len = 22
        head = 7
        if direction == "right":
            # Arrow pointing right: shaft starts left, head on right
            sx = cx - shaft_len / 2
            ex = cx + shaft_len / 2
            d = (f"M {sx:.1f} {cy:.1f} L {ex:.1f} {cy:.1f} "
                 f"M {ex - head:.1f} {cy - head / 2:.1f} L {ex:.1f} {cy:.1f} "
                 f"L {ex - head:.1f} {cy + head / 2:.1f}")
        else:
            # Arrow pointing left: shaft starts right, head on left
            sx = cx + shaft_len / 2
            ex = cx - shaft_len / 2
            d = (f"M {sx:.1f} {cy:.1f} L {ex:.1f} {cy:.1f} "
                 f"M {ex + head:.1f} {cy - head / 2:.1f} L {ex:.1f} {cy:.1f} "
                 f"L {ex + head:.1f} {cy + head / 2:.1f}")
        self.add(
            f'<g class="oa-arrow">'
            f'<path d="{d}" stroke="#0e7490" stroke-width="2.2" fill="none" '
            f'stroke-linecap="round" stroke-linejoin="round"/>'
            f'<text x="{cx:.1f}" y="{cy - 12:.1f}" text-anchor="middle" '
            f'class="t-oa-label">{_esc(label)}</text></g>'
        )

    def box(
        self, cx: float, cy: float, comp: CompInfo, *,
        w: float = COMP_W, h: float = COMP_H,
    ) -> None:
        if comp.category == "boundary":
            self.boundary_chip(cx, cy, comp, h=min(h, 30))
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
            "field_ids": comp.field_ids,
            "field_units": comp.field_units,
        }


def _item_width(comp: CompInfo, child_w: float) -> float:
    if comp.category == "node":
        return NODE_D
    if comp.category in ("boundary", "endpoint"):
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


CHIP_W = 72        # width of inlet/outlet boundary chips
BRANCH_CLEAR = 40  # horizontal clearance between a splitter/mixer and branches


def _chain_width(items: list[CompInfo], child_w: float = CHILD_W) -> float:
    """Total width of a horizontal run of items at their true item widths."""
    if not items:
        return 0.0
    return sum(_item_width(c, child_w) for c in items) + (len(items) - 1) * H_GAP


def _layout_centers(
    items: list[CompInfo], region_left: float, region_w: float,
    child_w: float = CHILD_W,
) -> list[tuple[CompInfo, float, float]]:
    """Place *items* left-to-right, centered in a region; return (comp, cx, w)."""
    widths = [_item_width(c, child_w) for c in items]
    chain_w = sum(widths) + (len(items) - 1) * H_GAP
    cursor = region_left + max(0.0, (region_w - chain_w) / 2)
    out: list[tuple[CompInfo, float, float]] = []
    for comp, w in zip(items, widths):
        out.append((comp, cursor + w / 2, w))
        cursor += w + H_GAP
    return out


def _branch_chain_w(branches: list[list[CompInfo]]) -> float:
    """Width of the widest parallel branch chain (at true item widths)."""
    return max((_chain_width(b) for b in branches), default=COMP_W) or COMP_W


def _branched_span(pre, branches, post) -> float:
    """Horizontal width consumed by a branched (splitter/mixer) side."""
    return (
        2 * CHIP_W
        + _chain_width(pre) + _chain_width(post)
        + 2 * (H_GAP if pre else 0) + 2 * (H_GAP if post else 0)
        + 2 * NODE_D                      # splitter + mixer
        + 2 * BRANCH_CLEAR                # clearance either side of branches
        + _branch_chain_w(branches)
        + 6 * H_GAP
    )


def _place_item(svg: "_Svg", comp: CompInfo, cx: float, cy: float, child_w=CHILD_W) -> None:
    """Draw a single component as a node, unitary group, or box."""
    if comp.category == "node":
        svg.node(cx, cy, comp)
    elif comp.category == "endpoint":
        svg.endpoint_label(cx, cy, _item_width(comp, child_w), comp)
    elif comp.children:
        svg.group(cx, cy, comp, child_w)
    else:
        svg.box(cx, cy, comp)


def _endpoint(model: LoopModel, label: str) -> CompInfo:
    """A loop inlet/outlet: a sleek node-with-label for real connection nodes
    (plant and air loops), or a labelled pill where it is only a boundary."""
    return CompInfo.endpoint(label) if model.endpoint_nodes else CompInfo.boundary(label)


def _place_endpoint(svg: "_Svg", comp: CompInfo, cx: float, cy: float) -> None:
    """Draw a loop endpoint as a node-with-label, or a boundary pill."""
    if comp.category == "endpoint":
        svg.endpoint_label(cx, cy, _chip_w(comp.type_label), comp)
    else:
        svg.box(cx, cy, comp, h=30)


def _render_loop_svg(model: LoopModel) -> tuple[str, dict, int, int]:
    svg = _Svg()
    child_w = CHILD_W

    supply_branched = bool(model.supply_branches)

    # Build the ordered supply row (with inlet/outlet boundary chips). The DOAS
    # omits the inlet chip: its outdoor air enters from outside the loop via the
    # intake branch instead.
    so = _endpoint(model, model.supply_outlet)
    lead = [_endpoint(model, model.supply_inlet)] if model.show_supply_inlet else []
    supply_row = lead + model.supply + [so]

    # Compute supply widths and total inner width.
    widths = [_item_width(c, child_w) for c in supply_row]
    supply_span = sum(widths) + H_GAP * (len(widths) - 1)
    supply_req = _branched_span(
        model.supply_pre, model.supply_branches, model.supply_post
    ) if supply_branched else supply_span

    # Demand layout: splitter + stacked branches + mixer (drawn right->left).
    n_branches = len(model.demand_branches)
    max_branch_w = max(
        (_chain_width(b) for b in model.demand_branches), default=0.0
    )
    demand_inner = (
        _chip_w(model.demand_inlet)
        + _chip_w(model.demand_outlet)
        + 2 * (NODE_D + 2 * BRANCH_CLEAR)  # splitter/mixer + clearances
        + max_branch_w
        + 2 * H_GAP
    )

    inner_w = max(supply_req, demand_inner, 360)

    # The DOAS relief lane (exhaust arrow + relief equipment + return arrow)
    # sits above the supply row; widen the canvas to fit it.
    if model.relief_lane:
        ARROW_W_CALC = 44
        relief_lane_need = (
            2 * (ARROW_W_CALC + H_GAP)  # exhaust and return arrows
            + sum(_oa_item_width(c) for c in model.relief_components)
            + H_GAP * max(0, len(model.relief_components) - 1)
            + 40
        )
        inner_w = max(inner_w, relief_lane_need)

    # The outdoor-air intake chain is drawn to the left of the OA mixer (air
    # loop) or OA mixing box (DOAS); widen the canvas when the chain would
    # otherwise run off the left edge.
    if (model.has_oa or model.relief_lane) and not supply_branched:
        oa_chain = model.oa_components
        ARROW_W = 44
        oa_need = (
            ARROW_W + H_GAP  # arrow indicator
            + sum(_oa_item_width(c) for c in oa_chain)
            + H_GAP * max(0, len(oa_chain) - 1)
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
                relief_chain = model.relief_components
                relief_need = (
                    36
                    + sum(_oa_item_width(c) for c in relief_chain)
                    + H_GAP * max(0, len(relief_chain) - 1)
                    + ARROW_W + H_GAP  # arrow indicator at end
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
    # Managers that name the node they control (a DOAS header) are pinned in a
    # lane directly under the supply row; everything else keeps the shared row.
    pinned_mgrs = [m for m in model.managers if m.control_target]
    floating_mgrs = [m for m in model.managers if not m.control_target]
    MGR_H = 44.0
    mgr_stack = 1
    for target in {m.control_target for m in pinned_mgrs}:
        mgr_stack = max(
            mgr_stack, sum(1 for m in pinned_mgrs if m.control_target == target)
        )
    if pinned_mgrs:
        mgr_block = mgr_stack * MGR_H + (mgr_stack - 1) * 8 + 26
    elif floating_mgrs:
        mgr_block = COMP_H + 18
    else:
        mgr_block = 0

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
        # supply/demand divider — below the manager lane, so the band labels
        # and the sizing pill never run under a manager chip.
        mid = hole_y + mgr_block + (hole_h - mgr_block) / 2
        svg.add(
            f'<line x1="{hole_x + 8:.1f}" y1="{mid:.1f}" x2="{hole_x + hole_w - 8:.1f}" '
            f'y2="{mid:.1f}" class="divider"/>'
        )
        svg.add(
            f'<text x="{hole_x + 14:.1f}" y="{mid - 11:.1f}" class="band-label">'
            f"Supply Equipment</text>"
        )
        svg.add(
            f'<text x="{hole_x + 14:.1f}" y="{mid + 21:.1f}" class="band-label">'
            f"{_esc(model.demand_label)}</text>"
        )
        # Clicking the divider opens the loop's sizing parameters. A pill in the
        # center of the hollow marks it as interactive.
        if model.sizing_title:
            sizing = CompInfo(
                cid="z" + uuid.uuid4().hex[:10],
                name=model.sizing_title,
                type_label=model.sizing_title,
                idd=model.sizing_idd,
                category="manager",
                fields=model.sizing_fields,
                field_ids=model.sizing_field_ids,
                field_units=model.sizing_field_units,
            )
            svg._register(sizing)
            pill_w, pill_h = 168.0, 30.0
            px = hole_x + hole_w / 2 - pill_w / 2
            py = mid - pill_h / 2
            svg.add(f'<g class="comp sizing-hit" data-cid="{sizing.cid}">')
            svg.add(
                f'<rect x="{px:.1f}" y="{py:.1f}" width="{pill_w:.1f}" '
                f'height="{pill_h:.1f}" rx="15" class="sizing-pill"/>'
            )
            svg.add(
                f'<text x="{hole_x + hole_w / 2:.1f}" y="{mid + 4:.1f}" '
                f'class="sizing-pill-text" text-anchor="middle">'
                f'ⓘ {_esc(model.sizing_title)}</text>'
            )
            svg.add("</g>")

    # --- closing verticals + rounded corners ---
    # Drawn before the equipment so a chip sitting near a corner is painted
    # over the pipe rather than sliced by it.
    svg.pipe(left_x, top_y + CORNER_R, left_x, bottom_y - CORNER_R)
    svg.pipe(right_x, top_y + CORNER_R, right_x, bottom_y - CORNER_R)
    svg.corner(left_x, top_y, CORNER_R, "tl")
    svg.corner(right_x, top_y, CORNER_R, "tr")
    svg.corner(left_x, bottom_y, CORNER_R, "bl")
    svg.corner(right_x, bottom_y, CORNER_R, "br")

    # --- supply piping + components ---
    oa_cx = None  # x-center of the OA mixing box, shared with the relief loop
    so_cx = right_x - CORNER_R
    # Node label -> x center, so a setpoint manager can be drawn under the node
    # it actually controls.
    node_centers: dict[str, float] = {}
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
            # Node chips carry their name; the inlet/outlet chips (drawn as
            # endpoints or boundaries depending on the loop) carry it as their
            # label. Either way it is what a setpoint manager points at.
            if comp.category in ("node", "endpoint", "boundary"):
                key = comp.name if comp.category == "node" else comp.type_label
                if key:
                    node_centers[key] = cx
            if comp.category == "node":
                svg.node(cx, top_y, comp)
            elif comp.category == "endpoint":
                svg.endpoint_label(cx, top_y, w, comp)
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

    # --- managers (float in hollow middle) ---
    # Setpoint managers get a dial mounted on the right vertical arm, with the
    # manager box linked to it (it controls a node on the loop). Other managers
    # (e.g. availability) act on the whole loop and keep a link to the supply
    # outlet. Gauges are collected and drawn last so they sit on top of the pipe.
    setpoint_gauges: list[tuple[float, float, CompInfo]] = []

    # Pinned managers: a chip in the lane under the node each one controls,
    # joined to it by a short dashed drop. No crossing links, no repeated loop
    # name, and the reader can see at a glance which component each governs.
    lane_left = None
    if pinned_mgrs:
        lane_y = band_top + supply_band_h + 14 + MGR_H / 2
        by_node: dict[str, list[CompInfo]] = {}
        for mgr in pinned_mgrs:
            by_node.setdefault(mgr.control_target, []).append(mgr)

        placed = {n: node_centers[n] for n in by_node if n in node_centers}
        for node_name, mgrs in by_node.items():
            if node_name not in placed:
                # Its node is not on the drawn row — keep it in the shared row.
                floating_mgrs.extend(mgrs)

        # Chips are all one width: the widest that still leaves a gap between
        # neighbours *after* a chip on an edge node is pulled back inside the
        # figure. Clamping narrows the gaps, so solve for it rather than
        # iterating (the naive fixed point oscillates).
        def _fits(w: float) -> bool:
            clamped = sorted(
                min(max(cx, inner_left + w / 2 + 4), inner_right - w / 2 - 4)
                for cx in placed.values()
            )
            gap = min((b2 - a2 for a2, b2 in zip(clamped, clamped[1:])), default=1e9)
            return gap >= w + 12

        lo, hi = 116.0, 190.0
        chip_w = lo
        if _fits(hi):
            chip_w = hi
        else:
            for _ in range(18):
                mid_w = (lo + hi) / 2
                if _fits(mid_w):
                    lo = chip_w = mid_w
                else:
                    hi = mid_w

        for node_name, mgrs in by_node.items():
            cx = placed.get(node_name)
            if cx is None:
                continue
            # Keep the chip inside the figure even when its node sits at the edge.
            cx = min(max(cx, inner_left + chip_w / 2 + 4), inner_right - chip_w / 2 - 4)
            lane_left = cx - chip_w / 2 if lane_left is None else min(lane_left, cx - chip_w / 2)
            for k, mgr in enumerate(mgrs):
                cy = lane_y + k * (MGR_H + 8)
                # Starts below the node's own label so the dashes do not
                # strike through the node name.
                svg.add(
                    f'<path d="M {placed[node_name]:.1f} {top_y + 28:.1f} '
                    f'V {cy - MGR_H / 2 - 5:.1f} H {cx:.1f} V {cy - MGR_H / 2:.1f}" '
                    f'class="ctrl-link" fill="none"/>'
                )
                svg.box(
                    cx, cy, replace(mgr, type_label=_manager_chip_label(mgr)),
                    w=chip_w, h=MGR_H,
                )
        # Lane caption, only where it fits clear of the leftmost chip.
        caption = "Setpoint Control"
        caption_w = len(caption) * 6.1
        if lane_left is not None and lane_left - (inner_left + 14) > caption_w + 14:
            svg.add(
                f'<text x="{inner_left + 14:.1f}" y="{lane_y + 4:.1f}" '
                f'class="band-label">{caption}</text>'
            )

    if floating_mgrs:
        my = band_top + supply_band_h + 8 + COMP_H / 2
        mgr_w = 176
        mx = inner_right - mgr_w / 2 - 8
        gap = 10
        gauge_n = 0
        for i, mgr in enumerate(floating_mgrs):
            cxx = mx - i * (mgr_w + gap)
            svg.box(cxx, my, mgr, w=mgr_w, h=COMP_H)
            box_right = cxx + mgr_w / 2
            if "SetpointManager" in mgr.idd:
                gy = min(
                    top_y + CORNER_R + 30 + gauge_n * 40,
                    bottom_y - CORNER_R - 14,
                )
                elbow_x = (box_right + right_x) / 2
                svg.add(
                    f'<path d="M {box_right:.1f} {my:.1f} H {elbow_x:.1f} '
                    f'V {gy:.1f} H {right_x - 13:.1f}" class="ctrl-link" '
                    f'fill="none"/>'
                )
                setpoint_gauges.append((right_x, gy, mgr))
                gauge_n += 1
            else:
                svg.add(
                    f'<line x1="{so_cx:.1f}" y1="{top_y + COMP_H / 2:.1f}" '
                    f'x2="{cxx:.1f}" y2="{my - COMP_H / 2:.1f}" class="ctrl-link"/>'
                )

    # --- demand: splitter / branches / mixer (right -> left) ---
    if model.demand_branches and any(model.demand_branches):
        _render_demand(
            svg, model, inner_left, inner_right, bottom_y, demand_band_h,
            left_x, right_x,
        )

    # Setpoint dials sit on top of the loop pipe they are mounted on.
    for gx, gy, mgr in setpoint_gauges:
        svg.gauge(gx, gy, mgr, _ACCENT.get("manager", "#d97706"))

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

    Outdoor Air enters at the left with a sleek arrow, passes through any
    intake equipment (with nodes between each), and drops down into the OA
    mixing box on the supply row.
    """
    chain = model.oa_components  # already includes nodes from extraction
    ARROW_W = 44
    if chain:
        widths = [_oa_item_width(c) for c in chain]
        total = sum(widths) + H_GAP * (len(chain) - 1)
        x_cursor = oa_cx - 46 - total
        centers: list[float] = []
        for w in widths:
            centers.append(x_cursor + w / 2)
            x_cursor += w + H_GAP
        # Arrow to the left
        arrow_cx = centers[0] - widths[0] / 2 - H_GAP - ARROW_W / 2
        svg.oa_arrow(arrow_cx, oa_y, "Outdoor Air", direction="right")
        svg.pipe(arrow_cx + ARROW_W / 2, oa_y, centers[0] - widths[0] / 2, oa_y)
        for (a, wa), (b, wb) in zip(zip(centers, widths), zip(centers[1:], widths[1:])):
            svg.pipe(a + wa / 2, oa_y, b - wb / 2, oa_y)
        last_right = centers[-1] + widths[-1] / 2
        svg.pipe(last_right, oa_y, oa_cx, oa_y)
        _oa_flow_arrow(svg, (last_right + oa_cx) / 2, oa_y, "right")
        for comp, cx, w in zip(chain, centers, widths):
            if comp.category == "node":
                svg.node(cx, oa_y, comp)
            else:
                svg.box(cx, oa_y, comp, w=w, h=48)
    else:
        # No intake components; just an arrow dropping into the mixer
        arrow_cx = oa_cx - 60
        svg.oa_arrow(arrow_cx, oa_y, "Outdoor Air", direction="right")
        svg.pipe(arrow_cx + ARROW_W / 2, oa_y, oa_cx, oa_y)
        _oa_flow_arrow(svg, (arrow_cx + oa_cx) / 2, oa_y, "right")

    # Drop from the intake down into the OA mixing box on the supply row.
    mix_top = top_y - COMP_H / 2
    svg.pipe(oa_cx, oa_y, oa_cx, mix_top)
    _oa_flow_arrow(svg, oa_cx, (oa_y + mix_top) / 2, "down")


def _render_doas_relief(
    svg: _Svg, model: LoopModel, inner_left, inner_right, rel_y, top_y, anchor_cx
):
    """Draw the DOAS relief loop above the outdoor-air treatment chain.

    The served loops' return air enters at the right with an arrow indicator,
    flows right -> left through the relief equipment (with nodes between), and
    leaves at the left with an exhaust arrow. The shared air-to-air ERV sits
    on this loop; a dashed heat-recovery connector ties it down to the OA mixing
    box on the supply row.
    """
    ARROW_W = 44

    # Lane order is left (exhaust) -> right (return): the reverse of the
    # return -> exhaust flow order held in ``relief_components``.
    lane = list(reversed(model.relief_components))
    widths = [_oa_item_width(c) for c in lane]
    # Reserve space for arrows on both ends
    total = (
        ARROW_W + H_GAP  # exhaust arrow on left
        + sum(widths) + H_GAP * max(0, len(lane) - 1)
        + H_GAP + ARROW_W  # return arrow on right
    )
    start = inner_left + max(0.0, ((inner_right - inner_left) - total) / 2)

    # Left exhaust arrow
    exhaust_cx = start + ARROW_W / 2
    svg.oa_arrow(exhaust_cx, rel_y, model.relief_air_label, direction="left")

    # Place components
    centers: list[float] = []
    x = start + ARROW_W + H_GAP
    for w in widths:
        centers.append(x + w / 2)
        x += w + H_GAP

    # Right return arrow
    return_cx = x + ARROW_W / 2
    svg.oa_arrow(return_cx, rel_y, model.relief_return_label, direction="left")

    # Connect exhaust arrow to first component
    if centers:
        svg.pipe(exhaust_cx + ARROW_W / 2, rel_y, centers[0] - widths[0] / 2, rel_y)
        # Connect last component to return arrow
        svg.pipe(centers[-1] + widths[-1] / 2, rel_y, return_cx - ARROW_W / 2, rel_y)
    else:
        svg.pipe(exhaust_cx + ARROW_W / 2, rel_y, return_cx - ARROW_W / 2, rel_y)

    # Inter-component pipes with flow arrows
    for (a, wa), (b, wb) in zip(zip(centers, widths), zip(centers[1:], widths[1:])):
        svg.pipe(a + wa / 2, rel_y, b - wb / 2, rel_y)
        _oa_flow_arrow(svg, (a + wa / 2 + b - wb / 2) / 2, rel_y, "left")

    erv_lane_cx = None
    for comp, cx, w in zip(lane, centers, widths):
        if comp.category == "node":
            svg.node(cx, rel_y, comp)
        else:
            svg.box(cx, rel_y, comp, w=w, h=48)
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

    The intake chain enters from the left with a sleek arrow indicator and
    drops into the OA mixer; the relief chain leaves to the right with an
    arrow indicating exhaust. All nodes between components are shown so their
    names can be inspected.
    """
    oa_y = band_top - OA_H / 2 - 4
    drop_x = oa_cx

    # --- intake: arrow + OA equipment + nodes, left of the drop ---
    # Use the oa_node's label if it has one; otherwise default.
    oa_label = "Outdoor Air"
    if model.oa_node and model.oa_node.type_label:
        oa_label = model.oa_node.type_label

    chain = model.oa_components  # nodes already included from extraction
    ARROW_W = 44  # space reserved for the arrow indicator
    if chain:
        widths = [_oa_item_width(c) for c in chain]
        total = sum(widths) + H_GAP * (len(chain) - 1)
        x_cursor = drop_x - 46 - total
        centers: list[float] = []
        for item_w in widths:
            centers.append(x_cursor + item_w / 2)
            x_cursor += item_w + H_GAP
        # Draw the arrow to the left of the first component
        arrow_cx = centers[0] - widths[0] / 2 - H_GAP - ARROW_W / 2
        svg.oa_arrow(arrow_cx, oa_y, oa_label, direction="right")
        svg.pipe(arrow_cx + ARROW_W / 2, oa_y, centers[0] - widths[0] / 2, oa_y)
        # Inter-component pipes
        for (a, wa), (b, wb) in zip(
            zip(centers, widths), zip(centers[1:], widths[1:])
        ):
            svg.pipe(a + wa / 2, oa_y, b - wb / 2, oa_y)
        last_right = centers[-1] + widths[-1] / 2
        svg.pipe(last_right, oa_y, drop_x, oa_y)
        for comp, cx, item_w in zip(chain, centers, widths):
            if comp.category == "node":
                svg.node(cx, oa_y, comp)
            else:
                svg.box(cx, oa_y, comp, w=item_w, h=48)
        _oa_flow_arrow(svg, (last_right + drop_x) / 2, oa_y, "right")
    else:
        # No OA equipment; just an arrow dropping into the mixer
        arrow_cx = drop_x - 60
        svg.oa_arrow(arrow_cx, oa_y, oa_label, direction="right")
        svg.pipe(arrow_cx + ARROW_W / 2, oa_y, drop_x, oa_y)
        _oa_flow_arrow(svg, (arrow_cx + drop_x) / 2, oa_y, "right")

    # --- drop from the branch down into the OA mixer on the supply row ---
    mixer_top = top_y - COMP_H / 2
    svg.pipe(drop_x, oa_y, drop_x, mixer_top)
    _oa_flow_arrow(svg, drop_x, (oa_y + mixer_top) / 2, "down")

    # --- relief: relief equipment + arrow exhaust indicator, right of the drop ---
    relief_label = "Relief Air"
    if model.relief_node and model.relief_node.type_label:
        relief_label = model.relief_node.type_label

    relief_chain = model.relief_components
    if relief_chain:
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
            if comp.category == "node":
                svg.node(cx, oa_y, comp)
            else:
                svg.box(cx, oa_y, comp, w=item_w, h=48)
        # Arrow at the end indicating exhaust
        last_right = rcenters[-1] + rwidths[-1] / 2
        arrow_cx = last_right + H_GAP + ARROW_W / 2
        svg.pipe(last_right, oa_y, arrow_cx - ARROW_W / 2, oa_y)
        svg.oa_arrow(arrow_cx, oa_y, relief_label, direction="right")
    else:
        # No relief equipment; just an arrow out
        arrow_cx = drop_x + 60
        svg.pipe(drop_x, oa_y, arrow_cx - ARROW_W / 2, oa_y)
        svg.oa_arrow(arrow_cx, oa_y, relief_label, direction="right")


def _render_supply_branched(
    svg: _Svg, model: LoopModel, left_x, right_x, inner_left, inner_right, top_y,
) -> float:
    """Draw a plant supply side as splitter -> stacked branches -> mixer.

    The Supply Inlet and its pump (``supply_pre``) are anchored to the left of
    the loop's top pipe; the Supply Outlet and any ``supply_post`` equipment to
    the right; and the splitter -> parallel branches -> mixer are centered in
    the gap between them. Returns the x center of the supply-outlet chip (used
    to anchor the setpoint-manager link).
    """
    branches = model.supply_branches
    n = len(branches)
    pre, post = model.supply_pre, model.supply_post
    si = _endpoint(model, model.supply_inlet)
    so = _endpoint(model, model.supply_outlet)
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

    # --- left cluster: Supply Inlet + inlet node + pump, on the left ---
    si_x = inner_left + si_w / 2
    pre_positions: list[tuple[CompInfo, float, float]] = []
    left_edge = si_x + si_w / 2
    for comp in pre:
        w = _item_width(comp, CHILD_W)
        cx = left_edge + H_GAP + w / 2
        pre_positions.append((comp, cx, w))
        left_edge = cx + w / 2

    # --- right cluster: outlet pipe/node + Supply Outlet, on the right ---
    so_x = inner_right - so_w / 2
    post_positions: list[tuple[CompInfo, float, float]] = []
    cursor = so_x - so_w / 2
    for comp in reversed(post):
        w = _item_width(comp, CHILD_W)
        cx = cursor - H_GAP - w / 2
        post_positions.append((comp, cx, w))
        cursor = cx - w / 2
    right_cluster_left = cursor

    # --- middle: splitter -> stacked branches -> mixer, centered in the gap ---
    needed = 2 * NODE_D + 2 * BRANCH_CLEAR + chain_w
    mid_start = left_edge + max(0.0, ((right_cluster_left - left_edge) - needed) / 2)
    split_x = mid_start + NODE_D / 2
    branch_left = split_x + NODE_D / 2 + BRANCH_CLEAR
    branch_right = branch_left + chain_w
    mix_x = branch_right + BRANCH_CLEAR + NODE_D / 2

    # Left cluster piping + boxes.
    svg.pipe(left_x + CORNER_R, y, si_x - si_w / 2, y)
    _place_endpoint(svg, si, si_x, y)
    prev_right = si_x + si_w / 2
    for comp, cx, w in pre_positions:
        svg.pipe(prev_right, y, cx - w / 2, y)
        _place_item(svg, comp, cx, y)
        prev_right = cx + w / 2
    svg.pipe(prev_right, y, split_x, y)

    # Stack the parallel branches vertically, centered on the supply pipe.
    total = n * BRANCH_ROW_H
    first_y = y - total / 2 + BRANCH_ROW_H / 2
    for bi, branch in enumerate(branches):
        by = first_y + bi * BRANCH_ROW_H
        svg.pipe(split_x, y, split_x, by)
        svg.pipe(mix_x, by, mix_x, y)
        if branch:
            xs = _layout_centers(branch, branch_left, chain_w)
            svg.pipe(split_x, by, xs[0][1] - xs[0][2] / 2, by)
            for (_ca, ax, wa), (_cb, bx, wb) in zip(xs, xs[1:]):
                svg.pipe(ax + wa / 2, by, bx - wb / 2, by)
            svg.pipe(xs[-1][1] + xs[-1][2] / 2, by, mix_x, by)
            for comp, cx, _w in xs:
                _place_item(svg, comp, cx, by)
        else:
            svg.pipe(split_x, by, mix_x, by)

    svg.node(split_x, y, splitter)
    svg.node(mix_x, y, mixer)

    # Right cluster piping + boxes (post equipment runs left -> right to the outlet).
    prev_right = mix_x
    for comp, cx, w in reversed(post_positions):
        svg.pipe(prev_right, y, cx - w / 2, y)
        _place_item(svg, comp, cx, y)
        prev_right = cx + w / 2
    svg.pipe(prev_right, y, so_x - so_w / 2, y)
    _place_endpoint(svg, so, so_x, y)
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
    di = _endpoint(model, model.demand_inlet)
    do = _endpoint(model, model.demand_outlet)

    # x anchors (right -> left flow), sized to the actual chip labels
    di_w = _chip_w(di.type_label)
    do_w = _chip_w(do.type_label)
    di_x = inner_right - di_w / 2 - 2
    split_x = di_x - di_w / 2 - 26 - NODE_D / 2
    do_x = inner_left + do_w / 2 + 2
    mix_x = do_x + do_w / 2 + 26 + NODE_D / 2

    _place_endpoint(svg, di, di_x, bottom_y)
    _place_endpoint(svg, do, do_x, bottom_y)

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
            xs = _layout_centers(items, branch_left, branch_span)
            # splitter (right) -> rightmost item -> ... -> leftmost item -> mixer (left)
            svg.pipe(split_x, bottom_y, split_x, by)
            svg.pipe(split_x, by, xs[-1][1] + xs[-1][2] / 2, by)
            for (_ca, ax, wa), (_cb, bx, wb) in zip(xs, xs[1:]):
                svg.pipe(bx - wb / 2, by, ax + wa / 2, by)
            svg.pipe(xs[0][1] - xs[0][2] / 2, by, mix_x, by)
            svg.pipe(mix_x, by, mix_x, bottom_y)
            for comp, cx, _w in xs:
                _place_item(svg, comp, cx, by)

    # Draw the splitter/mixer junctions last so the branch piping that meets
    # them does not paint over the node marks.
    svg.node(split_x, bottom_y, splitter)
    svg.node(mix_x, bottom_y, mixer)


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
.osm-loop .band-label {{ fill: #5b6470; font-size: 10px; font-weight: 600;
  letter-spacing: 0.055em; text-transform: uppercase; }}
.osm-loop .sizing-pill {{ fill: #ffffff; stroke: #c2a35a; stroke-width: 1.2;
  stroke-dasharray: 4 3; }}
.osm-loop .sizing-pill-text {{ fill: #9a6a12; font-size: 11px; font-weight: 600; }}
.osm-loop .sizing-hit {{ cursor: pointer; }}
.osm-loop .sizing-hit:hover .sizing-pill {{ stroke: #d97706; stroke-width: 1.8;
  fill: #fffbeb; }}
.osm-loop .sizing-hit.selected .sizing-pill {{ stroke: #d97706; stroke-width: 2.2; }}
.osm-loop .gauge-bg {{ fill: #ffffff; stroke: #cbb27a; stroke-width: 1.3;
  filter: drop-shadow(0 1px 1px rgba(0,0,0,0.12)); }}
.osm-loop .gauge-arc {{ fill: none; stroke-width: 2; stroke-linecap: round; }}
.osm-loop .gauge-needle {{ fill: none; stroke-width: 1.6; stroke-linecap: round; }}
.osm-loop .comp.gauge {{ cursor: pointer; }}
.osm-loop .comp.gauge:hover .gauge-bg {{ stroke: #d97706; stroke-width: 2; }}
.osm-loop .comp.gauge.selected .gauge-bg {{ stroke: #d97706; stroke-width: 2.4; }}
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
.osm-loop .t-node {{ font-size: 9px; fill: #3f4753; font-weight: 500; }}
.osm-loop .t-endpoint {{ font-size: 8.5px; fill: #707a86; font-weight: 700;
  letter-spacing: 0.7px; text-transform: uppercase; }}
.osm-loop .t-oa-label {{ font-size: 9.5px; fill: #0e7490; font-weight: 600; }}
.osm-loop .comp {{ cursor: pointer; }}
.osm-loop .comp .box, .osm-loop .comp .node-hit {{ transition: filter .1s; }}
.osm-loop .comp:hover .box {{ stroke: #2563eb; stroke-width: 1.8; }}
.osm-loop .node-hit {{ fill: transparent; }}
.osm-loop .comp.selected .box {{ stroke: #2563eb; stroke-width: 2.2; }}
.osm-loop .tooltip {{ position: absolute; z-index: 20; pointer-events: none;
  max-width: 340px; background: #1f2933; color: #f3f4f6; border-radius: 6px;
  padding: 8px 11px; font-size: 11px; line-height: 1.4; opacity: 0;
  transition: opacity .08s; box-shadow: 0 4px 14px rgba(0,0,0,0.3); }}
.osm-loop .tooltip.show {{ opacity: 1; }}
.osm-loop .tooltip .tt-type {{ font-weight: 700; }}
.osm-loop .tooltip .tt-name {{ color: #93c5fd; margin-bottom: 4px; }}
.osm-loop .tooltip table {{ border-collapse: collapse; width: 100%; }}
.osm-loop .tooltip td {{ padding: 1px 0; vertical-align: top; }}
.osm-loop .tooltip td.k {{ color: #cbd5e1; padding-right: 14px; white-space: normal; }}
.osm-loop .tooltip td.v {{ color: #f8fafc; text-align: right; white-space: nowrap; }}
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
.osm-loop .panel td.v {{ position: relative; }}
.osm-loop .panel .fed {{ width: 100%; border: 1px solid #d1d5db; border-radius: 3px;
  padding: 2px 6px; font: inherit; font-size: 11.5px; color: #111827;
  background: #fff; box-sizing: border-box; }}
.osm-loop .panel .fed:focus {{ border-color: #2563eb; outline: none;
  box-shadow: 0 0 0 2px rgba(37,99,235,.15); }}
.osm-loop .panel .fed.fed-ok {{ border-color: #16a34a; background: #f0fdf4; }}
.osm-loop .panel .fed.fed-err {{ border-color: #dc2626; background: #fef2f2; }}
.osm-loop .panel .edit-hint {{ font-size: 10px; color: #94a3b8;
  padding: 2px 10px 8px; font-style: italic; }}
.osm-loop .toolbar .unit-sep {{ width: 1px; height: 18px; background: #c2c7cf;
  margin: 0 3px; flex: none; }}
.osm-loop .toolbar .unit-btn.active {{ background: #2563eb; color: #fff;
  border-color: #1d4ed8; }}
.osm-loop .val-unit {{ color: #94a3b8; font-size: 10px; font-weight: 400; }}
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
  var unitMode = 0;       // 0=E+ raw, 1=engineering SI, 2=IP
  var currentPanelInfo = null;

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

  // Unit conversion table: E+ unit -> {{ si: [scale, suffix, decimals], ip: [...] }}
  // Temperature 'C' uses a special scale sentinel 'temp_f' for °F = °C*1.8+32.
  // 'm3/s' has an extra ip_w entry used when the field name suggests water flow.
  var CONV = {{
    'W':        {{ si: [0.001,    'kW',        3], ip: [0.003412,  'MBH',              3] }},
    'm3/s':     {{ si: [1000,     'L/s',       2], ip: [2118.88,   'CFM',              1], ip_w: [15850.3, 'GPM', 1] }},
    'kg/s':     {{ si: [1,        'kg/s',      4], ip: [132.28,    'lb/min',           2] }},
    'C':        {{ si: [1,        '°C',   2], ip: ['temp_f',  '°F',          1] }},
    'deltaC':   {{ si: [1,        'Δ°C', 2], ip: [1.8,   'Δ°F',    1] }},
    'Pa':       {{ si: [0.001,    'kPa',       3], ip: [0.004015,  'in.H₂O',      4] }},
    'm/s':      {{ si: [1,        'm/s',       3], ip: [196.85,    'fpm',              1] }},
    'm':        {{ si: [1,        'm',         3], ip: [3.2808,    'ft',               3] }},
    'm2':       {{ si: [1,        'm²',   3], ip: [10.764,    'ft²',         2] }},
    'm3':       {{ si: [1,        'm³',   3], ip: [35.315,    'ft³',         2] }},
    'W/(m2.K)': {{ si: [1,        'W/(m²·K)', 3], ip: [0.1761, 'BTU/(h·ft²·°F)', 4] }},
    'W/K':      {{ si: [1,        'W/K',       3], ip: [0.5275,    'BTU/(h·°F)', 3] }},
    'W/m2':     {{ si: [1,        'W/m²', 3], ip: [0.3170,   'BTU/(h·ft²)', 4] }},
    'J/kg':     {{ si: [0.001,    'kJ/kg',     2], ip: [0.000430,  'BTU/lb',           4] }},
    'kg/m3':    {{ si: [1,        'kg/m³',3], ip: [0.06243,   'lb/ft³',      4] }},
    '1/m':      {{ si: [1,        '1/m',       3], ip: [0.3048,    '1/ft',             3] }}
  }};

  function _convEntry(unit, fname, mode) {{
    var c = CONV[unit];
    if (!c) return null;
    var entry = (mode === 1) ? c.si : c.ip;
    // m3/s is air (CFM) or water (GPM). Air fields always name "air" (e.g.
    // "Design Maximum Air Flow Rate"), so route to GPM only for a water-named
    // field or a generic pump/plant "flow rate" that isn't air.
    if (mode === 2 && unit === 'm3/s' && c.ip_w
        && !/air/i.test(fname) && /water|flow.*rate/i.test(fname))
      entry = c.ip_w;
    return entry || null;
  }}

  function convertFwd(rawVal, unit, fname, mode) {{
    if (mode === 0 || !unit) return rawVal;
    var s = String(rawVal).trim();
    var lo = s.toLowerCase();
    if (!s || lo === 'autosize' || lo === 'autocalculate') return s;
    var num = parseFloat(s);
    if (isNaN(num)) return s;
    var e = _convEntry(unit, fname, mode);
    if (!e) return s;
    var val = (e[0] === 'temp_f') ? num * 1.8 + 32 : num * e[0];
    return val.toFixed(e[2]);
  }}

  function convertBack(dispVal, unit, fname, mode) {{
    if (mode === 0 || !unit) return dispVal;
    var s = String(dispVal).trim();
    var lo = s.toLowerCase();
    if (!s || lo === 'autosize' || lo === 'autocalculate') return s;
    var num = parseFloat(s);   // strips any unit suffix automatically
    if (isNaN(num)) return s;
    var e = _convEntry(unit, fname, mode);
    if (!e) return s;
    var val = (e[0] === 'temp_f') ? (num - 32) / 1.8 : num / e[0];
    return String(val);
  }}

  // Returns the unit label for the current mode — placed in the field name column.
  function activeUnitLabel(unit, fname, mode) {{
    if (!unit) return '';
    if (mode === 0) return unit;
    var e = _convEntry(unit, fname, mode);
    return e ? e[1] : unit;
  }}

  function fieldsTable(fields, fieldIds, fieldUnits, limit, editable) {{
    if (!fields.length) return '';
    var rows = fields;
    var ids = fieldIds || [];
    var units = fieldUnits || [];
    var more = 0;
    if (limit && fields.length > limit) {{ rows = fields.slice(0, limit); more = fields.length - limit; }}
    var html = '<table>';
    rows.forEach(function(f, i) {{
      var fid = ids[i];
      var unit = units[i] || '';
      var ulabel = activeUnitLabel(unit, f[0], unitMode);
      var keyHtml = esc(f[0])
        + (ulabel ? ' <span class="val-unit">[' + esc(ulabel) + ']</span>' : '');
      var val = convertFwd(f[1], unit, f[0], unitMode);
      var valCell = (editable && fid)
        ? '<input class="fed" data-fid="' + esc(fid) + '" data-unit="' + esc(unit)
            + '" data-fname="' + esc(f[0]) + '" value="' + esc(val)
            + '" title="Press Enter or Tab to apply">'
        : esc(val);
      html += '<tr><td class="k">' + keyHtml + '</td><td class="v">' + valCell + '</td></tr>';
    }});
    html += '</table>';
    if (more) html += '<div class="more">+' + more + ' more field' + (more>1?'s':'') + ' — click to view</div>';
    return html;
  }}
  function esc(s) {{ var d = document.createElement('div'); d.textContent = s; return d.innerHTML; }}

  function pyStr(s) {{
    return s.replace(/\\/g, '\\\\').replace(/"/g, '\\"').replace(/\n/g, '\\n');
  }}
  // Deliver a JSON payload to the kernel. Primary path: the hidden ipywidgets
  // "osm-edit-bridge" Text input — set its value and dispatch 'input' so
  // ipywidgets syncs it to the kernel (works in VS Code, Lab, Notebook).
  // Fallback: the classic Jupyter kernel.execute API.
  function sendToKernel(payload) {{
    var input = document.querySelector('.osm-edit-bridge input');
    if (input) {{
      var setter = Object.getOwnPropertyDescriptor(
        window.HTMLInputElement.prototype, 'value').set;
      setter.call(input, JSON.stringify(payload));
      input.dispatchEvent(new Event('input', {{ bubbles: true }}));
      input.dispatchEvent(new Event('change', {{ bubbles: true }}));
      return true;
    }}
    try {{
      if (window.Jupyter && Jupyter.notebook && Jupyter.notebook.kernel) {{
        var code = (payload.selected !== undefined)
          ? '_osmosis_apply_edit_broadcast("' + payload.fid + '", "'
              + pyStr(payload.value) + '", "'
              + pyStr(JSON.stringify(payload.selected)) + '")'
          : '_osmosis_apply_edit("' + payload.fid + '", "'
              + pyStr(payload.value) + '")';
        Jupyter.notebook.kernel.execute(code, null, {{silent: true}});
        return true;
      }}
    }} catch(e) {{}}
    return false;
  }}
  function applyEdit(fid, value, inp) {{
    // Inside a gallery, broadcast the edit to every other selected diagram of
    // the same component type + field; standalone, apply to this field only.
    var gallery = root.closest ? root.closest('.osm-gallery') : null;
    var payload = {{ fid: fid, value: value,
      nonce: Date.now() + '-' + Math.random() }};
    var broadcast = 0;
    if (gallery) {{
      var ids = [];
      gallery.querySelectorAll('.osm-gal-item.selected').forEach(function(it) {{
        var did = it.getAttribute('data-diagram-id');
        if (did) ids.push(did);
      }});
      payload.selected = ids;
      broadcast = ids.length;
    }}
    var sent = sendToKernel(payload);
    if (inp) {{
      inp.classList.toggle('fed-ok', sent);
      inp.classList.toggle('fed-err', !sent);
      if (sent && broadcast > 1) {{
        inp.setAttribute('title', 'Applied to ' + broadcast + ' selected diagrams');
      }}
      setTimeout(function() {{ inp.classList.remove('fed-ok', 'fed-err'); }}, 1600);
    }}
  }}

  function _bindPanelInputs() {{
    panel.querySelectorAll('.fed').forEach(function(inp) {{
      inp.addEventListener('keydown', function(e) {{
        if (e.key === 'Enter') {{ e.preventDefault(); inp.blur(); }}
      }});
      inp.addEventListener('change', function() {{
        var unit = inp.getAttribute('data-unit') || '';
        var fname = inp.getAttribute('data-fname') || '';
        var eVal = convertBack(inp.value, unit, fname, unitMode);
        applyEdit(inp.getAttribute('data-fid'), eVal, inp);
      }});
    }});
  }}

  function showTooltip(info, evt) {{
    var html = '<div class="tt-type">' + esc(info.type) + '</div>';
    if (info.name) html += '<div class="tt-name">' + esc(info.name) + '</div>';
    html += fieldsTable(info.fields, [], info.field_units || [], 6, false);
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
    currentPanelInfo = info;
    var html = '<div class="ph"><span class="dot" style="background:' + info.accent + '"></span>';
    html += '<span class="pt">' + esc(info.type) + '</span>';
    if (info.name) html += '<span class="pn">' + esc(info.name) + '</span>';
    html += '<button class="px" title="Close">×</button></div>';
    var fids = info.field_ids || [];
    var hasEditable = fids.some(function(id) {{ return !!id; }});
    if (info.fields.length) {{
      html += fieldsTable(info.fields, fids, info.field_units || [], 0, true);
      if (hasEditable) html += '<div class="edit-hint">Press Enter or Tab after editing a value to write it to the model.</div>';
    }} else {{
      html += '<div class="empty">No editable fields for this object.</div>';
    }}
    panel.innerHTML = html;
    panel.classList.add('show');
    panel.querySelector('.px').onclick = function() {{ closePanel(); }};
    _bindPanelInputs();
  }}
  function closePanel() {{
    currentPanelInfo = null;
    panel.classList.remove('show');
    var sel = root.querySelector('.comp.selected');
    if (sel) sel.classList.remove('selected');
  }}

  // Unit toggle: E+ / SI / IP
  root.querySelectorAll('.unit-btn').forEach(function(btn) {{
    btn.addEventListener('click', function() {{
      var act = btn.getAttribute('data-act');
      unitMode = (act === 'unit-si') ? 1 : (act === 'unit-ip') ? 2 : 0;
      root.querySelectorAll('.unit-btn').forEach(function(b) {{
        b.classList.toggle('active', b === btn);
      }});
      if (currentPanelInfo) {{ showPanel(currentPanelInfo); }}
    }});
  }});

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

    def __init__(
        self,
        model: LoopModel,
        width: int | str = "100%",
        diagram_id: str | None = None,
    ):
        self.model = model
        self.width = width
        self.diagram_id = diagram_id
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
        did_attr = f' data-diagram-id="{_esc(self.diagram_id)}"' if self.diagram_id else ""
        return f"""
<div id="{wid}" class="osm-loop" style="max-width:{_esc(width_css)};"{did_attr}>
  <style>{css}</style>
  <div class="toolbar">
    <span class="title">{_esc(self.model.title)}</span>
    <span class="spacer"></span>
    <button data-act="out" title="Zoom out">−</button>
    <button data-act="reset" title="Actual size">100%</button>
    <button data-act="in" title="Zoom in">+</button>
    <button data-act="fit" title="Fit width">Fit</button>
    <span class="unit-sep"></span>
    <button data-act="unit-ep" class="unit-btn active" title="OpenStudio/EnergyPlus native units">E+</button>
    <button data-act="unit-si" class="unit-btn" title="Engineering SI  (kW · L/s · °C)">SI</button>
    <button data-act="unit-ip" class="unit-btn" title="Imperial  (MBH · CFM · °F)">IP</button>
  </div>
  <div class="viewport"><div class="canvas">{self._svg}</div></div>
  <div class="tooltip"></div>
  <div class="panel"></div>
  <script class="osm-data" type="application/json">{payload}</script>
  <script>{js}</script>
</div>
"""


def render_air_loop(
    raw, *, minimize_demand: bool = False, width="100%", diagram_id: str | None = None,
) -> LoopDiagram:
    with _diagram_context(diagram_id):
        model = extract_air_loop(raw, minimize_demand=minimize_demand)
    return LoopDiagram(model, width=width, diagram_id=diagram_id)


def render_plant_loop(raw, *, width="100%", diagram_id: str | None = None) -> LoopDiagram:
    with _diagram_context(diagram_id):
        model = extract_plant_loop(raw)
    return LoopDiagram(model, width=width, diagram_id=diagram_id)


def render_doas(raw, *, width="100%", diagram_id: str | None = None) -> LoopDiagram:
    with _diagram_context(diagram_id):
        model = extract_doas(raw)
    return LoopDiagram(model, width=width, diagram_id=diagram_id)
