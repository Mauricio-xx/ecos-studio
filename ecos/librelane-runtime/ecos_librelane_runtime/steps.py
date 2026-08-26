"""ECC coarse step vocabulary and the LibreLane -> ECC slice partition.

ECOS's renderer knows exactly 13 canonical flow steps (see
apps/renderer/src/utils/projectFlow.ts). LibreLane's Classic/Chip flow has ~70-90
fine-grained steps. Reusing the 13 ECC names verbatim keeps the whole renderer
(step grid, timeline, dashboards, QoR) working with zero vocabulary change.

Each ECC step maps to a contiguous slice of the real LibreLane step list. The
partition below is order-preserving and heuristic: it is data-driven and logged,
tuned against the real step ids at Stage 2d. Nothing is ever dropped -- an
unmatched LibreLane step falls into the current bucket so slices stay contiguous.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

# The 13 canonical ECC step names, in flow order.
ECC_STEPS: List[str] = [
    "Synth",
    "Floor",
    "Fanout",
    "Place",
    "CTS",
    "Legal",
    "Route",
    "DRC",
    "LVS",
    "Filler",
    "RCX",
    "STA",
    "Harden",
]

# Ordered LibreLane-step-id patterns per ECC bucket. First forward match (at or
# after the current bucket) advances the pointer; see partition() for the rule.
_PATTERNS: Dict[str, List[str]] = {
    "Synth": [r"^Yosys\.", r"Synth", r"Checker\.YosysUnmapped", r"Checker\.YosysSynth",
              r"OpenROAD\.CheckSDCFiles", r"OpenROAD\.STAPrePNR", r"OpenROAD\.CheckAntennas$"],
    "Floor": [r"OpenROAD\.Floorplan", r"OpenROAD\.IOPlacement", r"Odb\.SetPowerConnections",
              r"Odb\.ManualMacroPlacement", r"OpenROAD\.CutRows", r"OpenROAD\.TapEndcapInsertion",
              r"Odb\.AddPDNObstructions", r"OpenROAD\.GeneratePDN", r"Odb\.AddRoutingObstructions"],
    "Fanout": [r"OpenROAD\.RepairDesignPostGPL", r"OpenROAD\.Fanout"],
    "Place": [r"OpenROAD\.GlobalPlacement", r"Odb\.ManualGlobalPlacement",
              r"OpenROAD\.BasicMacroPlacement", r"OpenROAD\.RepairDesign\b",
              r"OpenROAD\.DetailedPlacement$"],
    "CTS": [r"OpenROAD\.CTS"],
    "Legal": [r"OpenROAD\.ResizerTimingPostCTS", r"OpenROAD\..*Legaliz", r"Odb\.DiodesOnPorts"],
    "Route": [r"OpenROAD\.GlobalRouting", r"OpenROAD\.DetailedRouting",
              r"OpenROAD\.RepairAntennas", r"OpenROAD\..*Routing", r"Odb\.HeuristicDiodeInsertion"],
    "DRC": [r"Magic\.DRC", r"KLayout\.DRC", r"Checker\.MagicDRC", r"Checker\.KLayoutDRC",
            r"Checker\.DRC"],
    "LVS": [r"Magic\.SpiceExtraction", r"Netgen\.LVS", r"Checker\.LVS", r"Checker\.SpiceExtraction"],
    "Filler": [r"OpenROAD\.FillInsertion", r"Magic\.StreamFill"],
    "RCX": [r"OpenROAD\.RCX", r"OpenROAD\.SetupRCCornerParasitics", r"OpenROAD\.DumpRCValues",
            r"OpenROAD\.ParasiticsExtraction", r"OpenROAD\.STAPostPNR"],
    "STA": [r"OpenROAD\.STA\b", r"OpenROAD\.IRDropReport", r"OpenROAD\.CheckAntennas",
            r"Checker\.TimingViolations", r"Checker\.SetupViolations", r"Checker\.HoldViolations"],
    "Harden": [r"KLayout\.StreamOut", r"Magic\.StreamOut", r"KLayout\.XOR", r"Checker\.XOR",
               r"Magic\.WriteLEF", r"OpenROAD\.WriteAbstract", r"Odb\.CheckMacroAntennaProperties",
               r"Misc\.ReportManufacturability", r"Checker\.PowerGridViolations",
               r"KLayout\.SealRing", r"KLayout\.SealRingStreamOut"],
}

_COMPILED: Dict[str, List[re.Pattern]] = {
    ecc: [re.compile(p) for p in pats] for ecc, pats in _PATTERNS.items()
}


def _forward_match(step_id: str, cur: int) -> Optional[int]:
    """Lowest ECC bucket index >= cur whose patterns match step_id, else None."""
    for idx in range(cur, len(ECC_STEPS)):
        for pat in _COMPILED[ECC_STEPS[idx]]:
            if pat.search(step_id):
                return idx
    return None


def partition(step_ids: List[str]) -> Tuple[Dict[str, List[str]], List[str]]:
    """Assign each LibreLane step id (in order) to an ECC bucket.

    Returns (buckets, unmatched) where buckets[ecc_name] is the ordered list of
    LibreLane ids in that coarse step, and unmatched lists ids that hit no pattern
    (kept in the current bucket, reported for partition tuning).
    """
    buckets: Dict[str, List[str]] = {name: [] for name in ECC_STEPS}
    unmatched: List[str] = []
    cur = 0
    for step_id in step_ids:
        matched = _forward_match(step_id, cur)
        if matched is not None:
            cur = matched
        else:
            unmatched.append(step_id)
        buckets[ECC_STEPS[cur]].append(step_id)
    return buckets, unmatched


def slice_bounds(step_ids: List[str]) -> List[Tuple[str, Optional[str], Optional[str]]]:
    """(ecc_name, frm_id, to_id) per ECC step that owns at least one LibreLane step.

    frm/to are LibreLane step ids to hand to flow.start(frm=, to=). ECC steps with
    no owned LibreLane step are omitted (they collapse into their neighbours).
    """
    buckets, _ = partition(step_ids)
    out: List[Tuple[str, Optional[str], Optional[str]]] = []
    for name in ECC_STEPS:
        ids = buckets[name]
        if not ids:
            continue
        out.append((name, ids[0], ids[-1]))
    return out


# Dry-mode substep names per ECC step: plausible LibreLane ids used when no real
# LibreLane run happens (wiring/tests). Not authoritative; illustrative only.
DRY_SUBSTEPS: Dict[str, List[str]] = {
    "Synth": ["Yosys.Synthesis", "Checker.YosysUnmappedCells", "OpenROAD.CheckSDCFiles"],
    "Floor": ["OpenROAD.Floorplan", "OpenROAD.IOPlacement", "OpenROAD.TapEndcapInsertion"],
    "Fanout": ["OpenROAD.RepairDesignPostGPL"],
    "Place": ["OpenROAD.GlobalPlacement", "OpenROAD.DetailedPlacement"],
    "CTS": ["OpenROAD.CTS"],
    "Legal": ["OpenROAD.ResizerTimingPostCTS"],
    "Route": ["OpenROAD.GlobalRouting", "OpenROAD.DetailedRouting"],
    "DRC": ["KLayout.DRC"],
    "LVS": ["Netgen.LVS"],
    "Filler": ["OpenROAD.FillInsertion"],
    "RCX": ["OpenROAD.RCX", "OpenROAD.STAPostPNR"],
    "STA": ["OpenROAD.STA"],
    "Harden": ["KLayout.StreamOut", "Magic.WriteLEF"],
}
