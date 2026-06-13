"""Interactive, OpenStudio-style SVG diagram for a single ThermalZone.

Where :mod:`osmosis.loop_diagram` draws air/plant loops as a "racetrack", this
module draws a *zone-centric* picture: the zone sits at the bottom and every
piece of equipment that conditions it is stacked above, each rendered as a card
listing all of its components (fans, coils, heat exchangers, terminals).

Layout, top to bottom:

* **Controls** — the thermostat heating/cooling setpoint schedules (always
  shown; an unset one is flagged in red) plus the humidistat humidify /
  dehumidify schedules when a ``ZoneControlHumidistat`` is present.
* **Connections** — the loops feeding the equipment: a plant-loop pill for each
  water coil (dashed down to that coil), an air-loop pill for each air terminal
  (dashed down to it), and an Outdoor Air / Exhaust pair for any equipment that
  draws its own outdoor air (a "Zone Loop").
* **Equipment** — one card per zone-HVAC component and air terminal.
* **Thermal Zone** — the zone itself; every equipment card pipes down into it.

The renderer reuses the shared primitives (``_Svg``, ``CompInfo``, icons, the
accent palette, and the interactive CSS/JS shell) from
:mod:`osmosis.loop_diagram`, so hovering a component shows a tooltip and
clicking it pins a panel of its IDD fields, exactly like the loop diagrams.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field

from .mermaid import _idd_type, _optional_get
from .registry import _concrete
from .loop_diagram import (
    _ACCENT,
    _CSS,
    _JS,
    COMP_H,
    COMP_W,
    CHILD_W,
    PAD,
    CompInfo,
    _Svg,
    _category,
    _chip_w,
    _component_fields,
    _component_fields_editable,
    _diagram_context,
    _ellipsize,
    _esc,
    _oa_flow_arrow,
)

# A missing/unset schedule is drawn in alarm red so an empty heating or cooling
# setpoint is impossible to miss. Register the accent once on import.
_ACCENT.setdefault("missing", "#dc2626")

# Accent color for the equipment-card container and the zone box.
_CARD_FILL = "#f8fafc"
_CARD_STROKE = "#94a3b8"


def _cid(prefix: str) -> str:
    return prefix + uuid.uuid4().hex[:10]


def _resolve(result):
    """Unwrap an SDK accessor result.

    Some accessors (``coolingCoil``, ``supplyAirFan``, …) return an HVAC
    component directly; others return a ``boost::optional``. Handle both,
    returning ``None`` for an empty optional.
    """
    if result is None:
        return None
    if callable(getattr(result, "is_initialized", None)):
        try:
            return result.get() if result.is_initialized() else None
        except (AttributeError, Exception):
            return None
    return result


# --------------------------------------------------------------------------- #
# Model extraction
# --------------------------------------------------------------------------- #

# Sub-component accessors probed on each zone-HVAC component, in display order.
# Each returns an HVACComponent (or boost::optional of one); types that lack a
# given accessor are simply skipped. Duplicates (e.g. supplyAirFan vs fan
# resolving to the same object) are removed by handle.
_PART_ACCESSORS = (
    "supplyAirFan",
    "supplyFan",
    "fan",
    "heatExchanger",
    "coolingCoil",
    "heatingCoil",
    "supplementalHeatingCoil",
    "reheatCoil",
    "exhaustAirFan",
)

# Schedule kind -> icon category (drives color + glyph of a control chip).
_SCHED_CATEGORY = {
    "heat": "coil_heating",
    "cool": "coil_cooling",
    "humid": "erv",
}


@dataclass
class SchedInfo:
    comp: CompInfo
    missing: bool


@dataclass
class PartLink:
    """A loop/OA connection drawn above an equipment card.

    ``child_index`` is the card child the connector points at, or ``None`` to
    point at the whole card (used for OA/exhaust and terminals).
    """

    label: str
    category: str            # coil_heating / coil_cooling / airloop / oa
    dashed: bool
    child_index: int | None = None
    fields: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class EquipCard:
    comp: CompInfo                       # the card itself (children populated)
    links: list[PartLink] = field(default_factory=list)
    own_oa: bool = False
    is_terminal: bool = False


@dataclass
class ZoneModel:
    title: str
    zone: CompInfo
    spaces: int
    schedules: list[SchedInfo]
    cards: list[EquipCard]


def _part_plant_loop(raw):
    """Return the concrete plant loop a coil sits on, or None."""
    getter = getattr(raw, "plantLoop", None)
    if getter is None:
        return None
    try:
        opt = getter()
        loop = opt.get() if opt.is_initialized() else None
    except (AttributeError, Exception):
        return None
    return _concrete(loop)[0] if loop is not None else None


def _temperature_field(loop, accessor: str, label: str):
    """A ``(label, "<value> °C")`` field for a scalar loop temperature."""
    getter = getattr(loop, accessor, None)
    if getter is None:
        return None
    try:
        value = getter()
    except (AttributeError, Exception):
        return None
    if value is None:
        return None
    return (label, f"{value:g} °C")


def _plant_loop_fields(loop) -> list[tuple[str, str]]:
    """Operating temperature limits plus the loop's Sizing:Plant parameters."""
    fields: list[tuple[str, str]] = []
    for accessor, label in (
        ("maximumLoopTemperature", "Maximum Loop Temperature"),
        ("minimumLoopTemperature", "Minimum Loop Temperature"),
    ):
        item = _temperature_field(loop, accessor, label)
        if item is not None:
            fields.append(item)
    sizing = getattr(loop, "sizingPlant", None)
    if sizing is not None:
        try:
            fields += [(f"Sizing: {k}", v) for k, v in _component_fields(sizing())]
        except (AttributeError, Exception):
            pass
    return fields


