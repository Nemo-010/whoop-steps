#!/usr/bin/env python3
"""Streaming counter vs batch counter on real wrist data, segment by segment.

The streaming counter uses trailing windows (it has to: it cannot see the future),
the batch counter uses centred ones. This measures what that costs on WISDM 2.0
watch data, where the activity labels give a sense of which way an error goes.

    WISDM_DIR=wisdm-dataset python3 test/test_stream_vs_batch.py
"""

import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import steps as stepmod      # noqa: E402
import stream as streammod   # noqa: E402
import wisdm                 # noqa: E402
from eval_wisdm import align  # noqa: E402

SUBJECTS = 8


def dataset_dirs():
    base = os.environ.get("WISDM_DIR", "")
    if not base:
        return None
    for root, _dirs, files in os.walk(base):
        if os.path.isdir(os.path.join(root, "accel")):
            return os.path.join(root, "accel"), os.path.join(root, "gyro")
    return None


def main():
    dirs = dataset_dirs()
    if not dirs:
        print("SKIP: set WISDM_DIR to an extract of UCI 507 (accel/ and gyro/)")
        return 0
    accel_dir, _gyro = dirs
    cfg = stepmod.load_config(os.path.join(ROOT, "whoop_steps.toml"))
    fs = 20.0

    rows = []
    files = sorted(f for f in os.listdir(accel_dir) if f.endswith("_accel_watch.txt"))[:SUBJECTS]
    for fn in files:
        for s in wisdm.segments(os.path.join(accel_dir, fn)):
            # Feed both counters the *same* uniform grid: the batch counter
            # resamples internally, and the streaming one does not resample at all,
            # so comparing them on raw (gappy) timestamps would measure the
            # resampler rather than the counter.
            t, x, y, z = stepmod.resample(s["t"], s["x"], s["y"], s["z"], fs)
            batch = len(stepmod.count_steps(t, x, y, z, cfg, fs)["peaks"])
            streamed = streammod.count_stream(zip(t, x, y, z), cfg, fs=fs)["steps"]
            if batch < 5 and streamed < 5:
                continue
            rows.append((s["act"], wisdm.ACTIVITIES[s["act"]], batch, streamed))

    if not rows:
        print("SKIP: no usable segments")
        return 0

    diffs = [(st - b) / b if b else 0.0 for _, _, b, st in rows]
    adiffs = [abs(d) for d in diffs]
    print("segments: %d" % len(rows))
    print("relative difference streaming vs batch: median %+.2f%%, mean %+.2f%%, "
          "median |diff| %.2f%%, p90 |diff| %.2f%%"
          % (100 * statistics.median(diffs), 100 * statistics.fmean(diffs),
             100 * statistics.median(adiffs),
             100 * sorted(adiffs)[int(0.9 * (len(adiffs) - 1))]))

    by = {}
    for act, name, b, st in rows:
        by.setdefault(name, []).append((b, st))
    print("\n%-12s %5s %10s %10s %8s" % ("activity", "n", "batch/min", "stream/min", "delta"))
    for name, v in sorted(by.items()):
        b = statistics.median([x[0] for x in v])
        st = statistics.median([x[1] for x in v])
        print("%-12s %5d %10.0f %10.0f %+8.1f%%" % (name, len(v), b, st,
                                                   100 * (st - b) / b if b else 0))

    worst = sorted(rows, key=lambda r: -abs((r[3] - r[2]) / r[2] if r[2] else 0))[:3]
    print("\nworst disagreements:")
    for act, name, b, st in worst:
        print("  %-11s batch %4d  stream %4d  (%+.0f%%)"
              % (name, b, st, 100 * (st - b) / b if b else 0))

    ok = statistics.median(adiffs) <= 0.05
    print("\n%s (median |difference| %.2f%%, tolerance 5%%)"
          % ("PASS" if ok else "FAIL", 100 * statistics.median(adiffs)))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
