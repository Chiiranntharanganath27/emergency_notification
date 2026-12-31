#!/usr/bin/env python3
"""One-command Mininet demo: launch OS-Ken, run the demo, and clean up."""
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main():
    if os.geteuid() != 0:
        raise SystemExit("Run with sudo: sudo -E env \"PATH=$PATH\" python3 scripts/one_command_demo.py")
    osken = shutil.which("osken-manager")
    if not osken:
        raise SystemExit("osken-manager not found. Activate the Python environment before running with sudo.")
    env = dict(os.environ, PYTHONPATH=str(ROOT))
    subprocess.run(["mn", "-c"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    controller_log = open(ROOT / "logs_one_command_controller.txt", "w", encoding="utf-8")
    controller = subprocess.Popen(
        [osken, "src/controller.py"], cwd=ROOT, env=env,
        stdout=controller_log, stderr=subprocess.STDOUT,
    )
    try:
        deadline = time.monotonic() + 15
        ready = False
        while time.monotonic() < deadline:
            if controller.poll() is not None:
                raise RuntimeError("OS-Ken exited early; inspect logs_one_command_controller.txt")
            try:
                with socket.create_connection(("127.0.0.1", 6653), timeout=0.3):
                    ready = True
                    break
            except OSError:
                time.sleep(0.25)
        if not ready:
            raise RuntimeError("Controller did not open TCP port 6653 within 15 seconds.")
        subprocess.run([sys.executable, "scripts/auto_demo.py"], cwd=ROOT, env=env, check=True)
    finally:
        controller.terminate()
        try:
            controller.wait(timeout=5)
        except subprocess.TimeoutExpired:
            controller.kill()
            controller.wait()
        controller_log.close()
        subprocess.run(["mn", "-c"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    main()