def _equipment_parts(raw):
    """Ordered, de-duplicated child HVAC components of a zone-HVAC object.

    Each part is downcast to its concrete type so callers can probe type
    specific accessors (e.g. a water coil's ``plantLoop()``).
    """
    parts = []
    seen: set[str] = set()
    for accessor in _PART_ACCESSORS:
        getter = getattr(raw, accessor, None)
        if getter is None:
            continue
        try:
            result = getter()
        except (AttributeError, Exception):
            continue
        part = _resolve(result)
        if part is None:
            continue
        try:
            handle = str(part.handle())
        except (AttributeError, Exception):
            handle = None
        if handle is not None:
            if handle in seen:
                continue
            seen.add(handle)
        parts.append(_concrete(part)[0])
    return parts


def _introduces_outdoor_air(raw) -> bool:
    """True when this zone-HVAC component actually draws its own outdoor air.

    An energy recovery ventilator always does. Other OA-capable equipment
    (PTAC/PTHP/fan coil/WSHP/unit ventilator) only does when an outdoor-air
    mixer is actually attached — the bare accessor exists on the type but
    returns an empty name by default (e.g. a recirculating-only fan coil).
    """
    idd = _idd_type(raw)
    if idd.endswith("EnergyRecoveryVentilator"):
        return True
    getter = getattr(raw, "outdoorAirMixerName", None)
    if getter is None:
        return False
    try:
        return bool(str(getter()).strip())
    except (AttributeError, Exception):
        return False


def _is_air_terminal(raw) -> bool:
    return "AirTerminal" in _idd_type(raw)


def _terminal_air_loop(raw):
    """Return the concrete air loop a terminal sits on, or None."""
    getter = getattr(raw, "airLoopHVAC", None)
    if getter is None:
        return None
    try:
        loop = _optional_get(getter())
    except (AttributeError, Exception):
        return None
    return _concrete(loop)[0] if loop is not None else None


def _build_card(raw) -> EquipCard:
    # equipment() yields base ModelObjects; downcast so the part accessors and
    # the outdoor-air check resolve against the concrete type.
    raw = _concrete(raw)[0]
    card = CompInfo.from_raw(raw)
    parts = _equipment_parts(raw)
    card.children = [CompInfo.from_raw(p) for p in parts]
    is_terminal = _is_air_terminal(raw)
    own_oa = _introduces_outdoor_air(raw)
    links: list[PartLink] = []

    # A water coil hung on a plant loop gets a dashed pill to that loop; the
    # pill carries the loop's temperatures and Sizing:Plant parameters.
    for index, part in enumerate(parts):
        loop = _part_plant_loop(part)
        if loop is None:
            continue
        category = _category(part)
        link_cat = "coil_cooling" if category == "coil_cooling" else "coil_heating"
        links.append(PartLink(
            loop.nameString().strip() or "Plant Loop",
            link_cat, dashed=True, child_index=index,
            fields=_plant_loop_fields(loop),
        ))

    if is_terminal:
        air_loop = _terminal_air_loop(raw)
        air_fields = _component_fields(air_loop) if air_loop is not None else []
        air_name = (
            air_loop.nameString().strip() if air_loop is not None else ""
        ) or "Air Loop"
        links.append(PartLink(
            air_name, "airloop", dashed=True, child_index=None, fields=air_fields,
        ))

    if own_oa:
        links.append(PartLink("Outdoor Air", "oa", dashed=False, child_index=None))
        links.append(PartLink("Exhaust Air", "oa", dashed=False, child_index=None))

    return EquipCard(comp=card, links=links, own_oa=own_oa, is_terminal=is_terminal)


