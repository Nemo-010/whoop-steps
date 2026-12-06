#!/usr/bin/env python3
"""Evaluate step counting on WISDM 2.0 (UCI 507) watch data: accel vs gyro vs fused.

What this can and cannot claim
------------------------------
WISDM 2.0 carries *activity* labels, not step counts. There is no per-step
annotation in the release, so nothing here is "accuracy against true steps".
Three things it does measure, in decreasing strength of evidence:

  1. False positives — real ground truth. Sitting, standing and the ten desk and
     eating tasks are annotated stretches during which nobody walks, so a correct
     counter reports zero. Any step reported there is an error.

  2. Detection and cadence on labelled locomotion (walking, jogging, stairs). A
     counter that returns nothing for a three-minute walk labelled as such has
     failed, and one whose cadence is outside the physiological range for that
     gait has failed.

  3. Agreement between channels and against an independent decision rule
     (windowed peak detection) on identical samples. Agreement is not accuracy,
     but a method that disagrees with everything else deserves suspicion.

Channels compared: accelerometer only, gyroscope only, and three fusion rules
(phase coincidence, minimum of the two counts, and agreement of the two cadence
estimates).

    ./eval_wisdm.py <accel_dir> <gyro_dir> --config whoop_steps.toml
"""

import argparse
import json
import math
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import steps as stepmod      # noqa: E402
import fuse as fusemod       # noqa: E402
import wisdm                 # noqa: E402

CADENCE = {"A": (84, 132), "B": (132, 204), "C": (60, 120)}
METHODS = ("accel", "gyro", "coincide", "min", "rate_agree", "wpd")


def resample_series(t, v, grid):
    out, j, n = [], 0, len(t)
    for gt in grid:
        while j + 2 < n and t[j + 1] < gt:
            j += 1
        while j > 0 and t[j] > gt:
            j -= 1
        jn = min(j + 1, n - 1)
        span = t[jn] - t[j]
        w = 0.0 if span <= 0 else (gt - t[j]) / span
        out.append(v[j] + (v[jn] - v[j]) * w)
    return out


def align(a_seg, g_seg, fs):
    t0 = max(a_seg["t"][0], g_seg["t"][0])
    t1 = min(a_seg["t"][-1], g_seg["t"][-1])
    if t1 - t0 < 5.0:
        return None
    n = int((t1 - t0) * fs) + 1
    grid = [t0 + i / fs for i in range(n)]
    return (grid,
            resample_series(a_seg["t"], a_seg["x"], grid),
            resample_series(a_seg["t"], a_seg["y"], grid),
            resample_series(a_seg["t"], a_seg["z"], grid),
            resample_series(g_seg["t"], g_seg["x"], grid),
            resample_series(g_seg["t"], g_seg["y"], grid),
            resample_series(g_seg["t"], g_seg["z"], grid))


def wpd_reference(times, x, y, z, fs, window_s=5.0, k=1.0, min_gap_s=0.3):
    """Windowed peak detection — the textbook rule, implemented independently of
    steps.py so the two can be compared rather than assumed equal."""
    mag = [math.sqrt(a * a + b * b + c * c) for a, b, c in zip(x, y, z)]
    mean = stepmod.moving_mean(mag, 1.0 * fs)
    sig = [m - mu for m, mu in zip(mag, mean)]
    half, hop, n = int(window_s * fs / 2), max(1, int(fs / 2)), len(sig)
    out, last, c = [], None, 0
    while c < n:
        a, b = max(0, c - half), min(n, c + half)
        w = sig[a:b]
        if not w:
            break
        mu = sum(w) / len(w)
        sd = (sum((v - mu) ** 2 for v in w) / len(w)) ** 0.5
        thr = mu + k * sd
        for i in range(max(1, c), min(n - 1, c + hop)):
            if sig[i] < thr or sig[i] < sig[i - 1] or sig[i] < sig[i + 1]:
                continue
            if last is not None and times[i] - last < min_gap_s:
                continue
            out.append(times[i])
            last = times[i]
        c += hop
    return out


def coincident(a, g, tol_s):
    if not a or not g:
        return []
    gt = [p[0] for p in g]
    lo, out = 0, []
    for cand in a:
        t = cand[0]
        while lo + 1 < len(gt) and gt[lo + 1] <= t:
            lo += 1
        near = abs(gt[lo] - t)
        if lo + 1 < len(gt):
            near = min(near, abs(gt[lo + 1] - t))
        if near <= tol_s:
            out.append(cand)
    return out


