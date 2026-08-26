#!/usr/bin/env python3
"""R4 conformance stub: a clean-room LibreLane-shaped sidecar that speaks the
exact ECC wire protocol the ECOS GUI client expects (Content-Length framed
JSON-RPC 2.0 over stdio). Proves the ~14-method contract is satisfiable without
any ECC code. Logs to stderr; only framed JSON-RPC on stdout.
"""
import sys, json, os

def log(*a):
    print("[stub]", *a, file=sys.stderr, flush=True)

def send(obj):
    body = json.dumps(obj).encode("utf-8")
    frame = b"Content-Length: %d\r\n\r\n%s" % (len(body), body)
    sys.stdout.buffer.write(frame)
    sys.stdout.buffer.flush()

def notify(method, params):
    send({"jsonrpc": "2.0", "method": method, "params": params})

def result(id_, res):
    send({"jsonrpc": "2.0", "id": id_, "result": res})

def error(id_, code, message):
    send({"jsonrpc": "2.0", "id": id_, "error": {"code": code, "message": message}})

def runtime_event(cmd, phase, step, directory, state=None):
    data = {"step": step, "directory": directory}
    if state is not None:
        data["state"] = state
    notify("runtime.event", {"type": "event", "cmd": cmd, "phase": phase,
                             "data": data, "message": [f"{step} {phase}"]})

def handle(req):
    m = req.get("method")
    p = req.get("params") or {}
    id_ = req.get("id")
    log(f"recv {m} id={id_}")
    if m == "rpc.hello":
        return result(id_, {"version": 1, "capabilities": ["flow.run", "flow.run_step"],
                            "libreLaneVersion": "stub-0"})
    if m == "rpc.ping":
        return result(id_, {"ok": True})
    if m == "workspace.create":
        d = p.get("directory")
        # a real sidecar writes home/*.json here; the stub just proves the RPC
        return result(id_, {"directory": d, "workspaceId": "ws-1"})
    if m == "workspace.open":
        return result(id_, {"directory": p.get("directory"), "workspaceId": "ws-1"})
    if m == "workspace.close":
        return result(id_, {"ok": True})
    if m == "workspace.home":
        d = p.get("directory") or p.get("workspaceId") or ""
        return result(id_, {"path": os.path.join(str(d), "home", "home.json")})
    if m == "workspace.info":
        return result(id_, {"id": p.get("id", "subflow"), "info": {}, "step": p.get("step", "")})
    if m == "flow.run_step":
        step = p.get("step", "Synth")
        d = p.get("workspaceId", "")
        runtime_event("run_step", "started", step, d, state="Ongoing")
        runtime_event("run_step", "completed", step, d, state="Success")
        return result(id_, {"state": "Success", "step": step})
    if m == "flow.run":
        runtime_event("rtl2gds", "started", "Synth", p.get("workspaceId", ""), state="Ongoing")
        runtime_event("rtl2gds", "completed", "Harden", p.get("workspaceId", ""), state="Success")
        return result(id_, {"rerun": bool(p.get("rerun", False))})
    if m == "rpc.shutdown":
        result(id_, {"ok": True})
        log("shutdown ack, exiting")
        sys.exit(0)
    return error(id_, -32601, f"method not found: {m}")

def main():
    buf = b""
    stdin = sys.stdin.buffer
    while True:
        chunk = stdin.read1(65536) if hasattr(stdin, "read1") else stdin.read(65536)
        if not chunk:
            break
        buf += chunk
        while True:
            sep = buf.find(b"\r\n\r\n")
            if sep == -1:
                break
            header = buf[:sep].decode("ascii", "replace")
            clen = None
            for line in header.split("\r\n"):
                if line.lower().startswith("content-length:"):
                    clen = int(line.split(":", 1)[1].strip())
            if clen is None:
                buf = buf[sep + 4:]
                continue
            start = sep + 4
            if len(buf) < start + clen:
                break
            body = buf[start:start + clen]
            buf = buf[start + clen:]
            try:
                req = json.loads(body.decode("utf-8"))
            except Exception as e:
                log("bad json:", e)
                continue
            handle(req)

if __name__ == "__main__":
    main()
