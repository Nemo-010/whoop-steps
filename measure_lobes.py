#!/usr/bin/env python3
"""Measure lobe shape per activity class, to pick gates from data instead of taste.

Prints, per activity, the distribution of positive-lobe width (seconds) and crest
factor (peak / RMS of the high-passed magnitude) for accelerometer and gyroscope.
Walking and clapping both produce large, rhythmic lobes; the difference, if there
is one, should show up here as width and crest.

    ./measure_lobes.py <accel_dir> <gyro_dir> [--subjects 3]
"""
import argparse
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import steps as stepmod      # noqa: E402
import fuse as fusemod       # noqa: E402
import wisdm                 # noqa: E402
from eval_wisdm import align  # noqa: E402


def lobe_profile(sig, times, gate, fs):
    pk = stepmod.lobes(sig, times, gate, 0.25, return_width=True)
    if not pk:
        return [], []
    widths = [w / fs for _, _, w in pk]
    return widths, pk


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("accel_dir")
    ap.add_argument("gyro_dir")
    ap.add_argument("--config", default=os.path.join(HERE, "whoop_steps.toml"))
    ap.add_argument("--subjects", type=int, default=3)
    a = ap.parse_args()

    cfg = stepmod.load_config(a.config)
    gcfg = fusemod.load_gyro_config(a.config)
    files = sorted(f for f in os.listdir(a.accel_dir) if f.endswith("_accel_watch.txt"))[:a.subjects]

    per = {}
    for fn in files:
        apath = os.path.join(a.accel_dir, fn)
        gpath = os.path.join(a.gyro_dir, fn.replace("_accel_", "_gyro_"))
        a_segs = wisdm.segments(apath)
        g_segs = wisdm.segments(gpath, to_g=False)
        by_key = {}
        for s in g_segs:
            by_key.setdefault((s["subj"], s["act"]), []).append(s)
        used = {}
        for s in a_segs:
            key = (s["subj"], s["act"])
            k = used.get(key, 0)
            cand = by_key.get(key, [])
            if k >= len(cand):
                continue
            used[key] = k + 1
            al = align(s, cand[k], 20.0)
            if al is None:
                continue
            grid, ax, ay, az, gx, gy, gz = al
            fs = 20.0
            a_hp = fusemod._hp(ax, ay, az, fs, cfg["hp_window_s"])
            g_hp = fusemod._hp(gx, gy, gz, fs, gcfg["gyro_hp_window_s"])
            for name, sig, gate in (("accel", a_hp, cfg["min_amplitude_g"]),
                                    ("gyro", g_hp, gcfg["gyro_min_amplitude_rps"])):
                widths, pk = lobe_profile(sig, grid, gate, fs)
                if not widths:
                    continue
                rms = (sum(v * v for v in sig) / len(sig)) ** 0.5
                peak = max(sig)
                crest = peak / rms if rms > 0 else 0.0
                d = per.setdefault((s["act"], name), dict(w=[], c=[], n=0))
                d["w"].extend(widths)
                d["c"].append(crest)
                d["n"] += len(widths)

    print("%-11s %-6s %5s %18s %8s %8s" % ("activity", "chan", "lobes",
                                           "width s p10/50/90", "crest p50", "width/step"))
    for act in [l for l in wisdm.LETTERS if (l, "accel") in per]:
        for name in ("accel", "gyro"):
            d = per.get((act, name))
            if not d or not d["w"]:
                continue
            w = sorted(d["w"])
            q = lambda p: w[min(len(w) - 1, int(p * (len(w) - 1)))]
            steps_per_s = d["n"] / (len(files) * 180.0)
            print("%-11s %-6s %5d %5.2f %5.2f %5.2f %8.2f %8.2f"
                  % (wisdm.ACTIVITIES[act], name, d["n"], q(0.10), q(0.50), q(0.90),
                     statistics.median(d["c"]), q(0.50) * steps_per_s))


if __name__ == "__main__":
    main()
