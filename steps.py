#!/usr/bin/env python3
"""Step counter for WHOOP 4.0 accelerometer captures.

Method: gravity removal by moving average, then count the positive lobes of the
gravity-removed magnitude signal — one lobe per stride — with an amplitude gate
and a refractory period, and drop bursts too short to be walking.

Why lobes and not an RMS envelope: the envelope of a rectified sinusoid pulsates
at twice the stride rate, so thresholding it counts two steps per stride. The
band-passed signal itself has exactly one positive lobe per step, and its lobe
height is a direct amplitude test, which is what keeps a still wrist at zero.

Pure stdlib, no numpy. Input is a CSV with columns time,x,y,z (g) on a uniform
grid; `jsonl2csv.py` makes that from a whoop4-ble JSONL capture.

    ./steps.py data/accel.csv --config whoop_steps.toml --out data/out
"""

import argparse
import csv
import json
import math
import os
import statistics
import sys

DEFAULTS = {
    "min_step_interval_ms": 250,
    "hp_window_s": 1.0,
    "min_amplitude_g": 0.15,
    "smooth_ms": 120,
    "smooth_min_fs": 40.0,
    "gap_trim": "long",
    "max_step_gap_s": 2.0,
    "min_run_s": 2.0,
    "gait_min_hz": 1.0,
    "gait_max_hz": 3.0,
    "gait_cv_max": 0.30,
    "gait_cv_max_short": 0.45,
}


# ---------------------------------------------------------------- config ----
def load_config(path):
    """Read the [steps] table out of a TOML file without a TOML parser."""
    cfg = dict(DEFAULTS)
    if not path:
        return cfg
    sec = None
    for line in open(path, encoding="utf-8"):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("["):
            sec = line.strip("[]").strip()
            continue
        if sec != "steps" or "=" not in line:
            continue
        k, v = (x.strip() for x in line.split("=", 1))
        if k not in cfg:
            continue
        v = v.strip().strip('"').strip("'")
        if v.lower() in ("true", "false"):
            cfg[k] = v.lower() == "true"
        elif isinstance(cfg[k], str):
            cfg[k] = v
        elif "." in v:
            cfg[k] = float(v)
        else:
            cfg[k] = int(v)
    return cfg


# ------------------------------------------------------------------ io ------
def parse_rows(rows, fieldnames=None, source="<rows>"):
    """(times, x, y, z) from an iterable of dict-like rows.

    Shared by load_csv and the HTTP service so both accept exactly the same
    input. Rows missing a usable time or axis are skipped, not guessed at.
    """
    times, x, y, z = [], [], [], []
    names = {c.lower(): c for c in (fieldnames or [])}
    if not {"x", "y", "z"}.issubset(names):
        raise SystemExit("%s: need columns time,x,y,z (got %s)" % (source, fieldnames))
    tcol = names.get("time") or names.get("timestamp") or names.get("ts")
    if tcol is None:
        raise SystemExit("%s: need a time, timestamp or ts column" % source)
    for row in rows:
        try:
            times.append(float(row[tcol]))
            x.append(float(row[names["x"]]))
            y.append(float(row[names["y"]]))
            z.append(float(row[names["z"]]))
        except (KeyError, TypeError, ValueError):
            continue
    return times, x, y, z


def load_csv(path):
    times, x, y, z = [], [], [], []
    with open(path, newline="", encoding="utf-8") as f:
        r = csv.DictReader(f)
        names = {c.lower(): c for c in (r.fieldnames or [])}
        if not {"x", "y", "z"}.issubset(names):
            raise SystemExit("%s: need columns time,x,y,z (got %s)" % (path, r.fieldnames))
        tcol = names.get("time") or names.get("timestamp") or names.get("ts")
        for row in r:
            try:
                times.append(float(row[tcol]))
                x.append(float(row[names["x"]]))
                y.append(float(row[names["y"]]))
                z.append(float(row[names["z"]]))
            except (TypeError, ValueError):
                continue
    if len(times) < 3:
        raise SystemExit("%s: too few samples (%d)" % (path, len(times)))
    return times, x, y, z


def estimate_fs(times):
    d = [b - a for a, b in zip(times, times[1:]) if b > a]
    if not d:
        raise SystemExit("timestamps are not increasing")
    return 1.0 / statistics.median(d)


