#!/usr/bin/env python3
"""Send accelerometer data to a step-counting endpoint and print the answer.

    ./client.py --url http://127.0.0.1:8080 walk.csv          # one POST, one JSON
    ./client.py --url http://127.0.0.1:8080 --follow cap.csv   # tail a file, live
    ./client.py --url http://127.0.0.1:8080 --stdin            # stream stdin live
    ./client.py --url https://host --token X walk.csv          # bearer token

Two modes:

  batch    the whole CSV goes to /steps in one POST; back come steps, cadence and
           a per-minute breakdown.
  live     rows go to /steps/stream as they appear, using HTTP chunked
           transfer-encoding so the request stays open. Results print as they
           arrive, so the count ticks up while the watch is walking.

Live mode speaks HTTP/1.1 on a socket taken from http.client, because the request
body has to stay open while the response is read — urllib cannot express that.

Declare --fs if you know the sample rate; otherwise the server infers it from the
first samples, which costs a short warm-up where nothing is counted.
"""

import argparse
import http.client
import json
import select
import signal
import sys
import time
import urllib.parse
import urllib.request

import os

HERE = os.path.dirname(os.path.abspath(__file__))


# ------------------------------------------------------------------ batch ----
def health(url, token=None, timeout=10):
    req = urllib.request.Request(url.rstrip("/") + "/health")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def steps_batch(url, path, token=None, timeout=300):
    with open(path, "rb") as f:
        body = f.read()
    req = urllib.request.Request(url.rstrip("/") + "/steps", data=body, method="POST")
    req.add_header("Content-Type", "text/csv")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


# ------------------------------------------------------------------- live ----
class Streamer:
    """A keep-open POST /steps/stream, read incrementally."""

    def __init__(self, url, token=None, fs=None, timeout=3600, immediate=False):
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("http", ""):
            raise SystemExit("live mode needs plain http://, got %r" % parts.scheme)
        host = parts.hostname or "127.0.0.1"
        port = parts.port or 80
        path = (parts.path.rstrip("/") or "") + "/steps/stream"
        query = []
        if fs:
            query.append("fs=%g" % fs)
        if immediate:
            query.append("mode=immediate")
        if query:
            path += "?" + "&".join(query)

        self.conn = http.client.HTTPConnection(host, port, timeout=timeout)
        self.conn.connect()
        self.sock = self.conn.sock
        head = ["POST %s HTTP/1.1" % path,
                "Host: %s:%d" % (host, port),
                "Content-Type: application/x-ndjson",
                "Transfer-Encoding: chunked",
                "Connection: close"]
        if token:
            head.append("Authorization: Bearer " + token)
        self.sock.sendall(("\r\n".join(head) + "\r\n\r\n").encode())
        self.reader = self.sock.makefile("rb")
        self.status, self.headers = self._read_head()
        if self.status != 200:
            raise SystemExit("endpoint said %d (%s)"
                             % (self.status, self.headers.get("content-type")))
        self.sent = 0
        self.finished = False

    def _read_head(self):
        line = self.reader.readline().decode("latin-1").strip()
        status = int(line.split()[1]) if len(line.split()) > 1 else 0
        headers = {}
        while True:
            raw = self.reader.readline()
            if raw in (b"\r\n", b"\n", b""):
                break
            k, _, v = raw.decode("latin-1").partition(":")
            headers[k.strip().lower()] = v.strip()
        return status, headers

    # -- writing ---------------------------------------------------------
    def send(self, line):
        blob = (line if isinstance(line, bytes) else line.encode()) + b"\n"
        self.sock.sendall(b"%x\r\n" % len(blob) + blob + b"\r\n")
        self.sent += len(blob)

    def finish(self):
        """Terminating chunk; safe to call twice."""
        if self.finished:
            return
        self.finished = True
        try:
            self.sock.sendall(b"0\r\n\r\n")
        except OSError:
            pass

    # -- reading ---------------------------------------------------------
    def read_available(self, wait=0.0):
        """Result objects that are ready now (or within `wait` seconds)."""
        out = []
        while True:
            r, _, _ = select.select([self.reader], [], [], wait if not out else 0)
            if not r:
                return out
            raw = self.reader.readline()
            if not raw:
                return out
            raw = raw.strip()
            if not raw:
                continue
            try:
                out.append(json.loads(raw.decode()))
            except json.JSONDecodeError:
                continue

    def read_until_final(self, on_result=None, timeout=30):
        deadline = time.time() + timeout
        while time.time() < deadline:
            for obj in self.read_available(wait=min(1.0, max(0.0, deadline - time.time()))):
                if on_result:
                    on_result(obj)
                if obj.get("final"):
                    return obj
        return None

    def close(self):
        self.finish()
        self.read_available(wait=0.2)
        try:
            self.reader.close()
            self.conn.close()
        except OSError:
            pass


