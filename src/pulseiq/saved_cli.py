"""Explicit optional saved-host entry point; does not start the temporary app."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence

from .production_config import ProductionConfigurationError, load_saved_host_config


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PulseIQ optional saved workspace host")
    parser.add_argument("command", choices=("check-config", "serve"))
    parser.add_argument("--port", type=int, default=8502)
    options = parser.parse_args(arguments)
    if not 1024 <= options.port <= 65535:
        parser.error("Port must be between 1024 and 65535.")
    try:
        config = load_saved_host_config(os.environ)
    except ProductionConfigurationError as error:
        print(str(error), file=sys.stderr)
        return 1
    if options.command == "check-config":
        print("Saved-host configuration is structurally valid; services and pilot acceptance are not verified.")
        return 0
    import uvicorn

    from .saved_host import create_saved_application

    # HTTPS terminates at an explicitly configured local reverse proxy. Never
    # trust forwarded addresses by default or log callback codes/query strings.
    uvicorn.run(
        create_saved_application(config),
        host="127.0.0.1",
        port=options.port,
        lifespan="on",
        access_log=False,
        proxy_headers=False,
        server_header=False,
        limit_concurrency=64,
        timeout_keep_alive=5,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
