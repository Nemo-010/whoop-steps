#!/usr/bin/env python3
"""Pull the wrist IMU out of PAMAP2 as aligned CSV.

    ./pamap2csv.py PAMAP2_Dataset/Protocol/subject101.dat -o data/s101.csv
    ./pamap2csv.py PAMAP2_Dataset/Protocol --outdir data     # every subject

Output columns: time,activity,ax,ay,az,gx,gy,gz  (g and rad/s, 100 Hz)
which is exactly what steps.py wants for ax/ay/az; the gyro columns are extra.
"""

import argparse
import csv
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pamap2  # noqa: E402


def convert(src, dst):
    n = 0
    with open(dst, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time", "activity", "x", "y", "z", "gx", "gy", "gz"])
        for ts, act, ax, ay, az, gx, gy, gz in pamap2.parse(src):
            w.writerow(["%.4f" % ts, act, "%.5f" % ax, "%.5f" % ay, "%.5f" % az,
                        "%.5f" % gx, "%.5f" % gy, "%.5f" % gz])
            n += 1
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("-o", "--out")
    ap.add_argument("--outdir")
    a = ap.parse_args()

    if os.path.isdir(a.src):
        outdir = a.outdir or "data"
        os.makedirs(outdir, exist_ok=True)
        for fn in sorted(os.listdir(a.src)):
            if not fn.endswith(".dat"):
                continue
            dst = os.path.join(outdir, os.path.splitext(fn)[0] + ".csv")
            n = convert(os.path.join(a.src, fn), dst)
            print("%s  %d rows" % (dst, n), file=sys.stderr)
    else:
        dst = a.out or os.path.splitext(a.src)[0] + ".csv"
        os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
        n = convert(a.src, dst)
        print("%s  %d rows" % (dst, n))


if __name__ == "__main__":
    main()
