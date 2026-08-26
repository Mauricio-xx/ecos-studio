#!/usr/bin/env python3
"""Dry-mode smoke test: drive the real sidecar over the wire protocol and check
that it (a) writes the R1 on-disk mirror, (b) streams the legacy runtime.event
sequence, and (c) advances home/flow.json step state. No LibreLane, no Electron.

Run: python3 tests/test_sidecar_dry.py
"""
import json
import os
import subprocess
import sys
import tempfile
import threading

PKG_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Client:
    def __init__(self, workdir):
        env = dict(os.environ)
        env["PYTHONPATH"] = PKG_ROOT + os.pathsep + env.get("PYTHONPATH", "")
        env["ECOS_LIBRELANE_MODE"] = "dry"
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "ecos_librelane_runtime", "rpc", "serve", "--stdio"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=env, cwd=workdir,
        )
        self._buf = b""
        self._next_id = 1
        self._pending = {}
        self.notifications = []
        self._lock = threading.Lock()
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()
        threading.Thread(target=self._drain_stderr, daemon=True).start()

    def _drain_stderr(self):
        for line in self.proc.stderr:
            sys.stderr.write("  " + line.decode("utf-8", "replace"))

    def _read_loop(self):
        while True:
            chunk = self.proc.stdout.read1(65536) if hasattr(self.proc.stdout, "read1") \
                else self.proc.stdout.read(65536)
            if not chunk:
                return
            self._buf += chunk
            while True:
                sep = self._buf.find(b"\r\n\r\n")
                if sep == -1:
                    break
                header = self._buf[:sep].decode("ascii", "replace")
                clen = None
                for ln in header.split("\r\n"):
                    if ln.lower().startswith("content-length:"):
                        clen = int(ln.split(":", 1)[1].strip())
                if clen is None:
                    self._buf = self._buf[sep + 4:]
                    continue
                start = sep + 4
                if len(self._buf) < start + clen:
                    break
                body = self._buf[start:start + clen]
                self._buf = self._buf[start + clen:]
                msg = json.loads(body.decode("utf-8"))
                if msg.get("id") is None:
                    with self._lock:
                        self.notifications.append(msg)
                else:
                    ev = self._pending.get(msg["id"])
                    if ev:
                        ev[0] = msg
                        ev[1].set()

    def call(self, method, params=None, timeout=30):
        mid = self._next_id
        self._next_id += 1
        ev = [None, threading.Event()]
        self._pending[mid] = ev
        req = {"id": mid, "jsonrpc": "2.0", "method": method}
        if params is not None:
            req["params"] = params
        body = json.dumps(req).encode("utf-8")
        self.proc.stdin.write(b"Content-Length: %d\r\n\r\n%s" % (len(body), body))
        self.proc.stdin.flush()
        if not ev[1].wait(timeout):
            raise TimeoutError(method)
        resp = ev[0]
        if "error" in resp:
            raise RuntimeError(f"{method} -> {resp['error']}")
        return resp.get("result")

    def runtime_events(self):
        with self._lock:
            return [n for n in self.notifications if n.get("method") == "runtime.event"]

    def close(self):
        try:
            self.call("rpc.shutdown", timeout=3)
        except Exception:
            pass
        try:
            self.proc.wait(timeout=3)
        except Exception:
            self.proc.kill()


CHECKS = []


def check(name, cond, detail=""):
    CHECKS.append((name, bool(cond), detail))