def _schedule_info(label: str, sched_raw, kind: str) -> SchedInfo:
    if sched_raw is None:
        comp = CompInfo(
            cid=_cid("sc"),
            name="Not set",
            type_label=label,
            idd="",
            category="missing",
            fields=[],
        )
        return SchedInfo(comp, missing=True)
    comp = CompInfo(
        cid=_cid("sc"),
        name=sched_raw.nameString().strip(),
        type_label=label,
        idd=_idd_type(sched_raw),
        category=_SCHED_CATEGORY.get(kind, "manager"),
        fields=(_sf := _component_fields_editable(sched_raw))[0],
        field_ids=_sf[1],
        field_units=_sf[2],
    )
    return SchedInfo(comp, missing=False)


def extract_thermal_zone(raw) -> ZoneModel:
    name = raw.nameString().strip() or "Thermal Zone"

    try:
        spaces = len(list(raw.spaces()))
    except (AttributeError, Exception):
        spaces = 0

    # Thermostat heating/cooling setpoint schedules (always shown).
    tstat = _optional_get(raw.thermostatSetpointDualSetpoint())
    htg = clg = None
    if tstat is not None:
        htg = _optional_get(tstat.heatingSetpointTemperatureSchedule())
        clg = _optional_get(tstat.coolingSetpointTemperatureSchedule())
    schedules = [
        _schedule_info("Heating Setpoint", htg, "heat"),
        _schedule_info("Cooling Setpoint", clg, "cool"),
    ]

    # Humidistat humidify/dehumidify schedules (only when a humidistat exists).
    hstat = _optional_get(raw.zoneControlHumidistat())
    if hstat is not None:
        hum = _optional_get(hstat.humidifyingRelativeHumiditySetpointSchedule())
        dehum = _optional_get(hstat.dehumidifyingRelativeHumiditySetpointSchedule())
        schedules.append(_schedule_info("Humidification", hum, "humid"))
        schedules.append(_schedule_info("Dehumidification", dehum, "humid"))

    cards = [_build_card(eq) for eq in raw.equipment()]

    # Clicking the zone surfaces its own fields followed by its Sizing:Zone
    # (ZoneSizing) parameters.
    zone_fields, zone_field_ids, zone_field_units = _component_fields_editable(raw)
    sizing_getter = getattr(raw, "sizingZone", None)
    if sizing_getter is not None:
        try:
            sz_fields, sz_ids, sz_units = _component_fields_editable(sizing_getter())
            zone_fields += [(f"Sizing: {k}", v) for k, v in sz_fields]
            zone_field_ids += sz_ids
            zone_field_units += sz_units
        except (AttributeError, Exception):
            pass

    zone_comp = CompInfo(
        cid=_cid("zn"),
        name=name,
        type_label="Thermal Zone",
        idd=_idd_type(raw),
        category="zone",
        fields=zone_fields,
        field_ids=zone_field_ids,
        field_units=zone_field_units,
    )

    return ZoneModel(
        title=name,
        zone=zone_comp,
        spaces=spaces,
        schedules=schedules,
        cards=cards,
    )


# --------------------------------------------------------------------------- #
# Layout + SVG generation
# --------------------------------------------------------------------------- #

CHIP_H = 58          # height of a control (schedule) chip
CHIP_GAP = 16
PILL_H = 46          # height of a connection (loop / OA) pill
EQUIP_GAP = 40       # horizontal gap between equipment cards
CARD_TITLE_H = 26    # title band height inside an equipment card
ZONE_H = 84
SECTION_GAP = 30
CONN_DROP = 46       # vertical room for connectors above the equipment cards
SERVE_DROP = 44      # vertical room for serve pipes below the cards


