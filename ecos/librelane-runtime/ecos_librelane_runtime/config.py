"""Translate the ECOS workspace.create payload into a LibreLane config.

Produces `<directory>/librelane/config.json` consumed by the real driver. The
mapping follows the plan's WorkspaceConfig -> LibreLane dict table. It is only
exercised in real mode (Stage 2d); dry mode never reads it.
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional


def _params(create_params: Dict[str, Any]) -> Dict[str, Any]:
    return create_params.get("parameters") or {}


def _pick(params: Dict[str, Any], *keys: str, default: Any = None) -> Any:
    for key in keys:
        if key in params and params[key] not in (None, ""):
            return params[key]
    return default


def _abspaths(directory: str, files: List[str]) -> List[str]:
    out = []
    for f in files or []:
        out.append(f if os.path.isabs(f) else os.path.join(directory, f))
    return out


def build_librelane_config(directory: str, create_params: Dict[str, Any]) -> Dict[str, Any]:
    params = _params(create_params)
    top = _pick(params, "top_module", "Top module", "topModule", default="top")

    cfg: Dict[str, Any] = {
        "meta": {"version": 2, "flow": "Classic"},
        "DESIGN_NAME": top,
        "VERILOG_FILES": _abspaths(directory, create_params.get("rtlList") or []),
    }

    clock = _pick(params, "clock", "Clock")
    freq = _pick(params, "frequency_max", "Frequency max [MHz]", "frequencyMax")
    if clock:
        cfg["CLOCK_PORT"] = clock
    if freq:
        try:
            cfg["CLOCK_PERIOD"] = round(1000.0 / float(freq), 4)  # MHz -> ns
        except (TypeError, ValueError, ZeroDivisionError):
            pass

    sdc = create_params.get("sdc")
    if sdc:
        cfg["PNR_SDC_FILE"] = sdc
        cfg["SIGNOFF_SDC_FILE"] = sdc

    die_mode = _pick(params, "die_area_mode", "dieAreaMode")
    if die_mode == "width_height":
        w = _pick(params, "die_width", "dieWidth", default=0)
        h = _pick(params, "die_height", "dieHeight", default=0)
        cfg["FP_SIZING"] = "absolute"
        cfg["DIE_AREA"] = [0, 0, w, h]
    else:
        util = _pick(params, "core_utilization", "Core.Utilitization", "utilitization")
        if util:
            cfg["FP_SIZING"] = "relative"
            cfg["FP_CORE_UTIL"] = util

    density = _pick(params, "target_density", "Target density", "targetDensity")
    if density:
        cfg["PL_TARGET_DENSITY_PCT"] = density
    fanout = _pick(params, "max_fanout", "Max fanout", "maxFanout")
    if fanout:
        cfg["MAX_FANOUT_CONSTRAINT"] = fanout

    return cfg


def write_librelane_config(directory: str, create_params: Dict[str, Any]) -> str:
    cfg = build_librelane_config(directory, create_params)
    out_dir = os.path.join(directory, "librelane")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "config.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2)
        fh.write("\n")
    return path


def librelane_config_path(directory: str) -> Optional[str]:
    path = os.path.join(directory, "librelane", "config.json")
    return path if os.path.isfile(path) else None
