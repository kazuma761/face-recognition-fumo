"""python -m engine --device cpu|gpu [--profile path] [--openvino] [--allow-cpu-fallback]

The device is chosen at start (or ENGINE_DEVICE) and never mixed: when --device gpu cannot run on
the GPU the engine exits with code 2 instead of falling back to the CPU (unless
--allow-cpu-fallback, which is for testing only)."""
from __future__ import annotations

import argparse
import multiprocessing as mp
import os
import sys


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="engine")
    ap.add_argument("--device", choices=["cpu", "gpu"], default=os.environ.get("ENGINE_DEVICE", "cpu"))
    ap.add_argument("--profile", help="profile YAML (default engine/profiles/<device>.yaml)")
    ap.add_argument("--openvino", action="store_true", help="CPU: OpenVINO execution provider (experiment)")
    ap.add_argument("--allow-cpu-fallback", action="store_true", help="testing only")
    a = ap.parse_args(argv)

    from app.security import setup_logging

    setup_logging()
    if a.device == "gpu":
        from facecore.device import preload_cuda

        preload_cuda()
    from .supervisor import Supervisor, load_profile

    profile = load_profile(a.device, a.profile)
    if profile.get("device") != a.device:
        print(f"profile {profile['_file']} is for device {profile.get('device')}, not {a.device}", file=sys.stderr)
        return 1
    return Supervisor(a.device, profile, a.openvino, a.allow_cpu_fallback).run()


if __name__ == "__main__":
    mp.freeze_support()
    sys.exit(main())
