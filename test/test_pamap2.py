#!/usr/bin/env python3
"""Smoke test for the PAMAP2 evaluation path; skips when the dataset is absent.

Point PAMAP2_DIR at an extract of UCI 231 and it checks, on real 100 Hz wrist
data, that:

  * the parser reads the wrist IMU and normalises m/s^2 to g,
  * walking yields a cadence in a wide physiological band and running yields more,
  * labelled non-walking activity yields far fewer steps per minute,
  * a 100 Hz recording is not double-counted (the regression PAMAP2 itself caught:
    without the impact smoothing, walking came out at 42 spm).
"""

import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import steps as stepmod      # noqa: E402
import fuse as fusemod       # noqa: E402
import pamap2                # noqa: E402
from eval_pamap2 import align, counts_for_segment   # noqa: E402

SUBJECTS = 3


def protocol_dir():
    base = os.environ.get("PAMAP2_DIR", "")
    if not base:
        return None
    for root, _dirs, files in os.walk(base):
        if any(f.startswith("subject") and f.endswith(".dat") for f in files):
            return root
    return None


def main():
    d = protocol_dir()
    if not d:
        print("SKIP: set PAMAP2_DIR to an extract of UCI 231 (PAMAP2_Dataset/Protocol)")
        return 0

    cfg = stepmod.load_config(os.path.join(ROOT, "whoop_steps.toml"))
    gcfg = fusemod.load_gyro_config(os.path.join(ROOT, "whoop_steps.toml"))
    files = sorted(f for f in os.listdir(d) if f.startswith("subject") and f.endswith(".dat"))
    if not files:
        print("SKIP: no subject*.dat in %s" % d)
        return 0

    still, walk, run = [], [], []
    for fn in files[:SUBJECTS]:
        for s in pamap2.segments(os.path.join(d, fn)):
            t, ax, ay, az, gx, gy, gz = pamap2.series(s)
            al = align(t, ax, ay, az, t, gx, gy, gz, 100.0)
            if not al:
                continue
            grid, X, Y, Z, GX, GY, GZ = al
            c = counts_for_segment(grid, X, Y, Z, GX, GY, GZ, cfg, gcfg, 100.0)
            spm = c["accel"] / ((grid[-1] - grid[0]) / 60.0)
            if s["act"] == 4:
                walk.append(spm)
            elif s["act"] == 5:
                run.append(spm)
            elif s["act"] in pamap2.NO_STEPS:
                still.append(spm)

    if not walk:
        print("SKIP: no walking segment in the first %d subjects" % SUBJECTS)
        return 0

    w = statistics.median(walk)
    r = statistics.median(run) if run else 0.0
    s = statistics.median(still) if still else 0.0
    print("walking %.1f spm, running %.1f spm, non-walking %.1f spm" % (w, r, s))

    ok = True
    if not (55 <= w <= 140):
        print("FAIL: walking %.1f outside 55-140 spm" % w)
        ok = False
    if r and r <= w:
        print("FAIL: running %.1f not faster than walking %.1f" % (r, w))
        ok = False
    if s > w / 3:
        print("FAIL: non-walking %.1f not clearly below walking %.1f" % (s, w))
        ok = False
    print("PASS" if ok else "FAILURES")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
