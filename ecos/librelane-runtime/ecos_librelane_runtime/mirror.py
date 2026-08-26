"""The on-disk workspace mirror the ECOS renderer reads.

Per ecos/librelane-runtime/GUI-ARTIFACT-CONTRACT.md, the renderer recognizes and
renders a workspace from `home/{flow,parameters,home,pdk}.json`. This module is the
single writer of that mirror: it translates the sidecar's create payload into those
files and updates step state as the flow runs.
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional

from .steps import ECC_STEPS

STEP_TOOL = "ecc"  # keeps ECC step-config editors + icons/routes resolving in the renderer
DEFAULT_STATE = "Unstart"


def _home_dir(directory: str) -> str:
    return os.path.join(directory, "home")


def _read_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _write_json(path: str, obj: Any) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=2)
        fh.write("\n")
    os.replace(tmp, path)  # atomic: the renderer never sees a half-written file


def _param(params: Dict[str, Any], *keys: str, default: Any = None) -> Any:
    """First present value among snake_case / space / dotted variants."""
    for key in keys:
        if key in params and params[key] not in (None, ""):
            return params[key]
    return default


def _empty_step(name: str) -> Dict[str, Any]:
    return {
        "name": name,
        "tool": STEP_TOOL,
        "state": DEFAULT_STATE,
        "runtime": "",
        "peak memory (mb)": 0,
        "info": {},
    }


def flow_step_names(flow_config: Optional[Dict[str, Any]]) -> List[str]:
    """Step names for the workspace: the flowConfig list if given, else the 13 ECC names."""
    if flow_config and isinstance(flow_config.get("steps"), list) and flow_config["steps"]:
        return [str(s) for s in flow_config["steps"]]
    return list(ECC_STEPS)


def write_initial_mirror(directory: str, create_params: Dict[str, Any]) -> str:
    """Write the four home/*.json files for a fresh workspace. Returns home.json path."""
    home = _home_dir(directory)
    os.makedirs(home, exist_ok=True)

    params = create_params.get("parameters") or {}
    pdk = create_params.get("pdk") or _param(params, "pdk", "PDK", default="")
    pdk_root = create_params.get("pdkRoot") or create_params.get("pdk_root") or ""

    top = _param(params, "top_module", "Top module", "topModule", default="")
    design = _param(params, "design", "Design", default=top)

    flow_path = os.path.join(home, "flow.json")
    parameters_path = os.path.join(home, "parameters.json")
    home_path = os.path.join(home, "home.json")
    pdk_path = os.path.join(home, "pdk.json")

    names = flow_step_names(create_params.get("flowConfig") or create_params.get("flow_config"))
    _write_json(flow_path, {"steps": [_empty_step(n) for n in names]})

    parameters_doc = {
        "Design": design,
        "Top module": top,
        "PDK": pdk,
        "Clock": _param(params, "clock", "Clock", default="clk"),
        "Frequency max [MHz]": _param(
            params, "frequency_max", "Frequency max [MHz]", "frequencyMax", default=0
        ),
        "Core.Utilitization": _param(
            params, "core_utilization", "Core.Utilitization", "coreUtilization",
            "utilitization", default=0
        ),
    }
    _write_json(parameters_path, parameters_doc)

    _write_json(
        home_path,
        {
            "flow": flow_path,
            "parameters": parameters_path,
            "checklist": {},
            "layout": {},
            "metrics": {},
        },
    )

    _write_json(
        pdk_path,
        {"name": pdk, "root": pdk_root, "tech": pdk, "lefs": [], "libs": []},
    )

    return home_path


def _load_flow(directory: str) -> Dict[str, Any]:
    path = os.path.join(_home_dir(directory), "flow.json")
    doc = _read_json(path)
    if not isinstance(doc, dict) or not isinstance(doc.get("steps"), list):
        raise ValueError(f"malformed flow.json at {path}")
    return doc


def set_step_state(
    directory: str,
    step_name: str,
    state: str,
    runtime: Optional[str] = None,
    peak_mb: Optional[float] = None,
    info: Optional[Dict[str, Any]] = None,
) -> None:
    """Update one step's state in home/flow.json (created lazily if missing)."""
    doc = _load_flow(directory)
    for step in doc["steps"]:
        if step.get("name") == step_name:
            step["state"] = state
            if runtime is not None:
                step["runtime"] = runtime
            if peak_mb is not None:
                step["peak memory (mb)"] = peak_mb
            if info is not None:
                step["info"] = info
            break
    else:
        entry = _empty_step(step_name)
        entry["state"] = state
        doc["steps"].append(entry)
    _write_json(os.path.join(_home_dir(directory), "flow.json"), doc)


def reset_all_steps(directory: str) -> None:
    doc = _load_flow(directory)
    for step in doc["steps"]:
        step["state"] = DEFAULT_STATE
        step["runtime"] = ""
        step["peak memory (mb)"] = 0
        step["info"] = {}
    _write_json(os.path.join(_home_dir(directory), "flow.json"), doc)


def step_names_on_disk(directory: str) -> List[str]:
    return [str(s.get("name")) for s in _load_flow(directory)["steps"] if s.get("name")]


def home_json_path(directory: str) -> str:
    return os.path.join(_home_dir(directory), "home.json")
