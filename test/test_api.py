#!/usr/bin/env python3
"""End-to-end test of serve.py + client.py: no network, no hardware.

Runs the service in a thread on an ephemeral port and checks:

  1. /steps returns exactly what steps.py computes for the same CSV (so the HTTP
     path cannot drift from the CLI),
  2. /steps/stream produces results *while* samples are still being sent, i.e.
     streaming really is incremental and not a buffer-then-answer,
  3. the streaming total matches the stream.py counter on the same input,
  4. bad input is rejected with 400, and a token is enforced when configured,
  5. throughput, so the numbers in API.md are reproducible.

    python3 test/test_api.py
"""

import json
import math
import os
import random
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import steps as stepmod      # noqa: E402
import stream as streammod   # noqa: E402
import serve as servemod     # noqa: E402
import client as clientmod   # noqa: E402

CFG = os.path.join(ROOT, "whoop_steps.toml")


def synthetic(seconds=120, hz=25.0, cadence=1.8, walking_frac=0.66, seed=11):
    rnd = random.Random(seed)
    rows, expect = [], 0
    n = int(seconds * hz)
    for i in range(n):
        t = 1778500000.0 + i / hz
        walking = (i / hz) < seconds * walking_frac
        a = 0.55 if walking else 0.0
        ph = 2 * math.pi * cadence * (i / hz)
        z = 1.0 + a * math.sin(ph) + 0.15 * a * math.sin(2 * ph) + rnd.gauss(0, 0.05)
        y = 0.25 + 0.35 * a * math.sin(ph + 1.1) + 0.2 * math.sin(0.1 * i / hz) + rnd.gauss(0, 0.05)
        x = 0.1 + 0.30 * a * math.sin(ph + 2.2) + rnd.gauss(0, 0.05)
        rows.append((t, x, y, z))
        if walking:
            expect += cadence / hz
    return rows, int(expect)


def write_csv(path, rows):
    with open(path, "w") as f:
        f.write("time,x,y,z\n")
        for t, x, y, z in rows:
            f.write("%.4f,%.5f,%.5f,%.5f\n" % (t, x, y, z))


def start(args=()):
    httpd = servemod.serve("127.0.0.1", 0, CFG, None, 25)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    host, port = httpd.server_address[:2]
    return httpd, "http://%s:%d" % (host, port)