def resample(times, x, y, z, fs):
    t0, t1 = times[0], times[-1]
    n = int(round((t1 - t0) * fs)) + 1
    out = ([], [], [], [])
    j = 0
    for i in range(n):
        t = t0 + i / fs
        while j + 2 < len(times) and times[j + 1] < t:
            j += 1
        while j > 0 and times[j] > t:
            j -= 1
        jn = min(j + 1, len(times) - 1)
        ta, tb = times[j], times[jn]
        w = 0.0 if tb == ta else (t - ta) / (tb - ta)
        out[0].append(t)
        out[1].append(x[j] + (x[jn] - x[j]) * w)
        out[2].append(y[j] + (y[jn] - y[j]) * w)
        out[3].append(z[j] + (z[jn] - z[j]) * w)
    return out


# --------------------------------------------------------- signal maths ----
def moving_mean(v, n):
    """Centred moving average via a prefix sum (O(n))."""
    n = max(1, int(n))
    pre = [0.0]
    for s in v:
        pre.append(pre[-1] + s)
    half = n // 2
    out = []
    for i in range(len(v)):
        a = max(0, i - half)
        b = min(len(v), i + half + 1)
        out.append((pre[b] - pre[a]) / (b - a))
    return out


def smooth(sig, fs, ms):
    """Short moving average that removes impact spikes.

    A stride is 1-3 Hz; the sharp transients a watch accelerometer records when
    the heel lands are much faster than that and were splitting single steps into
    two lobes at 100 Hz. On 20 Hz data this window is one or two samples wide and
    changes nothing.
    """
    n = max(1, int(round(ms / 1000.0 * fs)))
    return moving_mean(sig, n) if n > 1 else list(sig)


def impact_smooth(sig, fs, cfg):
    """Smooth only where impact transients can exist.

    Above ~40 Hz a heel strike is a one- or two-sample spike that splits a single
    step into two lobes; at 20 Hz the sensor has already band-limited the signal
    to 10 Hz, so smoothing there only shaves the peak height of real steps and
    costs recall. Measured on both datasets: smoothing at 20 Hz took WISDM walking
    from 90 to 64 spm, while at 100 Hz it took PAMAP2 walking from 42 to 62.
    """
    if fs < cfg.get("smooth_min_fs", 40.0):
        return list(sig)
    return smooth(sig, fs, cfg["smooth_ms"])


def highpass(x, y, z, fs, window_s):
    mag = [math.sqrt(a * a + b * b + c * c) for a, b, c in zip(x, y, z)]
    grav = moving_mean(mag, window_s * fs)
    return [m - g for m, g in zip(mag, grav)]


def lobes(sig, times, gate, min_gap_s, return_width=False):
    """One entry per positive lobe of `sig` that reaches `gate`.

    Each entry is (time, index) of the lobe's *peak*, so the two channels can be
    compared and fused by phase. Shared by the accelerometer and the gyroscope:
    any periodic wrist signal with one lobe per stride can be counted this way.

    With return_width, entries are (time, index, width_samples) instead, because
    an impulsive lobe and a walking lobe have the same height but not the same
    shape, and that difference is what separates clapping from stepping.
    """
    peaks, last_t, lobe_max = [], None, 0.0
    lobe_argmax = 0
    lobe_start = 0
    pos = sig[0] >= 0
    for i in range(1, len(sig)):
        v = sig[i]
        if v > lobe_max:
            lobe_max = v
            lobe_argmax = i
        if v >= 0 and not pos:            # negative -> positive: new lobe
            pos, lobe_max, lobe_start = True, v, i
            lobe_argmax = i
        elif v < 0 and pos:               # positive -> negative: lobe closed
            pos = False
            if lobe_max >= gate and (last_t is None or times[lobe_argmax] - last_t >= min_gap_s):
                w = i - lobe_start
                peaks.append((times[lobe_argmax], lobe_argmax, w) if return_width
                             else (times[lobe_argmax], lobe_argmax))
                last_t = times[lobe_argmax]
            lobe_max = 0.0
    return peaks


def find_steps(hp, times, cfg, fs):
    """One step per positive lobe of the gravity-removed accelerometer signal."""
    hp = impact_smooth(hp, fs, cfg)
    return lobes(hp, times, cfg["min_amplitude_g"], cfg["min_step_interval_ms"] / 1000.0)