def main():
    workdir = tempfile.mkdtemp(prefix="ecos_ll_dry_")
    ws_dir = os.path.join(workdir, "my_design")
    c = Client(workdir)
    try:
        hello = c.call("rpc.hello", {"version": 1})
        check("rpc.hello version==1", hello.get("version") == 1, json.dumps(hello))
        check("hello advertises flow.run_step",
              "flow.run_step" in (hello.get("capabilities") or []), json.dumps(hello))

        created = c.call("workspace.create", {
            "directory": ws_dir,
            "pdk": "ihp-sg13g2",
            "pdkRoot": "/home/montanares/git/IHP-Open-PDK",
            "rtlList": ["src/top.v"],
            "parameters": {
                "design": "top", "top_module": "top", "clock": "clk",
                "frequency_max": 100, "core_utilization": 45,
            },
        })
        check("create returns directory+workspaceId",
              created.get("directory") == os.path.abspath(ws_dir) and bool(created.get("workspaceId")),
              json.dumps(created))
        wid = created["workspaceId"]

        # (a) mirror on disk
        home = os.path.join(ws_dir, "home")
        for fname in ("flow.json", "parameters.json", "home.json", "pdk.json"):
            check(f"mirror wrote home/{fname}", os.path.isfile(os.path.join(home, fname)))
        flow_doc = json.load(open(os.path.join(home, "flow.json")))
        names = [s["name"] for s in flow_doc["steps"]]
        check("flow.json has 13 ECC steps", len(names) == 13 and names[0] == "Synth" and names[-1] == "Harden",
              ",".join(names))
        check("every step has name+tool",
              all(s.get("name") and s.get("tool") for s in flow_doc["steps"]))
        params_doc = json.load(open(os.path.join(home, "parameters.json")))
        check("parameters.json space-cased keys",
              params_doc.get("Top module") == "top" and params_doc.get("PDK") == "ihp-sg13g2"
              and params_doc.get("Frequency max [MHz]") == 100,
              json.dumps(params_doc))
        check("librelane/config.json generated",
              os.path.isfile(os.path.join(ws_dir, "librelane", "config.json")))

        # reopen path
        c.call("workspace.close", {"workspaceId": wid})
        reopened = c.call("workspace.open", {"directory": ws_dir})
        check("reopen returns a workspaceId", bool(reopened.get("workspaceId")), json.dumps(reopened))
        wid = reopened["workspaceId"]

        home_res = c.call("workspace.home", {"workspaceId": wid})
        check("workspace.home returns home.json path",
              str(home_res.get("path", "")).endswith(os.path.join("home", "home.json")),
              json.dumps(home_res))

        # (b) run one step: events + result + (c) flow.json state
        before = len(c.runtime_events())
        step_res = c.call("flow.run_step", {"workspaceId": wid, "step": "Synth", "rerun": False})
        check("run_step -> {state:Success, step:Synth}",
              step_res.get("state") == "Success" and step_res.get("step") == "Synth",
              json.dumps(step_res))
        evs = c.runtime_events()[before:]
        phases = [e["params"]["phase"] for e in evs]
        check("run_step emitted started", "started" in phases, ",".join(phases))
        check("run_step emitted subflow.stage", "subflow.stage" in phases, ",".join(phases))
        check("run_step emitted completed", "completed" in phases, ",".join(phases))
        check("events carry cmd=run_step + data.step=Synth",
              all(e["params"]["cmd"] == "run_step" for e in evs)
              and evs[0]["params"]["data"]["step"] == "Synth",
              json.dumps(evs[0]["params"]))
        sub = next((e for e in evs if e["params"]["phase"] == "subflow.stage"), None)
        check("subflow.stage carries subflow_step + peak_memory_mb",
              sub is not None and "subflow_step" in sub["params"]["data"]
              and "peak_memory_mb" in sub["params"]["data"],
              json.dumps(sub["params"]["data"]) if sub else "no subflow.stage")

        flow_doc = json.load(open(os.path.join(home, "flow.json")))
        synth = next(s for s in flow_doc["steps"] if s["name"] == "Synth")
        check("flow.json Synth advanced to Success", synth["state"] == "Success", json.dumps(synth))

        # full flow
        c.call("flow.run", {"workspaceId": wid, "rerun": True})
        flow_doc = json.load(open(os.path.join(home, "flow.json")))
        succeeded = sum(1 for s in flow_doc["steps"] if s["state"] == "Success")
        check("flow.run marked all 13 steps Success", succeeded == 13, f"{succeeded}/13")
    finally:
        c.close()

    fails = [x for x in CHECKS if not x[1]]
    for name, ok, detail in CHECKS:
        print(f"{'PASS' if ok else 'FAIL'}  {name}" + ("" if ok else f"  <- {detail}"))
    print(f"\n{len(CHECKS) - len(fails)}/{len(CHECKS)} checks passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
