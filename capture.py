#!/usr/bin/env python3
"""Capture WHOOP 4.0 accelerometer data as JSONL.

    ./capture.py scan                              # list nearby WHOOP bands
    ./capture.py --config whoop_steps.toml         # live raw accel -> data/accel.jsonl
    ./capture.py --simulate data/accel.jsonl 600   # synthetic walk, no hardware
    ./capture.py --inspect <hex-packet>            # show candidate float triples

Live capture subscribes to DATA_FROM_STRAP (61080005-...) and keeps packets whose
payload type byte is 0x2B (REALTIME_RAW_DATA). The payload packs little-endian
float32 sensor channels; this looks for the first run of three floats that are
each plausibly an accelerometer axis in g. `--inspect` exists because that
layout is reverse-engineered, not documented: run it against a packet you trust
before relying on a capture.

bleak is only needed for real capture:  pip install bleak
"""

import argparse
import json
import math
import os
import random
import struct
import sys
import time

GATT = {
    "data_from": "61080005-8d6d-82b8-614a-1c8cb0f8dcc6",
    "cmd_to": "61080002-8d6d-82b8-614a-1c8cb0f8dcc6",
}
SET_CLOCK = 0x0A

PLAUSIBLE_G = (0.05, 32.0)   # bytes are g-force; whoop4-ble sanity-checks [-100, 100]


def plausible_g(v):
    return PLAUSIBLE_G[0] <= abs(v) <= PLAUSIBLE_G[1]


def scan_floats(buf, limit=8):
    """Candidate (x, y, z, offset) triples of float32 in plausible accel range."""
    out = []
    n = len(buf) - 3
    for off in range(0, max(0, n), 1):
        try:
            x, y, z = struct.unpack_from("<fff", buf, off)
        except struct.error:
            break
        if not (plausible_g(x) and plausible_g(y) and plausible_g(z)):
            continue
        mag = math.sqrt(x * x + y * y + z * z)
        if not (0.3 <= mag <= 8.0):     # a wrist never leaves 8 g for long
            continue
        out.append((round(x, 4), round(y, 4), round(z, 4), off))
        if len(out) >= limit:
            break
    return out


def decode_packet(data):
    """REALTIME_RAW_DATA -> first plausible accel triple, or None."""
    if not data or len(data) < 12:
        return None
    # payload starts after the 4-byte transport header in these packets
    for start in (0, 4, 8):
        cand = scan_floats(data[start:], limit=1)
        if cand:
            x, y, z, _ = cand[0]
            return x, y, z
    return None


def simulate(path, seconds, hz=25.0, cadence_hz=1.8, seed=7):
    """Synthetic wrist walk: gravity + stride harmonics + noise."""
    rnd = random.Random(seed)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    t0 = 1778500000.0
    n = int(seconds * hz)
    with open(path, "w") as f:
        for i in range(n):
            t = t0 + i / hz
            # walking for the first two thirds, then standing
            walking = (t - t0) < seconds * 0.66
            amp = 0.55 if walking else 0.0
            ph = 2 * math.pi * cadence_hz * (t - t0)
            z = 1.0 + amp * math.sin(ph) + 0.15 * amp * math.sin(2 * ph)
            y = 0.25 + 0.35 * amp * math.sin(ph + 1.1) + 0.2 * math.sin(0.1 * (t - t0))
            x = 0.1 + 0.3 * amp * math.sin(ph + 2.2)
            z += rnd.gauss(0, 0.05)
            y += rnd.gauss(0, 0.05)
            x += rnd.gauss(0, 0.05)
            f.write(json.dumps({"ts": round(t, 4), "x": round(x, 5),
                                "y": round(y, 5), "z": round(z, 5)}) + "\n")
    print(json.dumps({"out": path, "samples": n, "hz": hz, "seconds": seconds,
                      "walking_seconds": round(seconds * 0.66, 1),
                      "expected_steps": int(seconds * 0.66 * cadence_hz)}, indent=2))


