"""Face model registry and downloader.

Models live in FACE_MODELS_DIR (default ``~/.insightface/models``), in InsightFace's own pack
layout, so an existing InsightFace install on a box is reused as is::

    <root>/buffalo_l/det_10g.onnx      SCRFD 10G detector (accurate; enrollment, GPU engine)
    <root>/buffalo_l/w600k_r50.onnx    ArcFace ResNet-50 (WebFace600K) recogniser
    <root>/buffalo_m/det_2.5g.onnx     SCRFD 2.5G detector (CPU high-res re-detect)
    <root>/buffalo_sc/det_500m.onnx    SCRFD 500M detector (CPU engine)
    <root>/buffalo_sc/w600k_mbf.onnx   ArcFace MobileFaceNet recogniser
    <root>/yunet/face_detection_yunet_2023mar.onnx   YuNet (alternative CPU detector)

On a new machine (e.g. the RTX 4080 SUPER box) run::

    python -m facecore.models download        # fetches only what is missing
    python -m facecore.models verify          # sha256 against the manifest written at download

Only the standard library is used here, so it also works before the venv is complete:
``python backend/facecore/models.py download``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

INSIGHTFACE_RELEASE = "https://github.com/deepinsight/insightface/releases/download/v0.7/{pack}.zip"
YUNET_URL = (
    "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/"
    "face_detection_yunet_2023mar.onnx"
)
SAMPLE_URL = ("https://raw.githubusercontent.com/deepinsight/insightface/master/python-package/"
              "insightface/data/images/t1.jpg")
MANIFEST = "faceattend-manifest.json"


@dataclass(frozen=True)
class ModelSpec:
    name: str
    kind: str  # "detector" | "recognizer" | "asset"
    pack: str
    filename: str
    url: str
    is_zip: bool = True


def _pack(name: str, kind: str, pack: str, filename: str) -> ModelSpec:
    return ModelSpec(name, kind, pack, filename, INSIGHTFACE_RELEASE.format(pack=pack), True)


MODELS: dict[str, ModelSpec] = {
    "det_10g": _pack("det_10g", "detector", "buffalo_l", "det_10g.onnx"),
    "w600k_r50": _pack("w600k_r50", "recognizer", "buffalo_l", "w600k_r50.onnx"),
    "det_2.5g": _pack("det_2.5g", "detector", "buffalo_m", "det_2.5g.onnx"),
    "det_500m": _pack("det_500m", "detector", "buffalo_sc", "det_500m.onnx"),
    "w600k_mbf": _pack("w600k_mbf", "recognizer", "buffalo_sc", "w600k_mbf.onnx"),
    "yunet": ModelSpec(
        "yunet", "detector", "yunet", "face_detection_yunet_2023mar.onnx", YUNET_URL, False
    ),
    # Sample group photo shipped with insightface; used by `python -m facecore.selfcheck`.
    "sample_t1": ModelSpec("sample_t1", "asset", "samples", "t1.jpg", SAMPLE_URL, False),
}

RECOGNIZERS = [n for n, s in MODELS.items() if s.kind == "recognizer"]
DETECTORS = [n for n, s in MODELS.items() if s.kind == "detector"]


def models_root() -> Path:
    env = os.environ.get("FACE_MODELS_DIR")
    return Path(env).expanduser() if env else Path.home() / ".insightface" / "models"


def model_path(name: str, *, must_exist: bool = True) -> Path:
    if name not in MODELS:
        raise KeyError(f"unknown model {name!r}; known: {', '.join(MODELS)}")
    spec = MODELS[name]
    p = models_root() / spec.pack / spec.filename
    if must_exist and not p.is_file():
        raise FileNotFoundError(
            f"model {name} not found at {p}. Run: python -m facecore.models download {name}"
        )
    return p


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _fetch(url: str, dest: Path) -> None:
    print(f"  downloading {url}", flush=True)
    req = urllib.request.Request(url, headers={"User-Agent": "faceattend-model-fetcher"})
    with urllib.request.urlopen(req, timeout=60) as r, open(dest, "wb") as out:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        last = -1
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            out.write(chunk)
            done += len(chunk)
            if total:
                pct = done * 100 // total
                if pct // 10 != last:
                    last = pct // 10
                    print(f"    {pct:3d}%  {done / 1e6:7.1f} / {total / 1e6:.1f} MB", flush=True)


def _load_manifest(root: Path) -> dict:
    p = root / MANIFEST
    if p.is_file():
        try:
            return json.loads(p.read_text())
        except json.JSONDecodeError:
            return {}
    return {}


def _save_manifest(root: Path, manifest: dict) -> None:
    (root / MANIFEST).write_text(json.dumps(manifest, indent=2, sort_keys=True))


def download(names: list[str] | None = None, force: bool = False) -> list[Path]:
    root = models_root()
    root.mkdir(parents=True, exist_ok=True)
    wanted = [MODELS[n] for n in (names or list(MODELS))]
    missing = [s for s in wanted if force or not (root / s.pack / s.filename).is_file()]
    manifest = _load_manifest(root)
    if not missing:
        print(f"all {len(wanted)} models present in {root}")
        return [root / s.pack / s.filename for s in wanted]

    by_url: dict[str, list[ModelSpec]] = {}
    for s in missing:
        by_url.setdefault(s.url, []).append(s)

    for url, specs in by_url.items():
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td) / "download.bin"
            _fetch(url, tmp)
            for s in specs:
                target = root / s.pack / s.filename
                target.parent.mkdir(parents=True, exist_ok=True)
                part = target.with_suffix(target.suffix + ".part")
                if s.is_zip:
                    with zipfile.ZipFile(tmp) as zf:
                        member = next(
                            (m for m in zf.namelist() if m.rsplit("/", 1)[-1] == s.filename), None
                        )
                        if member is None:
                            raise RuntimeError(f"{s.filename} not found inside {url}")
                        with zf.open(member) as src, open(part, "wb") as dst:
                            shutil.copyfileobj(src, dst)
                else:
                    shutil.copyfile(tmp, part)
                os.replace(part, target)
                manifest[f"{s.pack}/{s.filename}"] = {
                    "sha256": _sha256(target),
                    "bytes": target.stat().st_size,
                    "source": url,
                }
                print(f"  saved {target} ({target.stat().st_size / 1e6:.1f} MB)", flush=True)
    _save_manifest(root, manifest)
    return [root / s.pack / s.filename for s in wanted]


def verify(names: list[str] | None = None) -> bool:
    root = models_root()
    manifest = _load_manifest(root)
    ok = True
    for n in names or list(MODELS):
        s = MODELS[n]
        key = f"{s.pack}/{s.filename}"
        p = root / key
        if not p.is_file():
            print(f"MISSING  {n:10s} {p}")
            ok = False
            continue
        want = manifest.get(key, {}).get("sha256")
        got = _sha256(p)
        if want and want != got:
            print(f"BAD      {n:10s} {p} sha256 {got[:12]} != manifest {want[:12]}")
            ok = False
        else:
            print(f"OK       {n:10s} {p} {p.stat().st_size / 1e6:6.1f} MB sha256 {got[:12]}")
    return ok


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m facecore.models", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("download", help="download missing models")
    d.add_argument("names", nargs="*", help=f"subset of: {', '.join(MODELS)}")
    d.add_argument("--force", action="store_true")
    v = sub.add_parser("verify", help="check files against the manifest")
    v.add_argument("names", nargs="*")
    sub.add_parser("path", help="print the models root")
    args = ap.parse_args(argv)
    if args.cmd == "download":
        download(args.names or None, force=args.force)
        return 0 if verify(args.names or None) else 1
    if args.cmd == "verify":
        return 0 if verify(args.names or None) else 1
    print(models_root())
    return 0


if __name__ == "__main__":
    sys.exit(main())
