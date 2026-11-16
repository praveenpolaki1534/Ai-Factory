"""Run the preview gateway as a container next to a native development stack (08 §D3).

With the container sandbox-runner, a preview's service runs inside a sandbox container on an
internal network. Only another container can reach it, so the gateway has to be one: the runner
attaches it (``AIFP_PREVIEW_GATEWAY_CONTAINER``) to the preview's network.

    python deploy/scripts/dev_gateway.py up      # build the gateway and start the container
    python deploy/scripts/dev_gateway.py down    # remove it
    python deploy/scripts/dev_gateway.py status

``up`` reads the three values the gateway needs from the environment:
``AIFP_PREVIEW_VERIFY_KEYS`` (the public half of ``AIFP_PREVIEW_SIGNING_KEY``; both come from
``python -m aifp.preview.tokens``), ``AIFP_SANDBOX_RUNNER_HMAC_SECRET`` (the same value the
runner has) and, optionally, ``AIFP_SANDBOX_RUNNER_PORT`` (8100), ``AIFP_PREVIEW_GATEWAY_PORT``
(8200), ``AIFP_PREVIEW_DOMAIN`` and ``AIFP_APP_BASE_URL``.

It uses the Node sandbox image that is already built (``aifp/sbx-node22:latest``) with the
gateway's compiled output mounted read-only, so nothing is pulled from a registry. The runner
must listen where containers can reach it: start it with ``--host 0.0.0.0`` and set
``AIFP_PREVIEW_GATEWAY_CONTAINER=aifp-preview-gateway`` and the same HMAC secret on it.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

GATEWAY = Path(__file__).resolve().parents[2] / "preview-gateway"
NAME = "aifp-preview-gateway"
IMAGE = "aifp/sbx-node22:latest"


def docker(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=check)  # noqa: S603, S607


def up() -> int:
    missing = [
        key
        for key in ("AIFP_PREVIEW_VERIFY_KEYS", "AIFP_SANDBOX_RUNNER_HMAC_SECRET")
        if not os.environ.get(key)
    ]
    if missing:
        sys.stderr.write(f"set {' and '.join(missing)} first (see this file's docstring)\n")
        return 2
    npm = shutil.which("npm")
    if npm is None or not (GATEWAY / "node_modules").is_dir():
        sys.stderr.write("run `npm ci` in platform/preview-gateway first\n")
        return 2
    subprocess.run([npm, "run", "build"], cwd=str(GATEWAY), check=True)  # noqa: S603
    docker("rm", "-f", NAME, check=False)
    port = os.environ.get("AIFP_PREVIEW_GATEWAY_PORT", "8200")
    runner_port = os.environ.get("AIFP_SANDBOX_RUNNER_PORT", "8100")
    env = {
        "AIFP_ENV": "local",
        "AIFP_PREVIEW_GATEWAY_PORT": "8200",
        "AIFP_PREVIEW_DOMAIN": os.environ.get("AIFP_PREVIEW_DOMAIN", f"preview.localhost:{port}"),
        "AIFP_APP_BASE_URL": os.environ.get("AIFP_APP_BASE_URL", "http://localhost:5173"),
        "AIFP_SANDBOX_RUNNER_ROUTES_URL": (
            f"http://host.docker.internal:{runner_port}/internal/routes"
        ),
        "AIFP_SANDBOX_RUNNER_HMAC_SECRET": os.environ["AIFP_SANDBOX_RUNNER_HMAC_SECRET"],
        "AIFP_PREVIEW_VERIFY_KEYS": os.environ["AIFP_PREVIEW_VERIFY_KEYS"],
    }
    args = ["run", "-d", "--name", NAME, "--restart", "unless-stopped"]
    args += ["-p", f"127.0.0.1:{port}:8200", "--add-host", "host.docker.internal:host-gateway"]
    for source in ("dist", "node_modules", "package.json"):
        args += ["-v", f"{GATEWAY / source}:/app/{source}:ro"]
    for key, value in env.items():
        args += ["-e", f"{key}={value}"]
    args += ["-w", "/app", "--user", "10001:10001", "--entrypoint", "node", IMAGE, "dist/main.js"]
    done = docker(*args, check=False)
    if done.returncode != 0:
        sys.stderr.write(done.stderr)
        return 1
    sys.stdout.write(
        f"{NAME} is listening on http://127.0.0.1:{port} ({env['AIFP_PREVIEW_DOMAIN']})\n"
    )
    return 0


def main(argv: list[str]) -> int:
    command = argv[1] if len(argv) > 1 else "status"
    if command == "up":
        return up()
    if command == "down":
        docker("rm", "-f", NAME, check=False)
        return 0
    if command == "status":
        done = docker(
            "ps", "-a", "--filter", f"name=^{NAME}$", "--format", "{{.Names}} {{.Status}}"
        )
        sys.stdout.write(done.stdout or f"{NAME} is not running\n")
        return 0
    sys.stderr.write("usage: dev_gateway.py up|down|status\n")
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
