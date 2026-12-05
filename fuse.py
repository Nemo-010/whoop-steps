#!/usr/bin/env python3
"""Accelerometer + gyroscope step counting, and the fusion of the two.

Both channels are treated the same way — gravity removed, positive lobes counted
— because a wrist has exactly one accelerometer lobe and one angular-velocity
lobe per stride. That symmetry is what makes fusion a coincidence test rather
than a heuristic:

    accel-only   : lobes of |a| - <|a|>
    gyro-only    : lobes of |w| - <|w|>
    fused        : accel lobes that have a gyro lobe within `gyro_tol_ms`

The point of the gyro is rejection, not addition: hand movement (typing, eating)
produces accelerometer lobes without a stride, and arm swing during walking
produces a rotation lobe in the same phase as the acceleration lobe. If a
candidate has no counterpart in the other channel, one of the two saw something
that the other did not.

Used by eval_wisdm.py; importable on its own:

    from fuse import analyse
    r = analyse(times, ax, ay, az, gx, gy, gz, cfg)
    r["accel"], r["gyro"], r["fused"]   # lists of (t, index)
"""

import math
import statistics

import steps as stepmod

GYRO_DEFAULTS = {
    "gyro_hp_window_s": 1.0,
    "gyro_min_amplitude_rps": 0.30,   # rad/s; a real arm swing is ~1-3 rad/s
    "gyro_tol_ms": 120,              # coincidence window for fusion
    "gyro_only_min_step_interval_ms": 250,
}


def load_gyro_config(path):
    """Merge the [gyro] table of a TOML file over GYRO_DEFAULTS."""
    cfg = dict(GYRO_DEFAULTS)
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
        if sec != "gyro" or "=" not in line:
            continue
        k, v = (s.strip() for s in line.split("=", 1))
        if k not in cfg:
            continue
        v = v.strip().strip('"').strip("'")
        cfg[k] = float(v) if "." in v else int(v)
    return cfg


def magnitude(x, y, z):
    return [math.sqrt(a * a + b * b + c * c) for a, b, c in zip(x, y, z)]


def _hp(x, y, z, fs, window_s):
    m = magnitude(x, y, z)
    mean = stepmod.moving_mean(m, window_s * fs)
    return [v - mu for v, mu in zip(m, mean)]


def _coincide(peaks, others, tol_s):
    """Keep peaks that have a partner in `others` within tol_s."""
    if not others:
        return []
    times = [t for t, _ in others]
    lo = 0
    out = []
    for t, i in peaks:
        while lo + 1 < len(times) and times[lo + 1] <= t:
            lo += 1
        near = abs(times[lo] - t)
        if lo + 1 < len(times):
            near = min(near, abs(times[lo + 1] - t))
        if near <= tol_s:
            out.append((t, i))
    return out


def analyse(times, ax, ay, az, gx, gy, gz, cfg, gcfg=None, fs=None):
    """Count steps three ways on one stretch of wrist data."""
    gcfg = gcfg or GYRO_DEFAULTS
    fs = fs or stepmod.estimate_fs(times)
    times, ax, ay, az = stepmod.resample(times, ax, ay, az, fs)
    _, gx, gy, gz = stepmod.resample(times, gx, gy, gz, fs)

    a_hp = _hp(ax, ay, az, fs, cfg["hp_window_s"])
    g_hp = _hp(gx, gy, gz, fs, gcfg["gyro_hp_window_s"])

    a_peaks = stepmod.lobes(a_hp, times, cfg["min_amplitude_g"],
                            cfg["min_step_interval_ms"] / 1000.0)
    g_peaks = stepmod.lobes(g_hp, times, gcfg["gyro_min_amplitude_rps"],
                            gcfg["gyro_only_min_step_interval_ms"] / 1000.0)
    fused = _coincide(a_peaks, g_peaks, gcfg["gyro_tol_ms"] / 1000.0)

    return dict(
        fs=fs,
        accel=stepmod.filter_runs(a_peaks, cfg),
        gyro=stepmod.filter_runs(g_peaks, cfg),
        fused=stepmod.filter_runs(fused, cfg),
        times=times,
    )