def filter_runs(peaks, cfg):
    """Keep only bursts that look like walking.

    A burst survives if it is long enough, its cadence is inside the gait band,
    and its inter-step intervals are regular. The regularity test is what
    separates a stride from hand activity: measured on WISDM 2.0, walking lobes
    arrive with a coefficient of variation around 0.24, folding at 0.57 and the
    desk/eating tasks above 0.65.
    """
    if not peaks:
        return []
    gap = cfg["max_step_gap_s"]
    groups, cur = [], [peaks[0]]
    for p in peaks[1:]:
        if p[0] - cur[-1][0] <= gap:
            cur.append(p)
        else:
            groups.append(cur)
            cur = [p]
    groups.append(cur)

    lo, hi = cfg["gait_min_hz"], cfg["gait_max_hz"]
    keep = []
    for g in groups:
        if len(g) < 3 or (g[-1][0] - g[0][0]) < cfg["min_run_s"]:
            continue
        ts = [p[0] for p in g]
        gaps = sorted(b - a for a, b in zip(ts, ts[1:]) if b > a)
        if not gaps:
            continue
        med = gaps[len(gaps) // 2]
        if med <= 0:
            continue
        # The median interval is the cadence; a missed step shows up as one gap of
        # about twice the median and must not be mistaken for irregularity, so
        # trim those before judging regularity.
        rate = 1.0 / med
        if not (lo <= rate <= hi):
            continue
        # A missed step shows up as a gap well over the median; an extra lobe as
        # one well under it. Both are detection artefacts, not irregularity, so
        # trim them before judging regularity ("long" trims only the first).
        low = 0.5 * med if cfg.get("gap_trim") == "both" else 0.0
        inner = [d for d in gaps if low <= d <= 1.8 * med] or gaps
        m2 = sum(inner) / len(inner)
        cv = ((sum((d - m2) ** 2 for d in inner) / len(inner)) ** 0.5 / m2) if m2 else 9.0
        tol = cfg["gait_cv_max"] if len(inner) >= 6 else cfg["gait_cv_max_short"]
        if cv > tol:
            continue
        keep.extend(g)
    return keep


def count_steps(times, x, y, z, cfg, fs=None):
    fs = fs or estimate_fs(times)
    times, x, y, z = resample(times, x, y, z, fs)
    hp = highpass(x, y, z, fs, cfg["hp_window_s"])
    peaks = filter_runs(find_steps(hp, times, cfg, fs), cfg)
    return dict(fs=fs, peaks=peaks, hp=hp, times=times)


# --------------------------------------------------------------- output ----
def per_minute(peaks, times, chunk_s=60):
    if not times:
        return []
    t0 = times[0]
    n = int(math.floor((times[-1] - t0) / chunk_s)) + 1
    buckets = [[] for _ in range(n)]
    for t, _ in peaks:
        buckets[min(n - 1, int((t - t0) // chunk_s))].append(t)
    return [(t0 + k * chunk_s, len(b), round(len(b) * 60.0 / chunk_s, 1))
            for k, b in enumerate(buckets)]


def main():
    ap = argparse.ArgumentParser(description="count steps in a WHOOP accel CSV")
    ap.add_argument("csv")
    ap.add_argument("--config", default=None)
    ap.add_argument("--out", default=None, help="directory for steps CSV/JSON")
    ap.add_argument("--fs", type=float, default=None, help="override sample rate")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()

    cfg = load_config(a.config)
    times, x, y, z = load_csv(a.csv)
    r = count_steps(times, x, y, z, cfg, a.fs)
    rows = per_minute(r["peaks"], r["times"])

    total = len(r["peaks"])
    span = (r["times"][-1] - r["times"][0]) if r["times"] else 0.0
    summary = {
        "file": a.csv,
        "fs_hz": round(r["fs"], 3),
        "duration_s": round(span, 1),
        "steps": total,
        "steps_per_hour": round(total / (span / 3600.0), 1) if span > 0 else 0,
        "peak_cadence_spm": round(max([c for _, _, c in rows]) if rows else 0, 1),
        "config": cfg,
    }
    if not a.quiet:
        print(json.dumps(summary, indent=2))

    if a.out:
        os.makedirs(a.out, exist_ok=True)
        base = os.path.splitext(os.path.basename(a.csv))[0]
        with open(os.path.join(a.out, base + "-steps.csv"), "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["time", "steps", "cadence_spm"])
            for t, s, c in rows:
                w.writerow(["%.3f" % t, s, c])
        with open(os.path.join(a.out, base + "-summary.json"), "w") as f:
            json.dump(summary, f, indent=2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
