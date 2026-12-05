#!/usr/bin/env python3
"""Threshold sweep on WISDM 2.0: what each gate buys and what it costs.

Lobes are computed once per segment and then re-gated, which is what makes a
grid cheap. Two numbers matter at every setting:

  false positives per minute on the twelve labelled no-step activities, and
  steps per minute retained on the three locomotion activities compared with the
  ungated result (which is every lobe above 0.15 g).

    ./sweep.py <accel_dir> <gyro_dir> --subjects 10
"""
import argparse
import itertools
import json
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import steps as stepmod      # noqa: E402
import fuse as fusemod       # noqa: E402
import wisdm                 # noqa: E402
from eval_wisdm import align  # noqa: E402


def collect(accel_dir, gyro_dir, n_subjects, cfg, gcfg, fs=20.0):
    """[{act, dur, a_lobes, g_lobes, a_gated, g_gated}] with raw lobes kept."""
    files = sorted(f for f in os.listdir(accel_dir) if f.endswith("_accel_watch.txt"))
    if n_subjects:
        files = files[:n_subjects]
    out = []
    for fn in files:
        a_segs = wisdm.segments(os.path.join(accel_dir, fn))
        g_segs = wisdm.segments(os.path.join(gyro_dir, fn.replace("_accel_", "_gyro_")),
                                to_g=False)
        by = {}
        for s in g_segs:
            by.setdefault((s["subj"], s["act"]), []).append(s)
        used = {}
        for s in a_segs:
            k = (s["subj"], s["act"])
            i = used.get(k, 0)
            cand = by.get(k, [])
            if i >= len(cand):
                continue
            used[k] = i + 1
            al = align(s, cand[i], fs)
            if not al:
                continue
            grid, ax, ay, az, gx, gy, gz = al
            a_hp = fusemod._hp(ax, ay, az, fs, cfg["hp_window_s"])
            g_hp = fusemod._hp(gx, gy, gz, fs, gcfg["gyro_hp_window_s"])
            al_ = stepmod.lobes(a_hp, grid, cfg["min_amplitude_g"],
                                cfg["min_step_interval_ms"] / 1000.0)
            gl_ = stepmod.lobes(g_hp, grid, gcfg["gyro_min_amplitude_rps"],
                                gcfg["gyro_only_min_step_interval_ms"] / 1000.0)
            out.append(dict(
                act=s["act"], dur=grid[-1] - grid[0],
                a=[(t, i, a_hp[i]) for t, i in al_],
                g=[(t, i, g_hp[i]) for t, i in gl_],
            ))
        print("  %s" % fn, file=sys.stderr)
    return out


def coincident(a, g, tol_s):
    if not a or not g:
        return []
    gt = [p[0] for p in g]
    lo, out = 0, []
    for cand in a:
        t, i = cand[0], cand[1]
        while lo + 1 < len(gt) and gt[lo + 1] <= t:
            lo += 1
        near = abs(gt[lo] - t)
        if lo + 1 < len(gt):
            near = min(near, abs(gt[lo + 1] - t))
        if near <= tol_s:
            out.append(cand)
    return out