def _chip_width(label: str) -> float:
    return max(168.0, _chip_w(label) + 24)


def _pill_width(label: str) -> float:
    return max(128.0, _chip_w(label))


def _card_width(card: EquipCard) -> float:
    n = len(card.comp.children)
    if n == 0:
        return COMP_W + 28
    return n * CHILD_W + (n - 1) * 14 + 28


def _card_height(card: EquipCard) -> float:
    if card.comp.children:
        return CARD_TITLE_H + COMP_H + 14
    return COMP_H + 8


def _render_card(svg: _Svg, card: EquipCard, cx: float, top_y: float) -> list[float]:
    """Draw an equipment card; return the x-center of each child component."""
    comp = card.comp
    width = _card_width(card)
    height = _card_height(card)
    left = cx - width / 2

    title = comp.type_label + (f" — {comp.name}" if comp.name else "")
    if card.own_oa:
        title = "⟳ Zone Loop · " + title
    title = _ellipsize(title, max(8, int((width - 22) / 6.0)))

    if not comp.children:
        # Childless equipment (baseboard, unit heater, ideal loads): the card is
        # just the component box itself.
        svg.box(cx, top_y + height / 2, comp, w=COMP_W, h=COMP_H)
        return []

    # Container behind the children, with a clickable title carrying the parent
    # component's own IDD fields.
    svg.add(f'<g class="comp" data-cid="{comp.cid}">')
    svg._register(comp)
    svg.add(
        f'<rect x="{left:.1f}" y="{top_y:.1f}" width="{width:.1f}" '
        f'height="{height:.1f}" rx="9" fill="{_CARD_FILL}" '
        f'stroke="{_CARD_STROKE}" stroke-width="1.2"/>'
    )
    svg.add(
        f'<text x="{left + 11:.1f}" y="{top_y + 17:.1f}" class="t-type">'
        f"{_esc(title)}</text>"
    )
    svg.add("</g>")

    n = len(comp.children)
    inner_gap = 14
    child_cy = top_y + CARD_TITLE_H + COMP_H / 2
    content_w = n * CHILD_W + (n - 1) * inner_gap
    start_x = cx - content_w / 2 + CHILD_W / 2
    centers: list[float] = []
    prev = None
    for i, child in enumerate(comp.children):
        ccx = start_x + i * (CHILD_W + inner_gap)
        if prev is not None:
            svg.pipe(prev, child_cy, ccx - CHILD_W / 2, child_cy)
        svg.box(ccx, child_cy, child, w=CHILD_W, h=COMP_H)
        centers.append(ccx)
        prev = ccx + CHILD_W / 2
    return centers


def _local_child_centers(card: EquipCard, card_cx: float) -> list[float]:
    """X-centers of a card's children given the card's center (no drawing)."""
    n = len(card.comp.children)
    if n == 0:
        return []
    inner_gap = 14
    content_w = n * CHILD_W + (n - 1) * inner_gap
    start_x = card_cx - content_w / 2 + CHILD_W / 2
    return [start_x + i * (CHILD_W + inner_gap) for i in range(n)]


@dataclass
class PillEntry:
    """A deduplicated connection pill drawn above the equipment cards.

    ``targets`` holds the local x-centers of every component the pill connects
    to (a plant loop may serve coils on several cards), so one pill fans out to
    all of them.
    """

    label: str
    category: str          # box category: coil_cooling/coil_heating/airloop/oa
    group: str             # 'plant' | 'air' | 'oa'
    dashed: bool
    color: str             # connector stroke color
    targets: list[float] = field(default_factory=list)
    fields: list[tuple[str, str]] = field(default_factory=list)


# Connector color per service, so a glance distinguishes heating/cooling/air.
_CONN_COLOR = {
    "coil_cooling": "#0284c7",
    "coil_heating": "#dc2626",
    "airloop": "#475569",
}
_GROUP_LABEL = {"plant": "Plant Loops", "air": "Air Loops", "oa": "Outdoor Air"}
GROUP_GAP = 38   # horizontal gap between connection groups


