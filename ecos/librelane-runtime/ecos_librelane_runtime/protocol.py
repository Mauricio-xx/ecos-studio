"""Content-Length framed JSON-RPC 2.0 over stdio.

Mirrors the exact wire contract the ECOS client speaks
(apps/desktop-electron/electron/services/eccRpc/{transport,jsonRpcClient}.ts):
each message is `Content-Length: N\r\n\r\n<utf8 json>`; requests carry an id,
notifications do not. stdout carries ONLY framed JSON-RPC; all logging goes to stderr.
"""
from __future__ import annotations

import json
import sys
from typing import Any, Callable, Dict, Optional

# JSON-RPC error codes used here (subset of the spec).
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603


class RpcError(Exception):
    """Raise from a handler to return a JSON-RPC error to the client."""

    def __init__(self, code: int, message: str, data: Any = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


def log(*args: Any) -> None:
    print("[librelane-runtime]", *args, file=sys.stderr, flush=True)


class JsonRpcStdioServer:
    """Single-threaded request/notification loop. Handlers may block (flow.run*
    uses timeoutMs:0 on the client), and may emit notifications meanwhile."""

    def __init__(self, handler: Callable[[str, Dict[str, Any]], Any]):
        self._handler = handler
        self._out = sys.stdout.buffer

    # --- outbound ---------------------------------------------------------
    def _send(self, obj: Dict[str, Any]) -> None:
        body = json.dumps(obj).encode("utf-8")
        self._out.write(b"Content-Length: %d\r\n\r\n%s" % (len(body), body))
        self._out.flush()

    def notify(self, method: str, params: Dict[str, Any]) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def _result(self, id_: Any, result: Any) -> None:
        self._send({"jsonrpc": "2.0", "id": id_, "result": result})

    def _error(self, id_: Any, code: int, message: str, data: Any = None) -> None:
        err: Dict[str, Any] = {"code": code, "message": message}
        if data is not None:
            err["data"] = data
        self._send({"jsonrpc": "2.0", "id": id_, "error": err})

    # --- inbound ----------------------------------------------------------
    def _dispatch(self, req: Dict[str, Any]) -> None:
        id_ = req.get("id")
        method = req.get("method")
        params = req.get("params") or {}
        if not isinstance(method, str):
            if id_ is not None:
                self._error(id_, INVALID_REQUEST, "missing method")
            return
        if not isinstance(params, dict):
            params = {}
        try:
            result = self._handler(method, params)
        except RpcError as exc:
            log(f"error {method}: {exc.code} {exc.message}")
            if id_ is not None:
                self._error(id_, exc.code, exc.message, exc.data)
            return
        except Exception as exc:  # noqa: BLE001 - report any handler crash as an error
            log(f"crash {method}: {type(exc).__name__}: {exc}")
            if id_ is not None:
                self._error(id_, INTERNAL_ERROR, f"{type(exc).__name__}: {exc}")
            return
        if id_ is not None:  # notifications (no id) get no response
            self._result(id_, result)

    def serve_forever(self) -> None:
        buf = b""
        stdin = sys.stdin.buffer
        while True:
            chunk = stdin.read1(65536) if hasattr(stdin, "read1") else stdin.read(65536)
            if not chunk:
                break
            buf += chunk
            buf = self._drain(buf)

    def _drain(self, buf: bytes) -> bytes:
        while True:
            sep = buf.find(b"\r\n\r\n")
            if sep == -1:
                return buf
            header = buf[:sep].decode("ascii", "replace")
            clen: Optional[int] = None
            for line in header.split("\r\n"):
                if line.lower().startswith("content-length:"):
                    try:
                        clen = int(line.split(":", 1)[1].strip())
                    except ValueError:
                        clen = None
            if clen is None:  # malformed header: skip past it and resync
                buf = buf[sep + 4:]
                continue
            start = sep + 4
            if len(buf) < start + clen:
                return buf  # wait for the rest of the body
            body = buf[start:start + clen]
            buf = buf[start + clen:]
            try:
                req = json.loads(body.decode("utf-8"))
            except Exception as exc:  # noqa: BLE001
                log("bad json:", exc)
                continue
            if isinstance(req, dict):
                self._dispatch(req)
