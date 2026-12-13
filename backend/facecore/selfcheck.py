"""python -m facecore.selfcheck --device cpu|gpu

Builds a session for every face model on the requested device, prints the active providers,
detects and embeds a sample face, and times each model. Prints on success:

    PROVIDERS=<provider> SELFCHECK_OK

Exits with code 2 when --device gpu cannot run on CUDA (never a silent CPU fallback).
"""
from __future__ import annotations

import argparse
import statistics
import sys
import time

import numpy as np

from .align import norm_crop
from .detect import HAVE_INSIGHTFACE, SCRFDDetector, YuNetDetector, load_image
from .device import EXIT_DEVICE_ERROR, DeviceConfig, DeviceError
from .embed import Recognizer
from .models import model_path


def _time(fn, n: int) -> tuple[float, float]:
    fn()  # warm-up
    ts = []
    for _ in range(n):
        t = time.perf_counter()
        fn()
        ts.append((time.perf_counter() - t) * 1000)
    return statistics.median(ts), max(ts)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m facecore.selfcheck")
    ap.add_argument("--device", choices=["cpu", "gpu"], default="cpu")
    ap.add_argument("--openvino", action="store_true")
    ap.add_argument("--allow-cpu-fallback", action="store_true", help="testing only")
    ap.add_argument("--runs", type=int, default=10)
    ap.add_argument("--threads", type=int, default=0, help="intra-op threads (0 = ORT default)")
    args = ap.parse_args(argv)

    cfg = DeviceConfig(args.device, openvino=args.openvino,
                       allow_cpu_fallback=args.allow_cpu_fallback)
    threads = args.threads or None
    try:
        dets = {n: SCRFDDetector(n, cfg, 640, threads=threads) for n in ("det_10g", "det_2.5g", "det_500m")}
        recs = {n: Recognizer(n, cfg, threads=threads) for n in ("w600k_r50", "w600k_mbf")}
    except DeviceError as e:
        print(f"DEVICE_ERROR: {e}", file=sys.stderr)
        return EXIT_DEVICE_ERROR
    except FileNotFoundError as e:
        print(f"MODELS_MISSING: {e}", file=sys.stderr)
        return 1

    print(f"device={args.device} insightface={'yes' if HAVE_INSIGHTFACE else 'no (vendored)'}")
    providers = set()
    for name, prov in cfg.active_providers.items():
        print(f"  {name:10s} providers={prov}")
        providers.add(prov[0])

    try:
        img = load_image(model_path("sample_t1"))
        sample = "t1.jpg"
    except (FileNotFoundError, ValueError):
        rng = np.random.default_rng(0)
        img = rng.integers(0, 255, (720, 1280, 3), dtype=np.uint8)
        sample = "random noise (run `python -m facecore.models download sample_t1` for a real face)"
    print(f"sample image: {sample} {img.shape[1]}x{img.shape[0]}")

    d = dets["det_10g"].detect(img)
    print(f"det_10g found {len(d)} faces")
    if len(d):
        crops = [norm_crop(img, k) for k in d.kps]
    else:
        crops = [np.zeros((112, 112, 3), np.uint8)]
    for name, det in dets.items():
        med, worst = _time(lambda det=det: det.detect(img), args.runs)
        print(f"  {name:10s} detect 640px   median {med:7.2f} ms   max {worst:7.2f} ms")
    try:
        yn = YuNetDetector(cfg, 640)
        med, worst = _time(lambda: yn.detect(img), args.runs)
        print(f"  {'yunet':10s} detect 640px   median {med:7.2f} ms   max {worst:7.2f} ms (OpenCV DNN)")
    except Exception as e:  # pragma: no cover
        print(f"  yunet unavailable: {e}")
    for name, rec in recs.items():
        emb = rec.embed(crops[:1])
        assert emb.shape == (1, 512) and abs(float(np.linalg.norm(emb[0])) - 1.0) < 1e-3
        med, worst = _time(lambda rec=rec: rec.embed(crops[:1]), args.runs)
        print(f"  {name:10s} embed 1 face   median {med:7.2f} ms   max {worst:7.2f} ms")
        if len(crops) > 1:
            med, _ = _time(lambda rec=rec: rec.embed(crops), max(3, args.runs // 2))
            print(f"  {name:10s} embed {len(crops)} faces  median {med:7.2f} ms")
    if len(crops) > 1:
        e = recs["w600k_r50"].embed(crops)
        sims = e @ e.T
        off = sims[~np.eye(len(crops), dtype=bool)]
        print(f"  w600k_r50 different-people cosine: max {off.max():.3f} (should be well under 0.45)")

    if len(providers) != 1:
        print(f"MIXED_PROVIDERS={sorted(providers)}", file=sys.stderr)
        return EXIT_DEVICE_ERROR
    print(f"PROVIDERS={providers.pop()} SELFCHECK_OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
