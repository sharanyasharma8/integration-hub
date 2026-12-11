"""Run API and RQ worker together on a single Render Free web instance.

Render Free does not offer a free background-worker service. This supervisor
keeps the demo API and its existing Python/RQ delivery worker in one web
container. Both processes stop together when Render spins the instance down.
"""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
import threading
import time

logger = logging.getLogger("integrationhub.free_tier")


def _run_migrations() -> None:
    """Apply the ordered schema migrations before either process starts."""
    env = os.environ.copy()
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "0004_payload_body_v1"],
        check=True,
        env=env,
    )
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        check=True,
        env=env,
    )


def main() -> int:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    _run_migrations()

    stop_requested = threading.Event()

    def request_stop(signum: int, _frame: object) -> None:
        logger.info("Received shutdown signal", extra={"signal": signum})
        stop_requested.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)

    env = os.environ.copy()
    port = os.getenv("PORT", "10000")
    processes: dict[str, subprocess.Popen[bytes]] = {}

    try:
        processes["worker"] = subprocess.Popen(
            [sys.executable, "-m", "app.workers.worker"],
            env=env,
        )
        processes["api"] = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "0.0.0.0",
                "--port",
                port,
                "--proxy-headers",
                "--forwarded-allow-ips",
                "*",
            ],
            env=env,
        )

        while not stop_requested.wait(1):
            for name, process in processes.items():
                return_code = process.poll()
                if return_code is not None:
                    logger.error(
                        "A supervised process exited; stopping the demo service",
                        extra={"process": name, "return_code": return_code},
                    )
                    return return_code or 1
        return 0
    finally:
        for process in processes.values():
            if process.poll() is None:
                process.terminate()

        deadline = time.monotonic() + 20
        for process in processes.values():
            if process.poll() is None:
                remaining = max(0.0, deadline - time.monotonic())
                try:
                    process.wait(timeout=remaining)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


if __name__ == "__main__":
    raise SystemExit(main())
