#!/usr/bin/env python3
"""Evaluate the same counter on PAMAP2 (UCI 231): wrist IMU, accel + gyro, 100 Hz.

Why PAMAP2 for a Garmin question
--------------------------------
Garmin's own step algorithm is on the watch and Garmin publishes no raw IMU
dataset, so there is nothing Garmin-branded to run against (see GARMIN.md). What
a Garmin watch *is*, sensor-wise, is a 3-axis accelerometer plus a 3-axis
gyroscope on the wrist — and PAMAP2 is exactly that, recorded at 100 Hz (watch
grade, versus WISDM 2.0's 20 Hz) on the dominant wrist, with 11 activities in
which nobody walks so false positives can be measured against the labels.

As with WISDM, PAMAP2 has activity labels and no per-step annotation: recall is
not measurable, false positives and cadence plausibility are.

    ./eval_pamap2.py PAMAP2_Dataset/Protocol --out results/pamap2.json
"""

import argparse
import json
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import steps as stepmod      # noqa: E402
import fuse as fusemod       # noqa: E402
import pamap2                # noqa: E402
from eval_wisdm import counts_for_segment, resample_series, wpd_reference  # noqa: E402

CADENCE = {4: (84, 132), 5: (132, 204), 7: (84, 140), 12: (60, 130), 13: (60, 130)}
METHODS = ("accel", "gyro", "coincide", "min", "rate_agree", "wpd")