def cadence_of(peaks):
    if len(peaks) < 4:
        return None
    ts = sorted(p[0] for p in peaks)
    gaps = sorted(b - a for a, b in zip(ts, ts[1:]) if b > a)
    if not gaps:
        return None
    med = gaps[len(gaps) // 2]
    return 1.0 / med if med > 0 else None


def counts_for_segment(grid, ax, ay, az, gx, gy, gz, cfg, gcfg, fs):
    a_hp = fusemod._hp(ax, ay, az, fs, cfg["hp_window_s"])
    g_hp = fusemod._hp(gx, gy, gz, fs, gcfg["gyro_hp_window_s"])
    a_raw = stepmod.lobes(stepmod.impact_smooth(a_hp, fs, cfg), grid,
                          cfg["min_amplitude_g"], cfg["min_step_interval_ms"] / 1000.0)
    g_raw = stepmod.lobes(stepmod.impact_smooth(g_hp, fs, dict(cfg, smooth_ms=gcfg.get("gyro_smooth_ms", 120))), grid,
                          gcfg["gyro_min_amplitude_rps"],
                          gcfg["gyro_only_min_step_interval_ms"] / 1000.0)
    a = stepmod.filter_runs(a_raw, cfg)
    g = stepmod.filter_runs(g_raw, cfg)
    coin = stepmod.filter_runs(coincident(a_raw, g_raw, gcfg["gyro_tol_ms"] / 1000.0), cfg)

    # Fusion by consensus: both channels must independently pass the gait gate;
    # then take the smaller count, because the channel that saw fewer strides is
    # the one not fooled by extra wrist motion.
    both = len(a) if (a and g) else 0
    fa, fg = cadence_of(a), cadence_of(g)
    agree = 0
    if fa and fg and abs(fa - fg) / max(fa, fg) <= 0.25:
        agree = len(a)

    return dict(accel=len(a), gyro=len(g), coincide=len(coin),
                min=min(len(a), len(g)) if both else 0,
                rate_agree=agree,
                wpd=len(wpd_reference(grid, ax, ay, az, fs)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("accel_dir")
    ap.add_argument("gyro_dir")
    ap.add_argument("--config", default=os.path.join(HERE, "whoop_steps.toml"))
    ap.add_argument("--out", default=os.path.join(HERE, "results", "wisdm.json"))
    ap.add_argument("--fs", type=float, default=20.0)
    ap.add_argument("--max-subjects", type=int, default=0)
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()

    cfg = stepmod.load_config(a.config)
    gcfg = fusemod.load_gyro_config(a.config)
    files = sorted(f for f in os.listdir(a.accel_dir) if f.endswith("_accel_watch.txt"))
    if a.max_subjects:
        files = files[:a.max_subjects]
    if not files:
        raise SystemExit("no *_accel_watch.txt in %s" % a.accel_dir)

    stats, rows = {}, []
    for k, fn in enumerate(files, 1):
        apath = os.path.join(a.accel_dir, fn)
        gpath = os.path.join(a.gyro_dir, fn.replace("_accel_", "_gyro_"))
        if not os.path.exists(gpath):
            continue
        a_segs = wisdm.segments(apath)
        g_segs = wisdm.segments(gpath, to_g=False)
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
            al = align(s, cand[i], a.fs)
            if al is None:
                continue
            grid, ax, ay, az, gx, gy, gz = al
            c = counts_for_segment(grid, ax, ay, az, gx, gy, gz, cfg, gcfg, a.fs)
            dur = grid[-1] - grid[0]
            rows.append(dict(subject=s["subj"], act=s["act"],
                             name=wisdm.ACTIVITIES[s["act"]], dur_s=round(dur, 1), **c))
            d = stats.setdefault(s["act"], dict(sec=0.0, segs=0, segs_any=0,
                                                **{m: 0 for m in METHODS}))
            d["sec"] += dur
            d["segs"] += 1
            for m in METHODS:
                d[m] += c[m]
            if c["accel"] > 3:
                d["segs_any"] += 1
        if not a.quiet:
            print("  [%d/%d] %s" % (k, len(files), fn), file=sys.stderr)

    def permin(d, m):
        return d[m] / (d["sec"] / 60.0) if d["sec"] else 0.0

    order = [l for l in wisdm.LETTERS if l in stats]
    print("\n%-11s %6s %5s " % ("activity", "min", "segs")
          + "".join("%9s" % m for m in METHODS))
    for l in order:
        d = stats[l]
        print("%-11s %6.1f %5d " % (wisdm.ACTIVITIES[l], d["sec"] / 60, d["segs"])
              + "".join("%9.1f" % permin(d, m) for m in METHODS))

    ns = {l: d for l, d in stats.items() if l in wisdm.NO_STEPS}
    lo_ = {l: d for l, d in stats.items() if l in wisdm.LOCOMOTION}
    sp = {l: d for l, d in stats.items() if l in wisdm.SPORTS}
    fp_min = sum(d["sec"] for d in ns.values()) / 60.0
    fp = {m: sum(d[m] for d in ns.values()) for m in METHODS}

    print("\nfalse positives over %.1f min of labelled no-step activity" % fp_min)
    for m in METHODS:
        print("  %-11s %6d steps  %6.2f steps/min" % (m, fp[m], fp[m] / fp_min if fp_min else 0))

    print("\nlocomotion, steps/min (physiological range in brackets)")
    loco = {}
    for l, d in sorted(lo_.items()):
        rlo, rhi = CADENCE[l]
        loco[wisdm.ACTIVITIES[l]] = dict(
            minutes=round(d["sec"] / 60, 1),
            per_min={m: round(permin(d, m), 1) for m in METHODS},
            in_range={m: bool(rlo <= permin(d, m) <= rhi) for m in METHODS},
            range_spm=[rlo, rhi],
            segments=d["segs"],
            segments_with_steps_pct=round(100.0 * d["segs_any"] / d["segs"], 1) if d["segs"] else 0.0,
        )
        print("  %-8s [%3d-%3d] " % (wisdm.ACTIVITIES[l], rlo, rhi)
              + "  ".join("%s %5.1f%s" % (m, permin(d, m),
                                          "" if rlo <= permin(d, m) <= rhi else "*")
                          for m in METHODS))
    print("  (* outside the physiological range for that gait)")

    if sp:
        print("\nball sports (ambiguous: excluded from both totals)")
        for l, d in sorted(sp.items()):
            print("  %-10s " % wisdm.ACTIVITIES[l]
                  + "  ".join("%s %5.1f" % (m, permin(d, m)) for m in METHODS))

    agree = {}
    for m in METHODS:
        diffs = [abs(r[m] - r["accel"]) / r["accel"] for r in rows
                 if r["act"] in wisdm.LOCOMOTION and r["accel"] >= 20]
        agree[m] = dict(median_pct=round(100 * statistics.median(diffs), 2) if diffs else 0.0,
                        mean_pct=round(100 * statistics.fmean(diffs), 2) if diffs else 0.0,
                        n=len(diffs))
    print("\nagreement with accel-only on locomotion segments (absolute relative difference)")
    for m in METHODS:
        print("  %-11s median %5.2f%%  mean %5.2f%%  n=%d"
              % (m, agree[m]["median_pct"], agree[m]["mean_pct"], agree[m]["n"]))

    out = dict(
        dataset="WISDM 2.0 (UCI 507), watch sensor, 20 Hz, accel + gyro",
        subjects=len(files), fs=a.fs,
        ground_truth="activity labels only; the release has no per-step annotation",
        cadence_ranges_spm={wisdm.ACTIVITIES[k]: v for k, v in CADENCE.items()},
        config=cfg, gyro_config=gcfg,
        per_activity={wisdm.ACTIVITIES[l]: dict(
            minutes=round(stats[l]["sec"] / 60, 1), segments=stats[l]["segs"],
            **{m + "_per_min": round(permin(stats[l], m), 1) for m in METHODS})
            for l in order},
        false_positives=dict(minutes=round(fp_min, 1), totals=fp,
                             per_min={m: round(fp[m] / fp_min, 2) if fp_min else 0
                                      for m in METHODS}),
        locomotion=loco,
        agreement_vs_accel=agree,
        segments=rows,
    )
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    with open(a.out, "w") as f:
        json.dump(out, f, indent=2)
    print("\nwrote %s (%d segments)" % (a.out, len(rows)))


if __name__ == "__main__":
    main()
