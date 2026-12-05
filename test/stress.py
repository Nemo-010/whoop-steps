#!/usr/bin/env python3
"""Stress measurements for the counter, so the README numbers are real.

Not a pass/fail suite: this prints what the counter does on inputs that are
less kind than a pure sine, so the tolerances in test_pipeline.py stay honest.

    ./test/stress.py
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
sys.path.insert(0, ROOT)


def write_jsonl(path, seconds, hz=25.0, cadence=1.8, jitter=0.0, amp_var=0.0,
                noise=0.05, seed=5, drop=0.0, walking_frac=1.0):
    """Irregular walk: stride period jitters, amplitude wanders, samples drop."""
    rnd = random.Random(seed)
    n = int(seconds * hz)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    steps = 0
    phase = 0.0
    cur_period = 1.0 / cadence
    with open(path, "w") as f:
        for i in range(n):
            t = i / hz
            walking = t < seconds * walking_frac
            if walking:
                if i % int(hz) == 0:
                    cur_period = (1.0 / cadence) * (1.0 + jitter * (rnd.random() * 2 - 1))
                phase += 2 * math.pi * (1.0 / hz) / cur_period
                if phase >= 2 * math.pi:
                    phase -= 2 * math.pi
                    steps += 1
                mod = 1.0 + amp_var * math.sin(0.05 * t)
                a = 0.55 * mod
            else:
                a = 0.0
            if drop and rnd.random() < drop:
                continue
            z = 1.0 + a * math.sin(phase) + rnd.gauss(0, noise)
            y = 0.25 + 0.35 * a * math.sin(phase + 1.1) + rnd.gauss(0, noise)
            x = 0.1 + 0.30 * a * math.sin(phase + 2.2) + rnd.gauss(0, noise)
            f.write(json.dumps({"ts": round(1778500000 + t, 4), "x": round(x, 5),
                                "y": round(y, 5), "z": round(z, 5)}) + "\n")
    return steps


def count(tmp, name, jsonl):
    csvp = os.path.join(tmp, name + ".csv")
    subprocess.run([PY, os.path.join(ROOT, "jsonl2csv.py"), jsonl, "-o", csvp],
                   capture_output=True, check=True)
    t0 = time.time()
    subprocess.run([PY, os.path.join(ROOT, "steps.py"), csvp, "--config", TOML,
                    "--out", tmp], capture_output=True, check=True)
    dt = time.time() - t0
    return json.load(open(os.path.join(tmp, name + "-summary.json"))), dt


def main():
    tmp = tempfile.mkdtemp(prefix="whoopsteps-stress-")
    rows = []

    cases = [
        ("clean 1.8 Hz", dict(cadence=1.8)),
        ("stride jitter 15%", dict(cadence=1.8, jitter=0.15)),
        ("amp wander 30%", dict(cadence=1.8, amp_var=0.30)),
        ("noise 0.12 g", dict(cadence=1.8, noise=0.12)),
        ("noise 0.20 g", dict(cadence=1.8, noise=0.20)),
        ("5% samples dropped", dict(cadence=1.8, drop=0.05)),
        ("half walk, half still", dict(cadence=1.8, walking_frac=0.5)),
    ]
    for name, kw in cases:
        j = os.path.join(tmp, name.replace(" ", "_") + ".jsonl")
        expect = write_jsonl(j, 600, **kw)
        s, dt = count(tmp, name.replace(" ", "_"), j)
        err = (s["steps"] - expect) / expect * 100 if expect else 0.0
        rows.append((name, expect, s["steps"], err, dt))
        print("%-24s expected %4d  got %4d  %+6.2f%%" % (name, expect, s["steps"], err))

    # 24 h of walking at 25 Hz: 2.16 M samples, to show the cost
    j = os.path.join(tmp, "day.jsonl")
    expect = write_jsonl(j, 86400, cadence=1.8, jitter=0.1, noise=0.08)
    s, dt = count(tmp, "day", j)
    print("%-24s expected %6d  got %6d  %+6.2f%%  (%.1fs for 2.16M samples)"
          % ("24 h walk", expect, s["steps"], (s["steps"] - expect) / expect * 100, dt))

    print("\nmeasurements above are reproduced by ./test/stress.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