def _build_pill_entries(cards, card_centers, child_centers) -> list[PillEntry]:
    """Deduplicate links into grouped pills: plant loops, air loops, then OA."""
    plant: dict[str, PillEntry] = {}
    air: dict[str, PillEntry] = {}
    oa: list[PillEntry] = []
    for card, cc, centers in zip(cards, card_centers, child_centers):
        for link in card.links:
            if link.child_index is not None and link.child_index < len(centers):
                target = centers[link.child_index]
            else:
                target = cc
            if link.category == "oa":
                oa.append(
                    PillEntry(link.label, "oa", "oa", False, "#3f4753", [target])
                )
            elif link.category == "airloop":
                entry = air.setdefault(
                    link.label,
                    PillEntry(link.label, "airloop", "air", True,
                              _CONN_COLOR["airloop"], fields=link.fields),
                )
                entry.targets.append(target)
            else:
                entry = plant.setdefault(
                    link.label,
                    PillEntry(link.label, link.category, "plant", True,
                              _CONN_COLOR.get(link.category, "#475569"),
                              fields=link.fields),
                )
                entry.targets.append(target)
    return (
        sorted(plant.values(), key=lambda e: e.label)
        + sorted(air.values(), key=lambda e: e.label)
        + oa
    )


def _pills_row_width(entries: list[PillEntry]) -> float:
    if not entries:
        return 0.0
    total = 0.0
    prev_group = None
    for entry in entries:
        if prev_group is not None:
            total += GROUP_GAP if entry.group != prev_group else CHIP_GAP
        total += _pill_width(entry.label)
        prev_group = entry.group
    return total


def _render_connections(
    svg: _Svg,
    entries: list[PillEntry],
    equip_origin: float,
    cx_mid: float,
    row_w: float,
    label_y: float,
    pill_cy: float,
    equip_top: float,
) -> None:
    """Draw the grouped connection pills and their connectors to the cards.

    Pills are laid out in a centered row, clustered by group (plant loops, air
    loops, outdoor air) behind a faint labeled container. Each pill fans a
    color-coded connector down to every component it serves — dashed for loops,
    a solid arrow for outdoor air.
    """
    # Place every pill, tracking the x-span of each group for its container.
    placed: list[tuple[PillEntry, float]] = []
    spans: dict[str, list[float]] = {}
    x = cx_mid - row_w / 2
    prev_group = None
    for entry in entries:
        if prev_group is not None:
            x += GROUP_GAP if entry.group != prev_group else CHIP_GAP
        width = _pill_width(entry.label)
        pill_cx = x + width / 2
        placed.append((entry, pill_cx))
        span = spans.setdefault(entry.group, [pill_cx - width / 2, pill_cx + width / 2])
        span[0] = min(span[0], pill_cx - width / 2)
        span[1] = max(span[1], pill_cx + width / 2)
        x += width
        prev_group = entry.group

    # Group containers + labels (drawn first, behind the pills).
    box_top = label_y - 13
    box_bottom = pill_cy + PILL_H / 2 + 8
    for group, (left, right) in spans.items():
        svg.add(
            f'<rect x="{left - 10:.1f}" y="{box_top:.1f}" '
            f'width="{(right - left) + 20:.1f}" height="{box_bottom - box_top:.1f}" '
            f'rx="9" fill="#f1f4f8" stroke="#d2d9e2" stroke-width="1"/>'
        )
        svg.add(
            f'<text x="{left - 4:.1f}" y="{label_y:.1f}" class="band-label" '
            f'style="font-weight:600;">{_esc(_GROUP_LABEL.get(group, group))}</text>'
        )

    # Pills + connectors.
    y0 = pill_cy + PILL_H / 2
    y1 = equip_top - 2
    for entry, pill_cx in placed:
        width = _pill_width(entry.label)
        pill = CompInfo(
            cid=_cid("ln"), name="", type_label=entry.label, idd="",
            category=entry.category, fields=entry.fields,
        )
        svg.box(pill_cx, pill_cy, pill, w=width, h=PILL_H)
        for target_local in entry.targets:
            target_x = equip_origin + target_local
            y_mid = (y0 + y1) / 2
            if entry.dashed:
                svg.add(
                    f'<path d="M {pill_cx:.1f} {y0:.1f} V {y_mid:.1f} '
                    f'H {target_x:.1f} V {y1:.1f}" fill="none" '
                    f'stroke="{entry.color}" stroke-width="1.7" '
                    f'stroke-dasharray="5 4"/>'
                )
            else:
                svg.add(
                    f'<path d="M {pill_cx:.1f} {y0:.1f} V {y_mid:.1f} '
                    f'H {target_x:.1f} V {y1:.1f}" class="pipe" fill="none"/>'
                )
                _oa_flow_arrow(svg, target_x, y1 - 6, "down")


