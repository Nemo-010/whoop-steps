#!/usr/bin/env python3
"""Parse PAMAP2 (UCI 231) protocol/optional files, wrist IMU only.

PAMAP2 records three IMUs at 100 Hz plus a heart rate monitor; each line is 54
whitespace-separated columns:

    1        timestamp (s)
    2        activity id (0 = transient)
    3        heart rate (bpm)
    4..20    hand (dominant wrist) IMU:
               4 temperature, 5-7 accel +-16 g, 8-10 accel +-6 g (redundant),
               11-13 gyroscope, 14-16 magnetometer, 17-20 orientation
    21..37   chest IMU (same layout)
    38..54   ankle IMU (same layout)

Acceleration is m/s^2 and angular velocity rad/s, so acceleration is normalised
to g here to match the counter's thresholds. Missing values are the string
"NaN"; they are kept as gaps rather than filled, because fabricated samples
inside a stride are exactly what a step counter must not see.
"""

G = 9.80665

ACTIVITIES = {
    0: "transient",
    1: "lying", 2: "sitting", 3: "standing", 4: "walking", 5: "running",
    6: "cycling", 7: "nordic walking", 9: "watching tv", 10: "computer work",
    11: "car driving", 12: "ascending stairs", 13: "descending stairs",
    16: "vacuum cleaning", 17: "ironing", 18: "folding laundry",
    19: "house cleaning", 20: "playing soccer", 24: "rope jumping",
}

# Gait: a correct counter reports steps.
LOCOMOTION = {4, 5, 7, 12, 13}
# Labelled stretches in which nobody walks: any step is an error.
NO_STEPS = {1, 2, 3, 6, 9, 10, 11, 16, 17, 18, 19}
# Ball sport / skipping: ambiguous, reported but never scored.
SPORTS = {20, 24}

# [column index 0-based] within one line
I_TS, I_ACT, I_HR = 0, 1, 2
I_HAND = 3            # temperature at +0, accel +1..+3, gyro +7..+9
ACC = (4, 5, 6)       # m/s^2, +-16 g range
GYR = (10, 11, 12)    # rad/s


def _num(s):
    if s == "NaN" or s == "nan":
        return None
    try:
        return float(s)
    except ValueError:
        return None


def parse(path, to_g=True):
    """Yield (t_seconds, activity, ax, ay, az, gx, gy, gz); any value may be None."""
    with open(path, "r", errors="replace") as f:
        for line in f:
            p = line.split()
            if len(p) < 21:
                continue
            ts = _num(p[I_TS])
            act = _num(p[I_ACT])
            if ts is None or act is None:
                continue
            a = [_num(p[c]) for c in ACC]
            g = [_num(p[c]) for c in GYR]
            if to_g:
                a = [v / G if v is not None else None for v in a]
            if any(v is None for v in a) or any(v is None for v in g):
                continue
            yield (ts, int(act), a[0], a[1], a[2], g[0], g[1], g[2])


def segments(path, gap_s=0.5, min_s=5.0, to_g=True, skip_transient=True):
    """Contiguous labelled runs, dropping transients and gaps."""
    cur, out, last_t = None, [], None
    for ts, act, ax, ay, az, gx, gy, gz in parse(path, to_g=to_g):
        if skip_transient and act == 0:
            if cur and cur["t"][-1] - cur["t"][0] >= min_s:
                out.append(cur)
            cur, last_t = None, None
            continue
        if cur is None or cur["act"] != act or (last_t is not None and ts - last_t > gap_s):
            if cur and cur["t"][-1] - cur["t"][0] >= min_s:
                out.append(cur)
            cur = dict(act=act, t=[], x=[], y=[], z=[], gyro=[[], [], []])
        cur["t"].append(ts)
        cur["x"].append(ax)
        cur["y"].append(ay)
        cur["z"].append(az)
        cur["gyro"][0].append(gx)
        cur["gyro"][1].append(gy)
        cur["gyro"][2].append(gz)
        last_t = ts
    if cur and cur["t"][-1] - cur["t"][0] >= min_s:
        out.append(cur)
    return out


def series(seg):
    """(times, ax, ay, az, gx, gy, gz) with t rebased to zero."""
    t0 = seg["t"][0]
    t = [v - t0 for v in seg["t"]]
    gx, gy, gz = seg["gyro"]
    return t, seg["x"], seg["y"], seg["z"], gx, gy, gz
