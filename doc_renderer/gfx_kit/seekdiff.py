"""Diff the frames seekcheck.cjs wrote: each sequential seek against the fresh-load still at the same t.

Prints mean / max absolute difference (0-255, full resolution, RGB) and the share of pixels off by more than 24,
worst first. Exits 1 when any frame's mean difference is above --max-mad (default 0.5; grain alone measures < 0.1).
usage (repo root): python doc_renderer/gfx_kit/seekdiff.py <dir> [--max-mad 0.5]
"""
import argparse
import pathlib
import re
import sys

import numpy as np
from PIL import Image


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("dir")
    ap.add_argument("--max-mad", type=float, default=0.5)
    a = ap.parse_args()
    d = pathlib.Path(a.dir)
    rows = []
    for f in sorted(d.glob("seq_*.png")):
        t = re.match(r"seq_\d+_(.+)\.png", f.name).group(1)
        x = np.asarray(Image.open(f).convert("RGB"), dtype=np.int16)
        y = np.asarray(Image.open(d / f"fresh_{t}.png").convert("RGB"), dtype=np.int16)
        df = np.abs(x - y)
        rows.append((float(df.mean()), int(df.max()), float((df.max(-1) > 24).mean()), f.name, t))
    if not rows:
        print(f"no seq_*.png in {d}")
        return 1
    for mad, mx, off, name, t in sorted(rows, reverse=True):
        print(f"{name:24s} t={t:8s} MAD {mad:7.3f}  max {mx:3d}  >24 {off:.4%}")
    bad = [r for r in rows if r[0] > a.max_mad]
    print(f"{len(bad)} of {len(rows)} frames above MAD {a.max_mad}" + (" -> state leaks across seeks" if bad else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
