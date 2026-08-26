"""CLI entrypoint. Mirrors the ECC sidecar invocation: `rpc serve --stdio`.

Launched by the Electron LibreLane launch resolver as
`<python> -m ecos_librelane_runtime rpc serve --stdio`.
"""
from __future__ import annotations

import argparse
import sys

from .server import main as serve_main


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="ecos_librelane_runtime")
    sub = parser.add_subparsers(dest="group", required=True)
    rpc = sub.add_parser("rpc", help="JSON-RPC sidecar")
    rpc_sub = rpc.add_subparsers(dest="rpc_command", required=True)
    serve = rpc_sub.add_parser("serve", help="serve JSON-RPC over stdio")
    serve.add_argument("--stdio", action="store_true", help="frame over stdin/stdout")
    # Accept and ignore the ECC default extra flag so a shared launcher stays compatible.
    serve.add_argument("--persistent-db", action="store_true", help=argparse.SUPPRESS)

    args = parser.parse_args(argv)
    if args.group == "rpc" and args.rpc_command == "serve":
        return serve_main()
    parser.error("unsupported command")
    return 2


if __name__ == "__main__":
    sys.exit(main())
