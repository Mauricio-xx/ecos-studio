"""Flow execution: a real LibreLane driver and a dry (no-tool) driver.

Both expose the same small interface the RPC server orchestrates:
  - ecc_steps()            -> ordered coarse ECC steps this flow will run
  - run_slice(step, rerun) -> SliceResult (substeps that completed + overall state)

The dry driver simulates the flow so the whole ECOS integration and its tests run
without the LibreLane toolchain. The real driver drives LibreLane step-by-step via
the Python API, exactly like the Stage 0b spike (graduated here).
"""
from __future__ import annotations

import glob
import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from . import steps as stepmod


def fmt_seconds(seconds: float) -> str:
    seconds = max(0, int(round(seconds)))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


@dataclass
class Substep:
    subflow_step: str
    runtime: str = ""
    peak_mb: Optional[float] = None


@dataclass
class SliceResult:
    ecc_step: str
    state: str  # Success | Incomplete | Invalid
    substeps: List[Substep] = field(default_factory=list)
    runtime: str = ""
    peak_mb: Optional[float] = None
    error: Optional[str] = None


class DryDriver:
    """Deterministic simulation: no tools, no LibreLane import. Used for wiring/tests."""

    def __init__(self, directory: str, create_params: Dict[str, Any]):
        self.directory = directory
        self.create_params = create_params

    def ecc_steps(self) -> List[str]:
        return list(stepmod.ECC_STEPS)

    def run_slice(self, ecc_step: str, rerun: bool = False) -> SliceResult:
        subs: List[Substep] = []
        total = 0.0
        peak = 0.0
        for i, sid in enumerate(stepmod.DRY_SUBSTEPS.get(ecc_step, [ecc_step])):
            secs = 3.0 + i  # deterministic, not wall-clock
            mb = 512.0 + 32.0 * i
            total += secs
            peak = max(peak, mb)
            subs.append(Substep(subflow_step=sid, runtime=fmt_seconds(secs), peak_mb=mb))
        return SliceResult(
            ecc_step=ecc_step,
            state="Success",
            substeps=subs,
            runtime=fmt_seconds(total),
            peak_mb=peak,
        )


class RealDriver:
    """Drive real LibreLane step-by-step. Requires `librelane` importable + a PDK."""

    def __init__(
        self,
        directory: str,
        create_params: Dict[str, Any],
        config_file: str,
        tag: str = "ECOS_RUN",
    ):
        self.directory = directory
        self.create_params = create_params
        self.config_file = config_file
        self.tag = tag
        self.pdk = create_params.get("pdk") or "ihp-sg13g2"
        self.pdk_root = create_params.get("pdkRoot") or create_params.get("pdk_root") or ""
        self._flow = None
        self._step_ids: List[str] = []
        self._bounds: List = []
        self._build()

    def _build(self) -> None:
        # Lazy import: librelane is only present in the flow env (nix devshell / venv).
        from librelane.config import Config
        from librelane.flows import Flow, SequentialFlow

        meta = Config.get_meta(self.config_file)
        if meta is None or meta.flow is None:
            raise RuntimeError(f"config {self.config_file} has no meta.flow")
        TargetFlow = Flow.factory.get(meta.flow)
        if TargetFlow is None:
            raise RuntimeError(f"unknown flow {meta.flow!r}")
        if meta.substituting_steps is not None and issubclass(TargetFlow, SequentialFlow):
            TargetFlow = TargetFlow.Substitute(meta.substituting_steps)
        self._flow = TargetFlow(
            (self.config_file,),
            pdk=self.pdk,
            pdk_root=self.pdk_root,
            scl=None,
            pad=None,
            config_override_strings=[],
            design_dir=self.directory,
        )
        self._step_ids = [s.id for s in self._flow.Steps]
        self._bounds = stepmod.slice_bounds(self._step_ids)

    def ecc_steps(self) -> List[str]:
        return [name for name, _frm, _to in self._bounds]

    def _run_dir(self) -> str:
        return os.path.abspath(os.path.join(self._flow.design_dir, "runs", self.tag))

    def _step_dirs(self, run_dir: str) -> Dict[str, str]:
        out: Dict[str, str] = {}
        if not os.path.isdir(run_dir):
            return out
        for name in os.listdir(run_dir):
            head = name.split("-", 1)[0]
            if head.isdigit() and "-" in name:
                out[name] = os.path.join(run_dir, name)
        return out

    @staticmethod
    def _metrics(step_dir: str) -> Dict[str, Any]:
        p = os.path.join(step_dir, "state_out.json")
        if not os.path.isfile(p):
            return {}
        try:
            with open(p, "r", encoding="utf-8") as fh:
                return (json.load(fh) or {}).get("metrics", {}) or {}
        except Exception:  # noqa: BLE001
            return {}

    def _bounds_for(self, ecc_step: str):
        for name, frm, to in self._bounds:
            if name == ecc_step:
                return frm, to
        return None, None

    def run_slice(self, ecc_step: str, rerun: bool = False) -> SliceResult:
        frm, to = self._bounds_for(ecc_step)
        if frm is None:
            # No LibreLane step owned by this ECC bucket: nothing to run, still Success.
            return SliceResult(ecc_step=ecc_step, state="Success", runtime="00:00:00")

        run_dir = self._run_dir()
        before = set(self._step_dirs(run_dir))
        t0 = time.time()
        try:
            self._flow.start(tag=self.tag, frm=frm, to=to, with_initial_state=None)
        except Exception as exc:  # noqa: BLE001
            return SliceResult(
                ecc_step=ecc_step,
                state="Incomplete",
                runtime=fmt_seconds(time.time() - t0),
                error=f"{type(exc).__name__}: {exc}",
            )

        after = self._step_dirs(run_dir)
        new = sorted(
            [(int(n.split("-", 1)[0]), n) for n in after if n not in before]
        )
        subs: List[Substep] = []
        peak = 0.0
        for _ordinal, name in new:
            sid = name.split("-", 1)[1]
            metrics = self._metrics(after[name])
            mb = metrics.get("runtime__memory__peak") or metrics.get("__peak_memory_mb")
            subs.append(Substep(subflow_step=sid, peak_mb=mb if isinstance(mb, (int, float)) else None))
            if isinstance(mb, (int, float)):
                peak = max(peak, mb)
        return SliceResult(
            ecc_step=ecc_step,
            state="Success",
            substeps=subs,
            runtime=fmt_seconds(time.time() - t0),
            peak_mb=peak or None,
        )


def librelane_importable() -> bool:
    try:
        import importlib.util

        return importlib.util.find_spec("librelane") is not None
    except Exception:  # noqa: BLE001
        return False
