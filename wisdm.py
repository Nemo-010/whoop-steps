#!/usr/bin/env python3
"""Parse WISDM 2.0 (UCI 507) raw files.

One sample per line, ';'-terminated:

    subject-id,activity-label,timestamp,x,y,z;

The activity label is a letter; activity_key.txt in the release maps them:

    A walking   B jogging  C stairs   D sitting  E standing  F typing
    G teeth     H soup     I chips    J pasta    K drinking  L sandwich
    M kicking    O catch    P dribbling  Q writing  R clapping  S folding

(N is skipped, which is why there are 18 letters for 18 activities.)

Watch accelerometer is in m/s^2 (|a| at rest ~ 9.8), gyroscope in rad/s. The
parser normalises acceleration to g so the counter's thresholds mean what they
say. Timestamps are a nanosecond uptime clock, not Unix time; only differences
are used.
"""

G = 9.80665

LETTERS = "ABCDEFGHIJKLMNOPQRS"

ACTIVITIES = {
    "A": "walking", "B": "jogging", "C": "stairs", "D": "sitting",
    "E": "standing", "F": "typing", "G": "teeth", "H": "soup",
    "I": "chips", "J": "pasta", "K": "drinking", "L": "sandwich",
    "M": "kicking", "O": "catch", "P": "dribbling", "Q": "writing",
    "R": "clapping", "S": "folding",
}

# Gait activities: a correct counter must report steps.
LOCOMOTION = {"A", "B", "C"}
# Wrist is not stepping: annotated desk / eating / hand tasks. Reporting steps
# here is an error, and the label is human ground truth for that.
NO_STEPS = {"D", "E", "F", "G", "H", "I", "J", "K", "L", "Q", "R", "S"}
# Ball sports: feet and wrist both move a lot, "steps" is ill-defined. Reported
# separately, never counted as either success or failure.
SPORTS = {"M", "O", "P"}


def parse(path, limit_rows=None, to_g=True):
    """Yield (subject, activity_letter, t_seconds, x, y, z) with t relative to row 0."""
    t0 = None
    n = 0
    with open(path, "r", errors="replace") as f:
        for line in f:
            line = line.strip().rstrip(";")
            if not line:
                continue
            p = line.split(",")
            if len(p) < 6:
                continue
            try:
                subj = int(p[0])
                act = p[1].strip()
                ts = int(p[2])
                x, y, z = float(p[3]), float(p[4]), float(p[5])
            except ValueError:
                continue
            if to_g:
                x, y, z = x / G, y / G, z / G
            if t0 is None:
                t0 = ts
            yield subj, act, (ts - t0) / 1e9, x, y, z
            n += 1
            if limit_rows and n >= limit_rows:
                return


def activity_of_series(path, sample=200000):
    """Which letters appear, with a sanity check on acceleration units."""
    seen, mags = {}, []
    for i, (_s, a, _t, x, y, z) in enumerate(parse(path, limit_rows=sample, to_g=False)):
        seen[a] = seen.get(a, 0) + 1
        if i % 97 == 0:
            mags.append((x * x + y * y + z * z) ** 0.5)
    med = sorted(mags)[len(mags) // 2] if mags else 0.0
    return seen, med


def segments(path, gap_s=1.5, min_s=5.0, to_g=True):
    """Contiguous labelled runs: dicts with subj, act, t[], x[], y[], z[]."""
    cur, out = None, []
    for subj, act, t, x, y, z in parse(path, to_g=to_g):
        if cur is None or cur["act"] != act or (t - cur["t"][-1]) > gap_s:
            if cur and cur["t"][-1] - cur["t"][0] >= min_s:
                out.append(cur)
            cur = dict(subj=subj, act=act, t=[], x=[], y=[], z=[])
        cur["t"].append(t)
        cur["x"].append(x)
        cur["y"].append(y)
        cur["z"].append(z)
    if cur and cur["t"][-1] - cur["t"][0] >= min_s:
        out.append(cur)
    return out
