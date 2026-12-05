#!/usr/bin/env python3
"""End-to-end check of the whoop-steps pipeline, no hardware needed.

  1. synthetic wrist walk, 1.8 Hz cadence   -> counted within 3% of truth
  2. slow walk (1.2 Hz) and brisk (2.4 Hz)  -> still within 5%
  3. five minutes standing still            -> zero
  4. a wrist without a stride (sway only)   -> zero
  5. historical drain at 2 Hz               -> flagged unusable, not miscounted
  6. one hour at 25 Hz                      -> reports wall time for the counter

Everything is generated, so the numbers are a property of the code, not a claim
about any particular band's firmware.
"""

import json
import math
import os
import random
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PY = sys.executable
TOML = os.path.join(ROOT, "whoop_steps.toml")


def run(args, expect_fail=False):
    p = subprocess.run(args, capture_output=True, text=True)
    if p.returncode != 0 and not expect_fail:
        print(p.stdout)
        print(p.stderr)
        raise SystemExit("failed: %s" % " ".join(args))
    return p


def sim(jsonl, seconds, hz=25.0, cadence=1.8, walking_frac=1.0, amp=0.55,
        sway=0.2, seed=11, noise=0.05):
    """Synthetic wrist capture. Returns (expected_steps, walking_seconds)."""
    rnd = random.Random(seed)
    n = int(seconds * hz)
    os.makedirs(os.path.dirname(jsonl) or ".", exist_ok=True)
    with open(jsonl, "w") as f:
        for i in range(n):
            t = i / hz
            walking = t < seconds * walking_frac
            a = amp if walking else 0.0
            ph = 2 * math.pi * cadence * t
            z = 1.0 + a * math.sin(ph) + 0.15 * a * math.sin(2 * ph) + rnd.gauss(0, noise)
            y = 0.25 + 0.35 * a * math.sin(ph + 1.1) + sway * math.sin(0.1 * t) + rnd.gauss(0, noise)
            x = 0.1 + 0.30 * a * math.sin(ph + 2.2) + rnd.gauss(0, noise)
            f.write(json.dumps({"ts": round(1778500000 + t, 4), "x": round(x, 5),
                                "y": round(y, 5), "z": round(z, 5)}) + "\n")
    walk_s = seconds * walking_frac
    return int(walk_s * cadence), walk_s


def drain_jsonl(path, seconds):
    """Historical-style records: 1 per second, 2 accel samples each."""
    rnd = random.Random(3)
    t0 = 1778500000
    with open(path, "w") as f:
        for s in range(int(seconds)):
            for k in (0, 1):
                t = t0 + s + 0.5 * k
                ph = 2 * math.pi * 1.8 * (t - t0)
                z = 1.0 + 0.55 * math.sin(ph) + rnd.gauss(0, 0.05)
                f.write(json.dumps({"timestamp": int(t),
                                    "sub_second": int((t % 1) * 32768),
                                    "accel": [0.1, 0.25, round(z, 5)],
                                    "hr": 62}) + "\n")


def pipeline(tmp, name, jsonl):
    csvp = os.path.join(tmp, name + ".csv")
    conv = run([PY, os.path.join(ROOT, "jsonl2csv.py"), jsonl, "-o", csvp])
    t0 = time.time()
    run([PY, os.path.join(ROOT, "steps.py"), csvp, "--config", TOML, "--out", tmp])
    return json.load(open(os.path.join(tmp, name + "-summary.json"))), time.time() - t0, json.loads(conv.stdout)


def main():
    tmp = tempfile.mkdtemp(prefix="whoopsteps-")
    ok = True

    cases = [
        ("walk", dict(seconds=600, cadence=1.8), 3.0),
        ("slow", dict(seconds=600, cadence=1.2), 5.0),
        ("brisk", dict(seconds=600, cadence=2.4), 5.0),
    ]
    for name, kw, tol in cases:
        j = os.path.join(tmp, name + ".jsonl")
        expect, _ = sim(j, **kw)
        s, secs, _ = pipeline(tmp, name, j)
        err = abs(s["steps"] - expect) / max(1, expect) * 100
        good = err <= tol
        print("%-6s: expected %4d  got %4d  error %5.2f%%  (%4.1fs)  %s"
              % (name, expect, s["steps"], err, secs, "PASS" if good else "FAIL"))
        ok &= good

    j = os.path.join(tmp, "still.jsonl")
    sim(j, 300, walking_frac=0.0)
    s, _, _ = pipeline(tmp, "still", j)
    good = s["steps"] == 0
    print("still : expected    0  got %4d  %s" % (s["steps"], "PASS" if good else "FAIL"))
    ok &= good

    j = os.path.join(tmp, "sway.jsonl")
    sim(j, 300, cadence=1.8, amp=0.02, sway=0.4)   # arm swaying, no stride
    s, _, _ = pipeline(tmp, "sway", j)
    good = s["steps"] == 0
    print("sway  : expected    0  got %4d  %s" % (s["steps"], "PASS" if good else "FAIL"))
    ok &= good

    j = os.path.join(tmp, "drain.jsonl")
    drain_jsonl(j, 300)
    s, _, conv = pipeline(tmp, "drain", j)
    flagged = conv["mean_rate_hz"] < 8 and bool(conv["warning"])
    print("drain : %d samples, %.2f Hz, flagged=%s, steps=%d  %s"
          % (conv["samples"], conv["mean_rate_hz"], flagged, s["steps"],
             "PASS" if flagged else "FAIL"))
    ok &= flagged

    j = os.path.join(tmp, "hour.jsonl")
    expect, _ = sim(j, 3600)
    s, secs, _ = pipeline(tmp, "hour", j)
    err = abs(s["steps"] - expect) / expect * 100
    good = err <= 3
    print("hour  : expected %5d  got %5d  error %5.2f%%  counter %5.1fs for 90k samples  %s"
          % (expect, s["steps"], err, secs, "PASS" if good else "FAIL"))
    ok &= good

    print("\n%s  (artefacts in %s)" % ("ALL PASS" if ok else "FAILURES", tmp))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
