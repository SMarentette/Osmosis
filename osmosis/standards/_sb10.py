"""NECB SB-10 lighting power density override.

``SB10_LPD.json`` is NECB Table 4.2.1.6.(1) in W/m².  When SB-10 lighting is
enabled, a space type's name is fuzzy-matched against this table and, if the
match scores well enough, its lighting power density is replaced.  ASHRAE never
uses SB-10 (its rows carry no W/ft² lighting column).
"""
from __future__ import annotations

import functools
import json
import re

from ..convert import Convert
from ._db import SB10_JSON

_FT2_PER_M2 = Convert.M2_TO_FT2
_SCORE_THRESHOLD = 16


@functools.lru_cache(maxsize=1)
def _entries() -> tuple[tuple[str, float], ...]:
    """Flatten the LPD tree to ``(label, W/ft²)`` leaves."""
    data = json.loads(SB10_JSON.read_text(encoding="utf-8"))

    def flatten(node, parents=()):
        for key, value in node.items():
            if isinstance(value, (int, float)):
                label = " - ".join([*parents, key])
                yield (label, value / _FT2_PER_M2)
            elif isinstance(value, dict):
                yield from flatten(value, (*parents, key))

    merged = {
        **data.get("building_area_types", {}),
        **data.get("common_space_types", {}),
        **data.get("building_specific_space_types", {}),
    }
    return tuple(flatten(merged))


def _normalize(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def _score(search: str, label: str) -> int:
    a, b = _normalize(search), _normalize(label)
    if not a or not b:
        return 0
    if a == b:
        return 100
    s = 50 if (a in b or b in a) else 0
    a_tokens, b_tokens = set(a.split()), set(b.split())
    for tok in a_tokens:
        if tok in b_tokens:
            s += 14 if len(tok) > 4 else 8
    return s


def lpd_w_ft2(space_type_name: str) -> float | None:
    """Best SB-10 lighting power density (W/ft²) for a name, or ``None``."""
    best_label, best_value, best_score = None, None, -1
    for label, value in _entries():
        score = _score(space_type_name, label)
        # tie-break on label A->Z to match the reference implementation
        if score > best_score or (score == best_score and label < (best_label or "")):
            best_label, best_value, best_score = label, value, score
    if best_score >= _SCORE_THRESHOLD:
        return best_value
    return None
