"""LibreLane RPC server: the ECC-compatible sidecar for ECOS Studio.

Speaks the recovered ECC wire protocol (see workspaceRuntimeCommands.ts for the
authoritative method/param/result shapes). workspace.create writes the on-disk
mirror the renderer reads; flow.run* drive LibreLane step-by-step (or a dry
simulation) and stream legacy `runtime.event` notifications the Electron
normalizer turns into the renderer's step protocol.
"""
from __future__ import annotations

import os
import sys
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from . import config as configmod
from . import mirror
from .flowdriver import DryDriver, RealDriver, SliceResult, librelane_importable
from .protocol import INVALID_PARAMS, METHOD_NOT_FOUND, JsonRpcStdioServer, RpcError, log

RUN_TAG = "ECOS_RUN"


def _librelane_version() -> str:
    try:
        from importlib.metadata import version

        return version("librelane")
    except Exception:  # noqa: BLE001
        return "unknown"


@dataclass
class Workspace:
    workspace_id: str
    directory: str
    create_params: Dict[str, Any]
    driver: Any = None  # built lazily on first flow call (building a real flow is costly)


class LibreLaneRpcServer:
    def __init__(self) -> None:
        self.rpc = JsonRpcStdioServer(self._dispatch)
        self._by_id: Dict[str, Workspace] = {}
        self._by_dir: Dict[str, str] = {}

    # --- lifecycle --------------------------------------------------------
    def serve(self) -> None:
        log(f"serving (librelane {_librelane_version()}, mode={self._mode()})")
        self.rpc.serve_forever()

    def _mode(self) -> str:
        return os.environ.get("ECOS_LIBRELANE_MODE", "auto").strip().lower() or "auto"

    # --- dispatch ---------------------------------------------------------
    def _dispatch(self, method: str, params: Dict[str, Any]) -> Any:
        handler = self._HANDLERS.get(method)
        if handler is None:
            raise RpcError(METHOD_NOT_FOUND, f"method not found: {method}")
        return handler(self, params)

    # --- rpc.* ------------------------------------------------------------
    def _hello(self, params: Dict[str, Any]) -> Dict[str, Any]:
        ver = _librelane_version()
        return {
            "version": 1,
            "capabilities": [
                "workspace.create", "workspace.open", "workspace.close",
                "workspace.home", "workspace.info", "flow.run", "flow.run_step",
            ],
            "libreLaneVersion": ver,
            "eccVersion": f"librelane-runtime/{ver}",
        }

    def _ping(self, params: Dict[str, Any]) -> Dict[str, Any]:
        return {"ok": True}

    def _shutdown(self, params: Dict[str, Any]) -> Dict[str, Any]:
        log("shutdown requested; exiting")
        # Reply is flushed by the loop before we exit on the next tick.
        sys.stdout.flush()
        os._exit(0)  # noqa: no cleanup needed; child tool processes are in our group

    # --- workspace.* ------------------------------------------------------
    def _register(self, directory: str, create_params: Dict[str, Any]) -> Workspace:
        directory = os.path.abspath(directory)
        existing_id = self._by_dir.get(directory)
        if existing_id and existing_id in self._by_id:
            ws = self._by_id[existing_id]
            ws.create_params = create_params or ws.create_params
            return ws
        ws = Workspace(uuid.uuid4().hex, directory, create_params)
        self._by_id[ws.workspace_id] = ws
        self._by_dir[directory] = ws.workspace_id
        return ws

    def _require(self, params: Dict[str, Any]) -> Workspace:
        wid = params.get("workspaceId")
        if not isinstance(wid, str) or wid not in self._by_id:
            raise RpcError(INVALID_PARAMS, f"unknown workspaceId: {wid!r}")
        return self._by_id[wid]

    def _create_workspace(self, params: Dict[str, Any]) -> Dict[str, Any]:
        directory = params.get("directory")
        if not isinstance(directory, str) or not directory:
            raise RpcError(INVALID_PARAMS, "workspace.create requires 'directory'")
        directory = os.path.abspath(directory)
        os.makedirs(directory, exist_ok=True)
        mirror.write_initial_mirror(directory, params)
        try:
            configmod.write_librelane_config(directory, params)  # for real-mode runs
        except Exception as exc:  # noqa: BLE001 - config gen must never block create
            log(f"librelane config generation skipped: {type(exc).__name__}: {exc}")
        ws = self._register(directory, params)
        return {"directory": ws.directory, "workspaceId": ws.workspace_id}

    def _open_workspace(self, params: Dict[str, Any]) -> Dict[str, Any]:
        directory = params.get("directory")
        if not isinstance(directory, str) or not directory:
            raise RpcError(INVALID_PARAMS, "workspace.open requires 'directory'")
        directory = os.path.abspath(directory)
        if not os.path.isfile(os.path.join(directory, "home", "flow.json")):
            raise RpcError(INVALID_PARAMS, f"not an ECOS workspace: {directory}")
        ws = self._register(directory, self._reconstruct_params(directory))
        return {"directory": ws.directory, "workspaceId": ws.workspace_id}

    def _close_workspace(self, params: Dict[str, Any]) -> Dict[str, Any]:
        wid = params.get("workspaceId")
        if isinstance(wid, str) and wid in self._by_id:
            ws = self._by_id.pop(wid)
            self._by_dir.pop(ws.directory, None)
        return {"ok": True}

    def _workspace_home(self, params: Dict[str, Any]) -> Dict[str, Any]:
        ws = self._require(params)
        return {"path": mirror.home_json_path(ws.directory)}

    def _workspace_info(self, params: Dict[str, Any]) -> Dict[str, Any]:
        ws = self._require(params)  # noqa: F841 - validates the handle
        return {"id": params.get("id", ""), "info": {}, "step": params.get("step", "")}

    def _refresh_config(self, params: Dict[str, Any]) -> Dict[str, Any]:
        self._require(params)
        return {"refreshed": True}

    def _sync_config(self, params: Dict[str, Any]) -> Dict[str, Any]:
        ws = self._require(params)
        return {
            "configPath": params.get("configPath", ""),
            "directory": ws.directory,
            "parametersChanged": False,
            "refreshed": True,
        }

    def _reset_flow(self, params: Dict[str, Any]) -> Dict[str, Any]:
        ws = self._require(params)
        mirror.reset_all_steps(ws.directory)
        return {"ok": True}

    def _cancel(self, params: Dict[str, Any]) -> Dict[str, Any]:
        # Legacy cancel is process-kill; acknowledge but do nothing here.
        return {"cancelled": False}

    # --- flow.* -----------------------------------------------------------
    def _driver_for(self, ws: Workspace):
        if ws.driver is not None:
            return ws.driver
        mode = self._mode()
        cfg_path = configmod.librelane_config_path(ws.directory)
        want_real = mode == "real" or (mode == "auto" and librelane_importable() and cfg_path)
        if want_real and cfg_path:
            try:
                ws.driver = RealDriver(ws.directory, ws.create_params, cfg_path, tag=RUN_TAG)
                log(f"real LibreLane driver ready for {ws.directory}")
                return ws.driver
            except Exception as exc:  # noqa: BLE001
                if mode == "real":
                    raise RpcError(INVALID_PARAMS, f"LibreLane build failed: {exc}")
                log(f"real driver unavailable ({type(exc).__name__}: {exc}); using dry")
        ws.driver = DryDriver(ws.directory, ws.create_params)
        return ws.driver

    def _emit(self, cmd: str, phase: str, directory: str, step: str, data: Dict[str, Any]) -> None:
        payload = {"step": step, "directory": directory, **data}
        self.rpc.notify(
            "runtime.event",
            {"type": "event", "cmd": cmd, "phase": phase, "data": payload,
             "message": [f"{step} {phase}"]},
        )

    def _run_one(self, ws: Workspace, driver, cmd: str, step: str, rerun: bool) -> SliceResult:
        directory = ws.directory
        self._emit(cmd, "started", directory, step, {"state": "Ongoing"})
        mirror.set_step_state(directory, step, "Ongoing")
        result = driver.run_slice(step, rerun=rerun)
        for sub in result.substeps:
            self._emit(cmd, "subflow.stage", directory, step, {
                "subflow_step": sub.subflow_step,
                "runtime": sub.runtime,
                "peak_memory_mb": sub.peak_mb,
            })
        if result.state == "Success":
            self._emit(cmd, "completed", directory, step,
                       {"state": "Success", "runtime": result.runtime})
            mirror.set_step_state(directory, step, "Success",
                                  runtime=result.runtime, peak_mb=result.peak_mb)
        else:
            self._emit(cmd, "failed", directory, step,
                       {"state": result.state, "error": result.error})
            mirror.set_step_state(directory, step, result.state, runtime=result.runtime)
        return result

    def _run_step(self, params: Dict[str, Any]) -> Dict[str, Any]:
        ws = self._require(params)
        step = params.get("step")
        if not isinstance(step, str) or not step:
            raise RpcError(INVALID_PARAMS, "flow.run_step requires 'step'")
        driver = self._driver_for(ws)
        result = self._run_one(ws, driver, "run_step", step, bool(params.get("rerun")))
        return {"state": result.state, "step": step}

    def _run_flow(self, params: Dict[str, Any]) -> Dict[str, Any]:
        ws = self._require(params)
        rerun = bool(params.get("rerun"))
        driver = self._driver_for(ws)
        if rerun:
            mirror.reset_all_steps(ws.directory)
        for step in driver.ecc_steps():
            result = self._run_one(ws, driver, "rtl2gds", step, rerun)
            if result.state != "Success":
                break
        return {"rerun": rerun}

    # --- helpers ----------------------------------------------------------
    def _reconstruct_params(self, directory: str) -> Dict[str, Any]:
        """Rebuild a minimal create payload from an on-disk workspace (reopen)."""
        params: Dict[str, Any] = {}
        pdk_path = os.path.join(directory, "home", "pdk.json")
        try:
            import json

            with open(pdk_path, "r", encoding="utf-8") as fh:
                pdk_doc = json.load(fh) or {}
            params["pdk"] = pdk_doc.get("name") or pdk_doc.get("tech") or ""
            params["pdkRoot"] = pdk_doc.get("root") or ""
        except Exception:  # noqa: BLE001
            pass
        return {"directory": directory, **params}

    _HANDLERS = {
        "rpc.hello": _hello,
        "rpc.ping": _ping,
        "rpc.shutdown": _shutdown,
        "workspace.create": _create_workspace,
        "workspace.open": _open_workspace,
        "workspace.close": _close_workspace,
        "workspace.home": _workspace_home,
        "workspace.info": _workspace_info,
        "workspace.refresh_config": _refresh_config,
        "workspace.sync_config": _sync_config,
        "workspace.reset_flow": _reset_flow,
        "operation.cancel": _cancel,
        "flow.run": _run_flow,
        "flow.run_step": _run_step,
    }


def main() -> int:
    LibreLaneRpcServer().serve()
    return 0
