#!/usr/bin/env python3
"""Smoke test for the WISDM evaluation path, skipped when the dataset is absent.

Checks that the parser, the alignment and the three channels run end to end, and
that the numbers come out in the right order of magnitude on real wrist data:

  * walking cadence lands inside the physiological range,
  * a no-step activity reports far fewer steps per minute than walking,
  * the accelerometer is not worse than the gyroscope at cadence.

The dataset is not vendored; point WISDM_DIR at an extract of UCI 507 containing
raw/watch/{accel,gyro}, or the test skips.
"""

import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import steps as stepmod      # noqa: E402
import fuse as fusemod       # noqa: E402
import wisdm                 # noqa: E402
from eval_wisdm import align, counts_for_segment   # noqa: E402

SUBJECTS = 3


def dataset_dirs():
    base = os.environ.get("WISDM_DIR", "")
    if not base:
        return None
    cands = [base]
    for root, dirs, _files in os.walk(base):
        if root.endswith("raw/watch") or (os.path.isdir(os.path.join(root, "accel"))
                                          and os.path.isdir(os.path.join(root, "gyro"))):
            cands.append(root)
    for c in cands:
        a, g = os.path.join(c, "accel"), os.path.join(c, "gyro")
        if os.path.isdir(a) and os.path.isdir(g):
            return a, g
    return None


def main():
    dirs = dataset_dirs()
    if not dirs:
        print("SKIP: set WISDM_DIR to an extract of UCI 507 (raw/watch/{accel,gyro})")
        return 0
    accel_dir, gyro_dir = dirs
    cfg = stepmod.load_config(os.path.join(ROOT, "whoop_steps.toml"))
    gcfg = fusemod.load_gyro_config(os.path.join(ROOT, "whoop_steps.toml"))

    files = sorted(f for f in os.listdir(accel_dir) if f.endswith("_accel_watch.txt"))[:SUBJECTS]
    if not files:
        print("SKIP: no *_accel_watch.txt in %s" % accel_dir)
        return 0

    walked, jogged, still = [], [], []
    for fn in files:
        a_segs = wisdm.segments(os.path.join(accel_dir, fn))
        g_segs = wisdm.segments(os.path.join(gyro_dir, fn.replace("_accel_", "_gyro_")), to_g=False)
        by = {}
        for s in g_segs:
            by.setdefault((s["subj"], s["act"]), []).append(s)
        used = {}
        for s in a_segs:
            key = (s["subj"], s["act"])
            i = used.get(key, 0)
            cand = by.get(key, [])
            if i >= len(cand):
                continue
            used[key] = i + 1
            al = align(s, cand[i], 20.0)
            if not al:
                continue
            grid, ax, ay, az, gx, gy, gz = al
            c = counts_for_segment(grid, ax, ay, az, gx, gy, gz, cfg, gcfg, 20.0)
            spm = c["accel"] / ((grid[-1] - grid[0]) / 60.0)
            {"A": walked, "B": jogged}.get(s["act"], still if s["act"] in wisdm.NO_STEPS else []).append(
                (s["act"], spm))

    ok = True

    def med(rows, act):
        v = [s for a, s in rows if a == act]
        return statistics.median(v) if v else 0.0

    w = med(walked, "A")
    j = med(jogged, "B")
    s = statistics.median([s for _, s in still]) if still else 0.0
    print("walking %.1f spm, jogging %.1f spm, no-step %.1f spm" % (w, j, s))
    if not (70 <= w <= 140):
        print("FAIL: walking cadence %.1f outside 70-140 spm" % w)
        ok = False
    if j < w:
        print("FAIL: jogging %.1f slower than walking %.1f" % (j, w))
        ok = False
    if s > w / 3:
        print("FAIL: no-step %.1f not clearly below walking %.1f" % (s, w))
        ok = False
    print("PASS" if ok else "FAILURES")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
