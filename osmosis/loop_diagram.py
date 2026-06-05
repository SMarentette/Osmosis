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
    if _is_oa_system(raw):
        return "oa"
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
    has_oa: bool = False
    managers: list[CompInfo] = field(default_factory=list)
    supply_inlet: str = "Supply Inlet"
    supply_outlet: str = "Supply Outlet"
    demand_label: str = "Demand"


def _supply_items(raw, *, include_oa: bool) -> tuple[list[CompInfo], list[CompInfo], bool]:
    """Return (supply_items, oa_components, has_oa) for an air loop."""
    supply: list[CompInfo] = []
    oa_components: list[CompInfo] = []
    has_oa = False

    for comp in raw.supplyComponents():
        if _is_mixer_splitter(comp):
            continue
        if _is_oa_system(comp):
            has_oa = True
            if include_oa:
                oa_raw = _cast(comp, "AirLoopHVACOutdoorAirSystem")
                try:
                    for oc in oa_raw.oaComponents():
                        # Skip nodes and the mixer itself; the mixer is drawn
                        # once, on the supply chain (the OA branch drops into it).
                        if _is_node(oc) or _is_oa_system(oc):
                            continue
                        oa_components.append(CompInfo.from_raw(oc))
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

    return supply, oa_components, has_oa


def extract_air_loop(raw, *, minimize_demand: bool = False) -> LoopModel:
    supply, oa_components, has_oa = _supply_items(raw, include_oa=True)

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
        has_oa=has_oa,
        managers=managers,
        demand_label="Thermal Zones",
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