def align(t_a, ax, ay, az, t_g, gx, gy, gz, fs):
    """Interpolate both sensors onto one grid over their overlap."""
    t0 = max(t_a[0], t_g[0])
    t1 = min(t_a[-1], t_g[-1])
    if t1 - t0 < 5.0:
        return None
    n = int((t1 - t0) * fs) + 1
    grid = [t0 + i / fs for i in range(n)]
    return (grid,
            resample_series(t_a, ax, grid), resample_series(t_a, ay, grid),
            resample_series(t_a, az, grid),
            resample_series(t_g, gx, grid), resample_series(t_g, gy, grid),
            resample_series(t_g, gz, grid))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("protocol_dir", help="directory of subject*.dat files")
    ap.add_argument("--config", default=os.path.join(HERE, "whoop_steps.toml"))
    ap.add_argument("--out", default=os.path.join(HERE, "results", "pamap2.json"))
    ap.add_argument("--fs", type=float, default=100.0)
    ap.add_argument("--max-subjects", type=int, default=0)
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()

    cfg = stepmod.load_config(a.config)
    gcfg = fusemod.load_gyro_config(a.config)
    files = sorted(f for f in os.listdir(a.protocol_dir)
                   if f.endswith(".dat") and f.startswith("subject"))
    if a.max_subjects:
        files = files[:a.max_subjects]
    if not files:
        raise SystemExit("no subject*.dat in %s" % a.protocol_dir)

    stats, rows = {}, []
    for k, fn in enumerate(files, 1):
        segs = pamap2.segments(os.path.join(a.protocol_dir, fn))
        for s in segs:
            t, ax, ay, az, gx, gy, gz = pamap2.series(s)
            al = align(t, ax, ay, az, t, gx, gy, gz, a.fs)
            if al is None:
                continue
            grid, X, Y, Z, GX, GY, GZ = al
            c = counts_for_segment(grid, X, Y, Z, GX, GY, GZ, cfg, gcfg, a.fs)
            dur = grid[-1] - grid[0]
            rows.append(dict(subject=fn, act=s["act"],
                             name=pamap2.ACTIVITIES.get(s["act"], str(s["act"])),
                             dur_s=round(dur, 1), **c))
            d = stats.setdefault(s["act"], dict(sec=0.0, segs=0, segs_any=0,
                                                **{m: 0 for m in METHODS}))
            d["sec"] += dur
            d["segs"] += 1
            for m in METHODS:
                d[m] += c[m]
            if c["accel"] > 3:
                d["segs_any"] += 1
        if not a.quiet:
            print("  [%d/%d] %s: %d segments" % (k, len(files), fn, len(segs)),
                  file=sys.stderr)

    def permin(d, m):
        return d[m] / (d["sec"] / 60.0) if d["sec"] else 0.0

    order = sorted(stats, key=lambda x: list(pamap2.ACTIVITIES).index(x)
                   if x in pamap2.ACTIVITIES else 99)
    print("\n%-18s %7s %5s " % ("activity", "min", "segs")
          + "".join("%9s" % m for m in METHODS))
    for act in order:
        d = stats[act]
        print("%-18s %7.1f %5d " % (pamap2.ACTIVITIES.get(act, act), d["sec"] / 60, d["segs"])
              + "".join("%9.1f" % permin(d, m) for m in METHODS))

    ns = {k: d for k, d in stats.items() if k in pamap2.NO_STEPS}
    lo = {k: d for k, d in stats.items() if k in pamap2.LOCOMOTION}
    sp = {k: d for k, d in stats.items() if k in pamap2.SPORTS}
    fp_min = sum(d["sec"] for d in ns.values()) / 60.0
    fp = {m: sum(d[m] for d in ns.values()) for m in METHODS}

    print("\nfalse positives over %.1f min of labelled no-step activity" % fp_min)
    for m in METHODS:
        print("  %-11s %6d steps  %6.2f steps/min" % (m, fp[m], fp[m] / fp_min if fp_min else 0))

    print("\nlocomotion, steps/min (physiological range in brackets)")
    loco = {}
    for act, d in sorted(lo.items()):
        rlo, rhi = CADENCE[act]
        loco[pamap2.ACTIVITIES[act]] = dict(
            minutes=round(d["sec"] / 60, 1),
            per_min={m: round(permin(d, m), 1) for m in METHODS},
            in_range={m: bool(rlo <= permin(d, m) <= rhi) for m in METHODS},
            range_spm=[rlo, rhi], segments=d["segs"],
            segments_with_steps_pct=round(100.0 * d["segs_any"] / d["segs"], 1) if d["segs"] else 0.0,
        )
        print("  %-17s [%3d-%3d] " % (pamap2.ACTIVITIES[act], rlo, rhi)
              + "  ".join("%s %5.1f%s" % (m, permin(d, m),
                                          "" if rlo <= permin(d, m) <= rhi else "*")
                          for m in METHODS))
    print("  (* outside the physiological range for that gait)")

    if sp:
        print("\nambiguous (reported, not scored)")
        for act, d in sorted(sp.items()):
            print("  %-17s " % pamap2.ACTIVITIES[act]
                  + "  ".join("%s %5.1f" % (m, permin(d, m)) for m in METHODS))

    agree = {}
    for m in METHODS:
        diffs = [abs(r[m] - r["accel"]) / r["accel"] for r in rows
                 if r["act"] in pamap2.LOCOMOTION and r["accel"] >= 20]
        agree[m] = dict(median_pct=round(100 * statistics.median(diffs), 2) if diffs else 0.0,
                        mean_pct=round(100 * statistics.fmean(diffs), 2) if diffs else 0.0,
                        n=len(diffs))
    print("\nagreement with accel-only on locomotion segments")
    for m in METHODS:
        print("  %-11s median %5.2f%%  mean %5.2f%%  n=%d"
              % (m, agree[m]["median_pct"], agree[m]["mean_pct"], agree[m]["n"]))

    out = dict(
        dataset="PAMAP2 (UCI 231), wrist IMU, accel + gyro, 100 Hz",
        subjects=len(files), fs=a.fs,
        ground_truth="activity labels only; PAMAP2 has no per-step annotation",
        cadence_ranges_spm={pamap2.ACTIVITIES[k]: list(v) for k, v in CADENCE.items()},
        config=cfg, gyro_config=gcfg,
        per_activity={pamap2.ACTIVITIES.get(k, str(k)): dict(
            minutes=round(stats[k]["sec"] / 60, 1), segments=stats[k]["segs"],
            **{m + "_per_min": round(permin(stats[k], m), 1) for m in METHODS})
            for k in order},
        false_positives=dict(minutes=round(fp_min, 1), totals=fp,
                             per_min={m: round(fp[m] / fp_min, 2) if fp_min else 0
                                      for m in METHODS}),
        locomotion=loco, agreement_vs_accel=agree, segments=rows,
    )
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    with open(a.out, "w") as f:
        json.dump(out, f, indent=2)
    print("\nwrote %s (%d segments)" % (a.out, len(rows)))


if __name__ == "__main__":
    main()