# ------------------------------------------------------------------- input ----
def read_header(path):
    with open(path, newline="") as f:
        head = f.readline().strip().split(",")
    names = [h.strip().strip('"').lower() for h in head]
    if not {"x", "y", "z"}.issubset(names):
        raise SystemExit("%s: need columns time,x,y,z (got %s)" % (path, head))
    return names


def row_sample(names, parts):
    if len(parts) < len(names):
        return None
    col = {n: i for i, n in enumerate(names)}
    tcol = col.get("time", col.get("timestamp", col.get("ts")))
    if tcol is None:
        return None
    try:
        return (float(parts[tcol]), float(parts[col["x"]]),
                float(parts[col["y"]]), float(parts[col["z"]]))
    except (IndexError, ValueError):
        return None


def follow_csv(path, poll_s=0.25):
    """Yield samples from a CSV, then keep yielding appends."""
    names = read_header(path)
    f = open(path, newline="")
    f.readline()
    while True:
        line = f.readline()
        if not line:
            time.sleep(poll_s)
            continue
        s = row_sample(names, line.strip().split(","))
        if s:
            yield s


def csv_samples(path):
    names = read_header(path)
    with open(path, newline="") as f:
        f.readline()
        for line in f:
            s = row_sample(names, line.strip().split(","))
            if s:
                yield s


# -------------------------------------------------------------------- main ----
def main():
    ap = argparse.ArgumentParser(description="client for a whoop-steps endpoint")
    ap.add_argument("--url", default="http://127.0.0.1:8080")
    ap.add_argument("--token", default=None)
    ap.add_argument("--fs", type=float, default=None, help="sample rate, if known")
    ap.add_argument("--immediate", action="store_true",
                    help="zero-lag mode: uses a trailing window instead of waiting "
                         "half a window (measured: 5%% median disagreement with the "
                         "batch counter instead of 0%%)")
    ap.add_argument("--follow", metavar="CSV", help="tail a CSV and stream appends")
    ap.add_argument("--stdin", action="store_true", help="stream samples from stdin")
    ap.add_argument("--every", type=int, default=25, help="progress every N samples")
    ap.add_argument("--health", action="store_true", help="just check the endpoint")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("csv", nargs="?")
    a = ap.parse_args()

    if a.health:
        print(json.dumps(health(a.url, a.token), indent=2))
        return 0

    if not a.follow and not a.stdin:
        if not a.csv:
            print("give a CSV, --follow FILE, --stdin, or --health", file=sys.stderr)
            return 2
        t0 = time.time()
        result = steps_batch(a.url, a.csv, a.token)
        result["client_elapsed_s"] = round(time.time() - t0, 3)
        print(json.dumps(result, indent=2))
        return 0

    def show(obj):
        if obj.get("final"):
            return
        n = obj.get("n", 0)
        if (obj.get("step") or n % a.every == 0) and not a.quiet:
            sys.stdout.write("\r%s" % json.dumps(
                dict(n=n, steps=obj.get("steps"), spm=obj.get("cadence_spm"))))
            sys.stdout.flush()

    # A tail has no end of file, so the way out is a signal; treat SIGTERM like
    # ctrl-c so a supervisor or `timeout` still gets the final summary.
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))

    s = Streamer(a.url, a.token, fs=a.fs, immediate=a.immediate)
    print("live -> %s (ctrl-c to finish)" % a.url, file=sys.stderr)
    try:
        if a.stdin:
            for line in sys.stdin:
                line = line.strip()
                if not line:
                    continue
                s.send(line)
                for obj in s.read_available(wait=0.01):
                    show(obj)
        else:
            for t, x, y, z in follow_csv(a.follow):
                s.send(json.dumps(dict(t=round(t, 4), x=round(x, 5),
                                       y=round(y, 5), z=round(z, 5))))
                for obj in s.read_available(wait=0.0):
                    show(obj)
    except KeyboardInterrupt:
        pass
    finally:
        s.finish()

    final = s.read_until_final(on_result=show, timeout=30)
    s.close()
    if not a.quiet:
        sys.stdout.write("\n")
    print(json.dumps(final or dict(error="no final result"), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
