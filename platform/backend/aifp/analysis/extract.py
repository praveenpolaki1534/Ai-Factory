"""Which stack a source tree is, and its AppModel when an extractor exists for that stack."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from aifp.analysis import aspnet, express, flaskapp, laravel, signals, spring

# Stacks with a static extractor, in detection order.
EXTRACTORS = {
    "laravel": laravel,
    "aspnetcore": aspnet,
    "express": express,
    "flask": flaskapp,
    "spring": spring,
}


def analyse(root: Path) -> dict[str, Any]:
    """``{detected: [...], stack, app_model}``. ``app_model`` is None when no extractor covers
    the detected stack (or nothing was detected), which the caller reports as unsupported."""
    detected = [d for d in (module.detect(root) for module in EXTRACTORS.values()) if d]
    if not detected:
        return {"detected": [], "stack": None, "app_model": None}
    primary = detected[0]
    model = EXTRACTORS[primary["stack"]].extract(root)
    return {
        "detected": detected,
        "stack": primary["stack"],
        # 1.5.0: the outside services and domain events, read by framework convention (18 T0).
        "app_model": signals.fill(root, model),
    }