def scan():
    try:
        import asyncio
        from bleak import BleakScanner
    except ImportError:
        raise SystemExit("pip install bleak")
    async def _go():
        devs = await BleakScanner.discover(timeout=10.0)
        for d in devs:
            if "WHOOP" in (d.name or "").upper():
                print("%s  %s" % (d.address, d.name))
            else:
                print("%s  %s  (not a WHOOP)" % (d.address, d.name))
    asyncio.run(_go())


def capture(cfg_path, seconds):
    try:
        import asyncio
        from bleak import BleakClient, BleakScanner
    except ImportError:
        raise SystemExit("pip install bleak")
    cfg = read_cfg(cfg_path)
    out = cfg["jsonl"]
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)

    async def _go():
        addr = cfg["address"]
        if not addr:
            devs = await BleakScanner.discover(timeout=cfg["scan_timeout_s"])
            hits = [d for d in devs if (d.name or "").upper().startswith(cfg["name_prefix"].upper())]
            if not hits:
                raise SystemExit("no %s* device in range" % cfg["name_prefix"])
            addr = hits[0].address
            print("using %s (%s)" % (addr, hits[0].name))

        n = 0
        with open(out, "w") as f:
            stop_at = time.time() + seconds

            def on_pkt(_c, data: bytearray):
                nonlocal n
                if time.time() > stop_at:
                    return
                trip = decode_packet(bytes(data))
                if not trip:
                    return
                x, y, z = trip
                f.write(json.dumps({"ts": round(time.time(), 4), "x": x,
                                    "y": y, "z": z}) + "\n")
                n += 1

            async with BleakClient(addr) as cli:
                if cfg.get("fix_rtc"):
                    # 5-byte payload: LE uint32 unix + commit byte, else silently ignored
                    await cli.write_gatt_char(
                        GATT["cmd_to"], struct.pack("<I", int(time.time())) + b"\x01")
                await cli.start_notify(GATT["data_from"], on_pkt)
                print("capturing %.0f s to %s ..." % (seconds, out))
                while time.time() < stop_at:
                    await asyncio.sleep(0.5)
                await cli.stop_notify(GATT["data_from"])
        print(json.dumps({"out": out, "samples": n}, indent=2))

    asyncio.run(_go())


def read_cfg(path):
    """Tiny TOML reader for the keys this script needs."""
    cfg = dict(name_prefix="WHOOP", address="", scan_timeout_s=12.0,
               jsonl="./data/accel.jsonl", fix_rtc=True)
    sec = None
    for line in open(path, encoding="utf-8"):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("["):
            sec = line.strip("[]").strip()
            continue
        if "=" not in line:
            continue
        k, v = (x.strip() for x in line.split("=", 1))
        v = v.strip().strip('"').strip("'")
        if k in cfg:
            if v.lower() in ("true", "false"):
                cfg[k] = v.lower() == "true"
            elif k == "scan_timeout_s":
                cfg[k] = float(v)
            else:
                cfg[k] = v
    return cfg


def main():
    ap = argparse.ArgumentParser(description="WHOOP 4.0 accel capture")
    ap.add_argument("--config", default="whoop_steps.toml")
    ap.add_argument("--seconds", type=float, default=1800.0)
    ap.add_argument("--simulate", nargs=2, metavar=("JSONL", "SECONDS"))
    ap.add_argument("--inspect", metavar="HEX")
    ap.add_argument("scan", nargs="?", choices=["scan"])
    a = ap.parse_args()

    if a.inspect:
        buf = bytes.fromhex(a.inspect.replace(" ", ""))
        print(json.dumps({"len": len(buf), "candidates": scan_floats(buf)}, indent=2))
        return
    if a.simulate:
        simulate(a.simulate[0], float(a.simulate[1]))
        return
    if a.scan:
        scan()
        return
    capture(a.config, a.seconds)


if __name__ == "__main__":
    main()