def extract_plant_loop(raw) -> LoopModel:
    def _chain(components) -> list[CompInfo]:
        items: list[CompInfo] = []
        for comp in components:
            if _is_mixer_splitter(comp):
                continue
            items.append(CompInfo.from_raw(comp))
        return items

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

    return LoopModel(
        title=raw.nameString().strip() or "Plant Loop",
        supply=_chain(raw.supplyComponents()),
        demand_branches=[_chain(raw.demandComponents())],
        managers=managers,
        demand_label="Demand Side",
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
COMP_W = 116
COMP_H = 66
NODE_D = 30
H_GAP = 26
BAND = 118        # thickness of supply/demand bands of the racetrack
SIDE = 96         # thickness of the left/right bands
OA_H = 96         # height of the outdoor-air branch above the supply band
PAD = 18          # outer padding around the whole figure


def _esc(text: str) -> str:
    return html.escape(text, quote=True)


def _wrap_label(text: str, width: int = 16, max_lines: int = 3) -> list[str]:
    words = text.split()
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
    if len(lines) > max_lines:
        lines = lines[: max_lines]
        lines[-1] = lines[-1][: width - 1].rstrip() + "…"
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

    def boundary_chip(self, cx: float, cy: float, comp: CompInfo, *, h=40) -> None:
        """A small rounded pill with a node dot and centered label."""
        self._register(comp)
        label = comp.type_label
        w = max(96, 13 + len(label) * 6.4 + 14)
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

    def box(self, cx: float, cy: float, comp: CompInfo, *, w=COMP_W, h=COMP_H) -> None:
        if comp.category == "boundary":
            self.boundary_chip(cx, cy, comp, h=min(h, 44))
            return
        self._register(comp)
        accent = _ACCENT.get(comp.category, "#475569")
        x = cx - w / 2
        y = cy - h / 2
        fill = "#ffffff"
        self.add(f'<g class="comp" data-cid="{comp.cid}">')
        self.add(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{w}" height="{h}" rx="7" '
            f'class="box" fill="{fill}"/>'
        )
        self.add(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{w}" height="6" rx="3" '
            f'fill="{accent}" class="stripe"/>'
        )
        # icon badge
        bx = x + 19
        by = y + 26
        self.add(
            f'<circle cx="{bx:.1f}" cy="{by:.1f}" r="13" fill="{accent}"/>'
            f'<g transform="translate({bx:.1f},{by:.1f}) scale(0.82)">'
            f"{_icon(comp.category)}</g>"
        )
        # text
        tx = x + 38
        type_lines = _wrap_label(comp.type_label, width=13, max_lines=2)
        ty = y + 22
        self.add(
            f'<text x="{tx:.1f}" y="{ty:.1f}" class="t-type">'
            + "".join(
                f'<tspan x="{tx:.1f}" dy="{0 if i == 0 else 11}">{_esc(line)}</tspan>'
                for i, line in enumerate(type_lines)
            )
            + "</text>"
        )
        if comp.name and comp.name != comp.type_label:
            name_lines = _wrap_label(comp.name, width=16, max_lines=1)
            ny = y + h - 12
            self.add(
                f'<text x="{x + 11:.1f}" y="{ny:.1f}" class="t-name">'
                f"{_esc(name_lines[0])}</text>"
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
        self.add(f'<g class="comp group" data-cid="{comp.cid}">')
        self.add(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{total_w:.1f}" height="{total_h}" '
            f'rx="9" class="group-box"/>'
        )
        self.add(
            f'<text x="{x + 11:.1f}" y="{y + 16:.1f}" class="group-title">'
            f"{_esc(comp.type_label)}"
            + (f" — {_esc(comp.name)}" if comp.name else "")
            + "</text>"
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
    if comp.children:
        n = len(comp.children)
        return n * child_w + (n - 1) * 14 + 28
    return COMP_W


def _render_loop_svg(model: LoopModel) -> tuple[str, dict, int, int]:
    svg = _Svg()
    child_w = 92

    # Build the ordered supply row (with inlet/outlet boundary chips).
    si = CompInfo.boundary(model.supply_inlet)
    so = CompInfo.boundary(model.supply_outlet)
    supply_row = [si] + model.supply + [so]

    # Compute supply widths and total inner width.
    widths = [_item_width(c, child_w) for c in supply_row]
    supply_span = sum(widths) + H_GAP * (len(widths) - 1)

    # Demand layout: splitter + stacked branches + mixer (drawn right->left).
    n_branches = len(model.demand_branches)
    branch_lengths = [len(b) for b in model.demand_branches] or [0]
    max_branch_len = max(branch_lengths) if branch_lengths else 0
    demand_inner = (
        NODE_D  # mixer
        + H_GAP
        + max_branch_len * (COMP_W + H_GAP)
        + NODE_D  # splitter
        + H_GAP
    )

    inner_w = max(supply_span, demand_inner, 360)

    oa_block = OA_H + 20 if model.has_oa else 0
    mgr_block = 78 if model.managers else 0

    # Vertical bands.
    top_y = PAD + oa_block + BAND / 2          # supply pipe center
    branch_area_h = max(1, n_branches) * (COMP_H + 22)
    demand_band_h = max(BAND, branch_area_h + 40)
    # demand pipe center (splitter/mixer line) sits in the middle of band
    total_w = PAD * 2 + SIDE * 2 + inner_w
    bottom_y = PAD + oa_block + BAND + (inner_w and 0) + 140  # placeholder, set below

    # Lay out vertically: supply band, hollow middle, demand band.
    middle_h = 70 + mgr_block
    band_top = PAD + oa_block
    demand_band_top = band_top + BAND + middle_h
    bottom_y = demand_band_top + demand_band_h / 2
    total_h = demand_band_top + demand_band_h + PAD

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
    hole_y = band_top + BAND
    hole_w = inner_right - inner_left
    hole_h = demand_band_top - (band_top + BAND)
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
    span_start = inner_left + (inner_w - supply_span) / 2
    svg.pipe(left_x, top_y, span_start, top_y)
    x_cursor = span_start
    centers: list[float] = []
    for w in widths:
        centers.append(x_cursor + w / 2)
        x_cursor += w + H_GAP
    # connect along the row
    svg.pipe(span_start, top_y, span_start + supply_span, top_y)
    svg.pipe(span_start + supply_span, top_y, right_x, top_y)

    oa_cx = None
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

    # --- outdoor air branch (rises above the OA mixer, feeds into it) ---
    if model.has_oa and oa_cx is not None:
        _render_oa(svg, model, oa_cx, band_top, top_y)

    # --- managers (float in hollow middle, dashed link to supply outlet) ---
    if model.managers:
        my = band_top + BAND + 6 + COMP_H / 2
        mgr_w = 176
        mx = inner_right - mgr_w / 2 - 8
        gap = 10
        for i, mgr in enumerate(model.managers):
            cxx = mx - i * (mgr_w + gap)
            svg.box(cxx, my, mgr, w=mgr_w, h=COMP_H)
        so_cx = centers[-1]
        svg.add(
            f'<line x1="{so_cx:.1f}" y1="{top_y + COMP_H / 2:.1f}" '
            f'x2="{mx:.1f}" y2="{my - COMP_H / 2:.1f}" class="ctrl-link"/>'
        )

    # --- demand: splitter / branches / mixer (right -> left) ---
    if model.demand_branches and any(model.demand_branches):
        _render_demand(svg, model, inner_left, inner_right, bottom_y, demand_band_h)

    # --- closing verticals ---
    svg.pipe(right_x, top_y, right_x, bottom_y)
    svg.pipe(left_x, top_y, left_x, bottom_y)

    body = "\n".join(svg.parts)
    svg_str = (
        f'<svg viewBox="0 0 {total_w:.0f} {total_h:.0f}" '
        f'class="loop-svg" preserveAspectRatio="xMidYMid meet" '
        f'xmlns="http://www.w3.org/2000/svg">\n{body}\n</svg>'
    )
    return svg_str, svg.info, int(total_w), int(total_h)


def _render_oa(svg: _Svg, model: LoopModel, oa_cx, band_top, top_y):
    """Draw the OA branch above the supply band, dropping into the OA mixer.

    Layout (left to right): Outdoor Air source -> OA equipment -> | drop into
    the mixer | -> Relief Air.
    """
    items = model.oa_components
    oa_y = band_top - OA_H / 2 - 4
    drop_x = oa_cx
    src = CompInfo.boundary("Outdoor Air")
    relief = CompInfo.boundary("Relief Air")

    # Equipment chain sits to the left of the drop point.
    cw = 100
    chain = [src] + items
    n = len(chain)
    total = n * cw + (n - 1) * H_GAP
    right_edge = drop_x - 46
    centers = [right_edge - total + cw / 2 + i * (cw + H_GAP) for i in range(n)]
    for a, b in zip(centers, centers[1:]):
        svg.pipe(a + cw / 2, oa_y, b - cw / 2, oa_y)
    svg.pipe(centers[-1] + cw / 2, oa_y, drop_x, oa_y)
    for comp, cx in zip(chain, centers):
        svg.box(cx, oa_y, comp, w=cw, h=48)

    # Drop from the branch down into the OA mixer box on the supply row.
    svg.pipe(drop_x, oa_y, drop_x, top_y - COMP_H / 2)

    # Relief air branches off to the right of the drop point.
    relief_x = drop_x + 66
    svg.pipe(drop_x, oa_y, relief_x - cw / 2, oa_y)
    svg.box(relief_x, oa_y, relief, w=cw, h=48)


def _render_demand(svg: _Svg, model: LoopModel, inner_left, inner_right, bottom_y, band_h):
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
    di = CompInfo.boundary("Demand Inlet")
    do = CompInfo.boundary("Demand Outlet")

    # x anchors (right -> left flow)
    di_x = inner_right - 46
    split_x = di_x - 70
    mix_x = inner_left + 116
    do_x = inner_left + 46

    svg.box(di_x, bottom_y, di, w=88, h=46)
    svg.node(split_x, bottom_y, splitter)
    svg.node(mix_x, bottom_y, mixer)
    svg.box(do_x, bottom_y, do, w=88, h=46)

    svg.pipe(di_x - 44, bottom_y, split_x + NODE_D / 2, bottom_y)
    svg.pipe(mix_x - NODE_D / 2, bottom_y, do_x + 44, bottom_y)
    svg.pipe(inner_right, bottom_y, di_x + 44, bottom_y)
    svg.pipe(do_x - 44, bottom_y, inner_left, bottom_y)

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
