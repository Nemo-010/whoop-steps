#!/usr/bin/env python3
"""Turn a whoop4-ble JSONL capture into a uniform CSV for steps.py.

Two producers, both handled:

  live raw  (REALTIME_RAW_DATA, 0x2B)
      {"ts": 1778500000.123, "x": 0.53, "y": 0.32, "z": 0.80}
      {"ts": 1778500000.143, "accel": [0.53, 0.32, 0.80]}

  historical drain (HISTORICAL_DATA, 0x2F), ~1 Hz records:
      {"timestamp": 1778500000, "sub_second": 16384, "accel": [x, y, z], "hr": 62}
      sub_second is a 32768 Hz tick counter inside the current second. The band
      stores only two accelerometer samples per record (bytes 33-44, 49-60), so
      this materialises as <= 2 Hz. It cannot resolve a ~1.8 Hz stride: use it
      for HR/RR and the live raw stream for steps.

    ./jsonl2csv.py data/accel.jsonl -o data/accel.csv --format actipy
"""

import argparse
import csv
import json
import sys

SUBSECOND_HZ = 32768.0


def samples(path):
    """Yield (t_seconds, x, y, z) from either JSONL shape."""
    n_bad = 0
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if not line:
            continue
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            n_bad += 1
            continue
        t = r.get("ts", r.get("timestamp", r.get("t")))
        if t is None:
            n_bad += 1
            continue
        if "sub_second" in r and "ts" not in r:
            t = float(t) + float(r["sub_second"]) / SUBSECOND_HZ
        a = r.get("accel")
        if a is None and all(k in r for k in ("x", "y", "z")):
            a = [r["x"], r["y"], r["z"]]
        if a is None or len(a) < 3:
            n_bad += 1
            continue
        yield (float(t), float(a[0]), float(a[1]), float(a[2]))
    if n_bad:
        print("jsonl2csv: skipped %d line(s) without usable accel" % n_bad, file=sys.stderr)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("jsonl")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--format", choices=["plain", "actipy"], default="actipy",
                    help="actipy = ISO8601 time column, the shape actipy/stepcount expect")
    ap.add_argument("--tz-offset", type=float, default=0.0,
                    help="seconds to add to the band's UTC timestamps")
    a = ap.parse_args()

    rows = []
    for t, x, y, z in samples(a.jsonl):
        rows.append((t + a.tz_offset, x, y, z))
    if not rows:
        raise SystemExit("%s: no accel samples" % a.jsonl)
    rows.sort(key=lambda r: r[0])

    t0 = rows[0][0]
    dts = [b[0] - a2[0] for a2, b in zip(rows, rows[1:]) if b[0] > a2[0]]
    rate = (1.0 / (sum(dts) / len(dts))) if dts else 0.0

    with open(a.out, "w", newline="") as f:
        w = csv.writer(f)
        if a.format == "actipy":
            w.writerow(["time", "x", "y", "z"])
            for t, x, y, z in rows:
                iso = ("%.3f" % t)
                w.writerow([iso, "%.5f" % x, "%.5f" % y, "%.5f" % z])
        else:
            w.writerow(["time", "x", "y", "z"])
            for t, x, y, z in rows:
                w.writerow(["%.4f" % (t - t0), "%.5f" % x, "%.5f" % y, "%.5f" % z])

    print(json.dumps({
        "out": a.out,
        "samples": len(rows),
        "mean_rate_hz": round(rate, 2),
        "span_s": round(rows[-1][0] - rows[0][0], 1),
        "warning": ("<= 2 Hz source: too slow for step detection, expect 0 steps"
                    if rate < 8 else None),
    }, indent=2))


if __name__ == "__main__":
    main()