def evaluate(segs, cfg, tol_s):
    acc = {}
    for s in segs:
        a = stepmod.filter_runs(s["a"], cfg)
        g = stepmod.filter_runs(s["g"], cfg)
        f = stepmod.filter_runs(coincident(s["a"], s["g"], tol_s), cfg)
        d = acc.setdefault(s["act"], dict(sec=0.0, a=0, g=0, f=0))
        d["sec"] += s["dur"]
        d["a"] += len(a)
        d["g"] += len(g)
        d["f"] += len(f)
    fp_sec = sum(v["sec"] for k, v in acc.items() if k in wisdm.NO_STEPS)
    loco = {k: v for k, v in acc.items() if k in wisdm.LOCOMOTION}
    res = {}
    for m in ("a", "g", "f"):
        fp = sum(v[m] for k, v in acc.items() if k in wisdm.NO_STEPS)
        res[m] = dict(
            fp_per_min=fp / (fp_sec / 60.0) if fp_sec else 0.0,
            loco_per_min={k: (v[m] / (v["sec"] / 60.0) if v["sec"] else 0.0)
                          for k, v in loco.items()},
        )
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("accel_dir")
    ap.add_argument("gyro_dir")
    ap.add_argument("--config", default=os.path.join(HERE, "whoop_steps.toml"))
    ap.add_argument("--subjects", type=int, default=10)
    ap.add_argument("--out", default=os.path.join(HERE, "results", "sweep.json"))
    a = ap.parse_args()

    cfg = stepmod.load_config(a.config)
    gcfg = fusemod.load_gyro_config(a.config)
    print("collecting lobes...", file=sys.stderr)
    segs = collect(a.accel_dir, a.gyro_dir, a.subjects, cfg, gcfg)
    print("segments: %d" % len(segs), file=sys.stderr)

    rows = []
    base = evaluate(segs, dict(cfg, gait_min_hz=0.1, gait_max_hz=99.0,
                               gait_cv_max=99.0, gait_cv_max_short=99.0), 0.2)
    print("\nungated (every lobe >= %.2f g): FP %.2f/min   locomotion %s"
          % (cfg["min_amplitude_g"], base["a"]["fp_per_min"],
             {wisdm.ACTIVITIES.get(k, k): round(v, 1)
              for k, v in base["a"]["loco_per_min"].items()}))

    print("\n%-6s %-6s %-6s %8s %8s %8s %8s   %s" %
          ("gmin", "gmax", "cv", "a_fp", "g_fp", "f_fp", "walk_a", "walk f / jog f"))
    for gmin, gmax, cv in itertools.product([1.2, 1.3, 1.4], [3.0, 3.5], [0.25, 0.30, 0.35]):
        c = dict(cfg, gait_min_hz=gmin, gait_max_hz=gmax,
                 gait_cv_max=cv, gait_cv_max_short=cv + 0.15)
        r = evaluate(segs, c, gcfg["gyro_tol_ms"] / 1000.0)
        rows.append(dict(gait_min_hz=gmin, gait_max_hz=gmax, gait_cv_max=cv, result=r))
        print("%-6s %-6s %-6s %8.2f %8.2f %8.2f %8.1f   %5.1f / %5.1f"
              % (gmin, gmax, cv,
                 r["a"]["fp_per_min"], r["g"]["fp_per_min"], r["f"]["fp_per_min"],
                 r["a"]["loco_per_min"].get("A", 0),
                 r["f"]["loco_per_min"].get("A", 0), r["f"]["loco_per_min"].get("B", 0)))

    # amplitude sweep at the middle gate
    print("\namplitude gate sweep (gait gate at 1.3-3.5 Hz, cv 0.30)")
    for amp in (0.15, 0.20, 0.25, 0.30, 0.35, 0.40):
        c = dict(cfg, min_amplitude_g=amp, gait_cv_max=0.30, gait_cv_max_short=0.45)
        # lobes were collected at 0.15 g, so only raising the gate is testable here
        segs2 = [dict(s, a=[p for p in s["a"] if p[2] >= amp]) for s in segs]
        r = evaluate(segs2, c, gcfg["gyro_tol_ms"] / 1000.0)
        rows.append(dict(min_amplitude_g=amp, result=r))
        print("  amp %.2f g: a_fp %6.2f  g_fp %6.2f  f_fp %6.2f  walk a %6.1f  walk f %6.1f  jog f %6.1f"
              % (amp, r["a"]["fp_per_min"], r["g"]["fp_per_min"], r["f"]["fp_per_min"],
                 r["a"]["loco_per_min"].get("A", 0), r["f"]["loco_per_min"].get("A", 0),
                 r["f"]["loco_per_min"].get("B", 0)))

    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    with open(a.out, "w") as f:
        json.dump(dict(subjects=a.subjects, ungated=base, sweep=rows), f, indent=2)
    print("\nwrote %s" % a.out)


if __name__ == "__main__":
    main()