def _render_zone_svg(model: ZoneModel) -> tuple[str, dict, int, int]:
    svg = _Svg()

    chip_ws = [_chip_width(s.comp.type_label) for s in model.schedules]
    controls_w = sum(chip_ws) + CHIP_GAP * (len(chip_ws) - 1) + 24

    cards = model.cards
    card_ws = [_card_width(c) for c in cards]
    equip_w = sum(card_ws) + EQUIP_GAP * (len(card_ws) - 1) if cards else 0.0

    # Lay the equipment row and its connection pills out in a local frame whose
    # equipment block starts at x=0, so the pills (which can fan out past the
    # cards) can be measured and the canvas sized to the true content extent.
    local_card_centers: list[float] = []
    local_child_centers: list[list[float]] = []
    x = 0.0
    for card, card_w in zip(cards, card_ws):
        cc = x + card_w / 2
        local_card_centers.append(cc)
        local_child_centers.append(_local_child_centers(card, cc))
        x += card_w + EQUIP_GAP

    entries = _build_pill_entries(cards, local_card_centers, local_child_centers)
    pills_row_w = _pills_row_width(entries)

    zone_w = max(280.0, equip_w * 0.55)
    inner_w = max(controls_w, equip_w, pills_row_w, zone_w, 360.0)
    total_w = inner_w + 2 * PAD
    cx_mid = PAD + inner_w / 2
    equip_origin = cx_mid - equip_w / 2  # center the equipment row

    card_centers = [equip_origin + cc for cc in local_card_centers]

    # --- vertical bands -----------------------------------------------------
    controls_top = PAD
    controls_title_y = controls_top + 15
    chip_cy = controls_top + 26 + CHIP_H / 2
    controls_bottom = controls_top + 26 + CHIP_H + 12

    has_conn = bool(entries)
    conn_label_y = controls_bottom + SECTION_GAP + 4   # group-label baseline
    pill_cy = conn_label_y + 12 + PILL_H / 2
    conn_bottom = (pill_cy + PILL_H / 2 + 8) if has_conn else controls_bottom

    equip_top = conn_bottom + (CONN_DROP if has_conn else SECTION_GAP)
    max_card_h = max((_card_height(c) for c in cards), default=0.0)
    equip_bottom = equip_top + max_card_h

    bus_y = equip_bottom + SERVE_DROP
    zone_top = bus_y + 30
    zone_cy = zone_top + ZONE_H / 2
    total_h = zone_top + ZONE_H + PAD

    # --- controls (schedules) ----------------------------------------------
    panel_x = cx_mid - controls_w / 2
    svg.add(
        f'<rect x="{panel_x:.1f}" y="{controls_top:.1f}" width="{controls_w:.1f}" '
        f'height="{controls_bottom - controls_top:.1f}" rx="10" '
        f'fill="#eef2f7" stroke="#cbd3dd" stroke-width="1"/>'
    )
    svg.add(
        f'<text x="{panel_x + 12:.1f}" y="{controls_title_y:.1f}" '
        f'class="band-label" style="font-weight:600;">'
        f"Thermostat &amp; Humidity Control</text>"
    )
    x_cursor = panel_x + 12
    for sched, chip_w in zip(model.schedules, chip_ws):
        ccx = x_cursor + chip_w / 2
        svg.box(ccx, chip_cy, sched.comp, w=chip_w, h=CHIP_H)
        x_cursor += chip_w + CHIP_GAP

    # --- equipment cards ----------------------------------------------------
    for card, ccx in zip(cards, card_centers):
        _render_card(svg, card, ccx, equip_top)

    # --- connection pills: plant loops / air loops / OA, each grouped ---------
    if entries:
        _render_connections(
            svg, entries, equip_origin, cx_mid, pills_row_w,
            conn_label_y, pill_cy, equip_top,
        )

    # --- serve pipes: every card drops into a shared bus, then into the zone -
    if card_centers:
        for card, ccx in zip(cards, card_centers):
            svg.pipe(ccx, equip_top + _card_height(card), ccx, bus_y)
        # The bus spans the cards and the zone-center drop point so the final
        # vertical pipe always meets it.
        left = min(card_centers + [cx_mid])
        right = max(card_centers + [cx_mid])
        if right > left:
            svg.pipe(left, bus_y, right, bus_y)
        svg.pipe(cx_mid, bus_y, cx_mid, zone_top)
        _oa_flow_arrow(svg, cx_mid, (bus_y + zone_top) / 2, "down")

    # --- the thermal zone ---------------------------------------------------
    zone_w_box = max(280.0, min(inner_w, 460.0))
    zx = cx_mid - zone_w_box / 2
    accent = _ACCENT.get("zone", "#16a34a")
    svg.add(f'<g class="comp" data-cid="{model.zone.cid}">')
    svg._register(model.zone)
    svg.add(
        f'<rect x="{zx:.1f}" y="{zone_top:.1f}" width="{zone_w_box:.1f}" '
        f'height="{ZONE_H}" rx="10" class="box" fill="#ffffff"/>'
    )
    svg.add(
        f'<rect x="{zx:.1f}" y="{zone_top:.1f}" width="{zone_w_box:.1f}" '
        f'height="7" rx="3" fill="{accent}" class="stripe"/>'
    )
    br = 17
    bx = zx + 18 + br
    by = zone_cy + 4
    svg.add(
        f'<circle cx="{bx:.1f}" cy="{by:.1f}" r="{br}" fill="{accent}"/>'
        f'<g transform="translate({bx:.1f},{by:.1f}) scale(1.05)">'
        f'{_zone_icon()}</g>'
    )
    tx = bx + br + 12
    svg.add(
        f'<text x="{tx:.1f}" y="{zone_cy - 4:.1f}" class="t-type" '
        f'style="font-size:14px;">{_esc(model.zone.name)}</text>'
    )
    spaces_label = (
        f"{model.spaces} space" + ("s" if model.spaces != 1 else "")
        if model.spaces
        else "no spaces"
    )
    svg.add(
        f'<text x="{tx:.1f}" y="{zone_cy + 14:.1f}" class="t-name">'
        f"Thermal Zone · {_esc(spaces_label)}</text>"
    )
    svg.add("</g>")

    body = "\n".join(svg.parts)
    svg_str = (
        f'<svg viewBox="0 0 {total_w:.0f} {total_h:.0f}" '
        f'class="loop-svg" preserveAspectRatio="xMidYMid meet" '
        f'xmlns="http://www.w3.org/2000/svg">\n{body}\n</svg>'
    )
    return svg_str, svg.info, int(total_w), int(total_h)