def main():
    ok = True
    tmp = tempfile.mkdtemp(prefix="whoopsteps-api-")
    rows, expect = synthetic()
    csv_path = os.path.join(tmp, "walk.csv")
    write_csv(csv_path, rows)

    httpd, url = start()

    # 1. batch endpoint == CLI
    t0 = time.time()
    result = clientmod.steps_batch(url, csv_path)
    batch_s = time.time() - t0
    cfg = stepmod.load_config(CFG)
    times, x, y, z = stepmod.load_csv(csv_path)
    direct = len(stepmod.count_steps(times, x, y, z, cfg)["peaks"])
    same = result["steps"] == direct
    print("batch  : http %d steps, steps.py %d steps, expect ~%d  %s"
          % (result["steps"], direct, expect, "PASS" if same else "FAIL"))
    ok &= same

    # 2 & 3. streaming is incremental, and agrees with the counter
    hz = 25.0
    per_sample_delay = 0.004                     # 250 samples/s, faster than real
    streamer = clientmod.Streamer(url, fs=hz)
    sent_at = {}
    lags_ms = []
    got_first = None
    final = None
    t_start = time.time()
    for i, (t, ax, ay, az) in enumerate(rows):
        streamer.send(json.dumps(dict(t=t, x=ax, y=ay, z=az)))
        sent_at[i] = time.time()
        for obj in streamer.read_available(wait=0.0):
            k = obj.get("n", 1) - 1
            if k in sent_at and not obj.get("final"):
                lags_ms.append((time.time() - sent_at[k]) * 1000.0)
            if obj.get("step") and got_first is None:
                got_first = (i, time.time())
        if per_sample_delay:
            time.sleep(per_sample_delay)
    streamer.finish()
    stream_elapsed = time.time() - t_start
    final = streamer.read_until_final(timeout=30)
    streamer.close()

    incremental = got_first is not None and got_first[0] < len(rows) - 1
    print("live   : first step result after %s of %d samples, %d steps total, %.1f s  %s"
          % (got_first[0] if got_first else "-", len(rows),
             final["steps"] if final else -1, stream_elapsed,
             "PASS" if incremental else "FAIL"))
    ok &= incremental

    direct_stream = streammod.count_stream(rows, cfg, fs=hz)
    agree = final is not None and final["steps"] == direct_stream["steps"]
    print("live   : server %s steps, stream.py %s steps  %s"
          % (final["steps"] if final else "-", direct_stream["steps"],
             "PASS" if agree else "FAIL"))
    ok &= agree

    drift = abs(final["steps"] - direct) / max(1, direct) * 100 if final else 100
    print("drift  : streaming vs batch on identical data: %d vs %d steps (%.1f%%)"
          % (final["steps"] if final else -1, direct, drift))
    if drift > 10:
        print("FAIL: streaming and batch disagree by more than 10%")
        ok = False
    else:
        ok &= True

    # 3b. the 100 Hz path exercises the impact-smoothing stage
    rows100, _ = synthetic(seconds=40, hz=100.0, cadence=1.8)
    csv100 = os.path.join(tmp, "walk100.csv")
    write_csv(csv100, rows100)
    res100 = clientmod.steps_batch(url, csv100)
    t100, x100, y100, z100 = stepmod.load_csv(csv100)
    batch100 = len(stepmod.count_steps(t100, x100, y100, z100, cfg)["peaks"])
    stream100 = streammod.count_stream(zip(t100, x100, y100, z100), cfg)
    d100 = abs(stream100["steps"] - batch100) / max(1, batch100) * 100
    good100 = res100["steps"] == batch100 and d100 <= 5.0
    print("100 Hz : http %d, batch %d, streaming %d (%.1f%% apart, lag %.2f s)  %s"
          % (res100["steps"], batch100, stream100["steps"], d100,
             stream100["lag_s"], "PASS" if good100 else "FAIL"))
    ok &= good100

    # 4. rejection paths
    bad = subprocess_run(["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}",
                          "-X", "POST", "--data-binary", "nope\n1,2,3\n", url + "/steps"])
    print("bad    : POST junk -> HTTP %s  %s" % (bad, "PASS" if bad == "400" else "FAIL"))
    ok &= bad == "400"

    httpd2 = servemod.serve("127.0.0.1", 0, CFG, "sekrit", 25)
    threading.Thread(target=httpd2.serve_forever, daemon=True).start()
    url2 = "http://%s:%d" % httpd2.server_address[:2]
    no_auth = subprocess_run(["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}",
                              "-X", "POST", "--data-binary", "@" + csv_path, url2 + "/steps"])
    with_auth = subprocess_run(["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}",
                                "-H", "Authorization: Bearer sekrit",
                                "-X", "POST", "--data-binary", "@" + csv_path, url2 + "/steps"])
    good = no_auth == "401" and with_auth == "200"
    print("auth   : without %s, with %s  %s"
          % (no_auth, with_auth, "PASS" if good else "FAIL"))
    ok &= good
    httpd2.shutdown()

    # 5. throughput
    print("perf   : batch %d samples in %.3f s over HTTP (%.0f samples/s)"
          % (len(rows), batch_s, len(rows) / batch_s if batch_s else 0))
    if lags_ms:
        lags_ms.sort()
        print("latency: result after sample sent: median %.1f ms, p90 %.1f ms, "
              "max %.1f ms (n=%d)"
              % (lags_ms[len(lags_ms) // 2], lags_ms[int(0.9 * (len(lags_ms) - 1))],
                 lags_ms[-1], len(lags_ms)))
    print("perf   : streaming %d samples in %.2f s (%.0f samples/s, paced at %.0f/s)"
          % (len(rows), stream_elapsed, len(rows) / stream_elapsed if stream_elapsed else 0,
             1.0 / per_sample_delay))

    httpd.shutdown()
    print("\n%s  (artefacts in %s)" % ("ALL PASS" if ok else "FAILURES", tmp))
    return 0 if ok else 1


def subprocess_run(argv):
    import subprocess
    p = subprocess.run(argv, capture_output=True, text=True)
    return p.stdout.strip()


if __name__ == "__main__":
    sys.exit(main())
