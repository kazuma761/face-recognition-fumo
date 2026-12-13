"""Three enrollment photos of one simulated person (for the Playwright flows).

The photos are made from bench/clips/person<i>.jpg (written by bench/make_clip.py), so the
employee enrolled from them is the person who walks past the simulated cameras.
  python bench/e2e_faces.py --person 2 --out frontend/e2e/.fixtures
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]


def variants(img: np.ndarray) -> list[np.ndarray]:
    h, w = img.shape[:2]
    out = [img]
    # a little further away: padded with the border colour
    pad = int(0.12 * max(h, w))
    out.append(cv2.copyMakeBorder(img, pad, pad, pad, pad, cv2.BORDER_REPLICATE))
    # slightly turned in-plane and a bit brighter
    m = cv2.getRotationMatrix2D((w / 2, h / 2), 4, 1.0)
    rot = cv2.warpAffine(img, m, (w, h), borderMode=cv2.BORDER_REPLICATE)
    out.append(cv2.convertScaleAbs(rot, alpha=1.08, beta=8))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--person", type=int, default=2)
    ap.add_argument("--clips", default=str(ROOT / "bench" / "clips"))
    ap.add_argument("--out", default=str(ROOT / "frontend" / "e2e" / ".fixtures"))
    a = ap.parse_args()
    src = Path(a.clips) / f"person{a.person}.jpg"
    img = cv2.imread(str(src))
    if img is None:
        print(f"missing {src}: run python bench/make_clip.py first", file=sys.stderr)
        return 1
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for i, v in enumerate(variants(img), 1):
        cv2.imwrite(str(out / f"person{a.person}_{i}.jpg"), v, [cv2.IMWRITE_JPEG_QUALITY, 92])
    print(f"E2E_FACES_OK {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