def _zone_icon() -> str:
    return (
        '<g stroke="#ffffff" stroke-width="1.6" fill="none" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M-8,9 V-1 L0,-8 L8,-1 V9 Z"/>'
        '<path d="M-2.5,9 V3 H2.5 V9"/></g>'
    )


# --------------------------------------------------------------------------- #
# Interactive HTML wrapper (mirrors loop_diagram.LoopDiagram)
# --------------------------------------------------------------------------- #


class ZoneDiagram:
    """IPython-displayable interactive SVG diagram of a ThermalZone."""

    def __init__(
        self,
        model: ZoneModel,
        width: int | str = "100%",
        diagram_id: str | None = None,
    ):
        self.model = model
        self.width = width
        self.diagram_id = diagram_id
        self._svg, self._info, self._w, self._h = _render_zone_svg(model)

    def __str__(self) -> str:
        return self._svg

    def _repr_mimebundle_(self, include=None, exclude=None):
        return {"text/html": self._repr_html_()}

    def _repr_html_(self) -> str:
        wid = "osm-loop-" + uuid.uuid4().hex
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


def render_thermal_zone(
    raw, *, width: int | str = "100%", diagram_id: str | None = None,
) -> ZoneDiagram:
    with _diagram_context(diagram_id):
        model = extract_thermal_zone(raw)
    return ZoneDiagram(model, width=width, diagram_id=diagram_id)
