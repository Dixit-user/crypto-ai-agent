"""Conservative application of validated parameter values."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent.parent
CONSTANTS_PATH = ROOT / "config" / "constants.py"


def apply_candidate(candidate: dict[str, Any]) -> list[str]:
    text = CONSTANTS_PATH.read_text(encoding="utf-8")
    replacements = {
        "ATR_1M_MAX_PCT": float(candidate["atr_1m_max_pct"]),
        "MIN_RVOL": float(candidate["min_rvol"]),
    }
    changed: list[str] = []
    for name, value in replacements.items():
        pattern = rf"(?m)^({re.escape(name)}\s*=)\s*[^\n]+$"
        match = re.search(pattern, text)
        if not match:
            raise RuntimeError(f"Could not find {name} in constants.py")
        rendered = f"{value:.2f}" if name == "ATR_1M_MAX_PCT" else f"{value:.1f}"
        text = re.sub(pattern, rf"\1 {rendered}", text, count=1)
        changed.append(name)
    CONSTANTS_PATH.write_text(text, encoding="utf-8")
    return changed
