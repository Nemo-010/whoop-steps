#!/usr/bin/env python3
"""HTTP service: POST accelerometer samples, get a step count back.

    ./serve.py                          # http://127.0.0.1:8080
    ./serve.py --port 9000 --token sekrit
    curl -s -X POST --data-binary @walk.csv http://127.0.0.1:8080/steps
    ./client.py --url http://127.0.0.1:8080 walk.csv

Endpoints
---------
GET  /health            liveness, version, whether a token is required
GET  /config            the counter's gates, so a client can show them
POST /steps             whole CSV in the body  -> JSON summary
POST /steps/stream      NDJSON or CSV lines in -> NDJSON results out, incrementally

/steps accepts `text/csv` with columns time,x,y,z (time may be called timestamp or
ts; extra columns are ignored). It runs the batch counter, so its answer is
identical to `steps.py` on the same file.

/steps/stream is for live data: send one sample per line as JSON
`{"t": .., "x": .., "y": .., "z": ..}` or as `t,x,y,z`, and read results as they
happen. The response is newline-delimited JSON, one object per step closure or
per `--emit-every` samples, ending with `{"final": true, ...}`. Request bodies may
use chunked transfer-encoding, which is what `client.py --follow` does.

Deliberately dumb and local by default: binds 127.0.0.1, no auth unless --token is
given, one process, threads only. It is a measuring instrument, not a product.
"""

import argparse
import csv
import io
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import steps as stepmod      # noqa: E402
import stream as streammod   # noqa: E402

VERSION = "1.0.0"
DEFAULT_CONFIG = os.path.join(HERE, "whoop_steps.toml")


def csv_summary(text, cfg):
    """Batch count: exactly steps.count_steps, so it matches the CLI."""
    reader = csv.DictReader(io.StringIO(text))
    times, x, y, z = stepmod.parse_rows(reader, reader.fieldnames, source="<request>")
    if len(times) < 3:
        raise ValueError("need at least 3 usable rows, got %d" % len(times))
    r = stepmod.count_steps(times, x, y, z, cfg)
    rows = stepmod.per_minute(r["peaks"], r["times"])
    span = r["times"][-1] - r["times"][0] if r["times"] else 0.0
    return dict(
        steps=len(r["peaks"]),
        fs_hz=round(r["fs"], 3),
        duration_s=round(span, 3),
        samples=len(times),
        cadence_spm=round(max([c for _, _, c in rows]) if rows else 0.0, 1),
        steps_per_hour=round(len(r["peaks"]) / (span / 3600.0), 1) if span > 0 else 0.0,
        per_minute=[dict(t=round(t, 3), steps=s, cadence_spm=c) for t, s, c in rows],
    )


class BodyReader:
    """Read a request body line by line, with or without chunked encoding."""

    def __init__(self, handler, max_bytes=64 << 20):
        self.h = handler
        self.max_bytes = max_bytes
        self.total = 0
        self.chunked = "chunked" in (handler.headers.get("Transfer-Encoding") or "").lower()
        self.remaining = 0 if self.chunked else int(handler.headers.get("Content-Length") or 0)

    def _raw(self, n):
        data = self.h.rfile.read(n)
        if data:
            self.total += len(data)
            if self.total > self.max_bytes:
                raise ValueError("request body over %d bytes" % self.max_bytes)
        return data

    def read(self, n=65536):
        """Up to n bytes, b'' at end of body."""
        if self.chunked:
            if self.remaining <= 0:
                line = self.h.rfile.readline().strip()
                if not line:
                    return b""
                size = int(line.split(b";")[0], 16)
                if size == 0:
                    self.h.rfile.readline()          # trailing CRLF
                    return b""
                self.remaining = size
            data = self._raw(min(n, self.remaining))
            self.remaining -= len(data)
            if self.remaining == 0:
                self.h.rfile.read(2)                 # CRLF after the chunk
            return data
        if self.remaining <= 0:
            return b""
        data = self._raw(min(n, self.remaining))
        self.remaining -= len(data)
        return data

    def lines(self):
        buf = b""
        while True:
            data = self.read()
            if not data:
                break
            buf += data
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                line = line.strip()
                if line:
                    yield line.decode("utf-8", "replace")
        if buf.strip():
            yield buf.strip().decode("utf-8", "replace")


def parse_sample(line):
    """One input line -> (t, x, y, z), or None if it carries no sample."""
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    if line[0] == "{":
        try:
            o = json.loads(line)
        except json.JSONDecodeError:
            return None
        t = o.get("t", o.get("time", o.get("timestamp", o.get("ts"))))
        if t is None:
            return None
        a = o.get("accel")
        if a is not None and len(a) >= 3:
            return t, a[0], a[1], a[2]
        if all(k in o for k in ("x", "y", "z")):
            return t, o["x"], o["y"], o["z"]
        return None
    parts = line.replace(";", " ").replace(",", " ").split()
    if len(parts) < 4:
        return None
    try:
        return float(parts[0]), float(parts[1]), float(parts[2]), float(parts[3])
    except ValueError:
        return None


class Handler(BaseHTTPRequestHandler):
    server_version = "whoop-steps/" + VERSION
    protocol_version = "HTTP/1.1"

    # set by serve()
    cfg = None
    token = None
    emit_every = 25

    # -- helpers ---------------------------------------------------------
    def _json(self, code, obj=None, extra_headers=None):
        body = b"" if obj is None else json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _reject(self, code, obj):
        """Error responses must not leave an unread body on a keep-alive socket:
        the body would be parsed as the next request line."""
        self.close_connection = True
        self._json(code, obj, extra_headers={"Connection": "close"})

    def _authorised(self):
        if not self.token:
            return True
        got = self.headers.get("Authorization") or ""
        if got.startswith("Bearer "):
            got = got[7:]
        if got == self.token:
            return True
        self._reject(401, dict(error="unauthorised",
                               hint="send Authorization: Bearer <token>"))
        return False

    def log_message(self, fmt, *a):       # quieter: one line, no reverse DNS
        sys.stderr.write("%s %s\n" % (self.address_string(), fmt % a))

    # -- routes ----------------------------------------------------------
    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/health":
            self._json(200, dict(ok=True, service="whoop-steps", version=VERSION,
                                 auth=bool(self.token)))
        elif path == "/config":
            self._json(200, dict(version=VERSION, gates=self.cfg,
                                 endpoints=["/health", "/config", "/steps", "/steps/stream"]))
        elif path == "/":
            self._json(200, dict(service="whoop-steps", version=VERSION,
                                 endpoints=["/health", "/config", "/steps", "/steps/stream"]))
        else:
            self._json(404, dict(error="not found", path=path))

    def do_POST(self):
        if not self._authorised():
            return
        path, _, query = self.path.partition("?")
        if path == "/steps":
            return self._post_batch(query)
        if path == "/steps/stream":
            return self._post_stream(query)
        self._json(404, dict(error="not found", path=path))

    def _post_batch(self, query):
        reader = BodyReader(self)
        try:
            body = b"".join(iter(lambda: reader.read(), b""))
        except ValueError as e:
            return self._reject(413, dict(error=str(e)))
        if not body:
            return self._reject(400, dict(error="empty body",
                                          expected="text/csv time,x,y,z"))
        try:
            result = csv_summary(body.decode("utf-8", "replace"), self.cfg)
        except SystemExit as e:                  # steps.parse_rows raises SystemExit
            return self._reject(400, dict(error=str(e)))
        except ValueError as e:
            return self._reject(400, dict(error=str(e)))
        result["service"] = "whoop-steps"
        result["version"] = VERSION
        self._json(200, result)

    def _post_stream(self, query):
        fs = None
        for kv in query.split("&"):
            if kv.startswith("fs="):
                try:
                    fs = float(kv[3:])
                except ValueError:
                    return self._reject(400, dict(error="fs must be a number"))
        # No Content-Length: the client reads until EOF, which is what makes
        # incremental responses possible without chunked encoding.
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

        immediate = "immediate=1" in query or "mode=immediate" in query
        counter = streammod.StreamingCounter(self.cfg, fs=fs, immediate=immediate)
        reader = BodyReader(self)
        n_in = n_emit = 0
        try:
            for line in reader.lines():
                sample = parse_sample(line)
                if sample is None:
                    continue
                n_in += 1
                st = counter.update(*sample)
                if st.get("step") or (n_in % self.emit_every == 0):
                    self.wfile.write((json.dumps(dict(
                        n=n_in, step=bool(st.get("step")), steps=st["steps"],
                        cadence_spm=round(st.get("cadence_spm") or 0.0, 1),
                        fs=st.get("fs"), lag_s=round(counter.lag_s, 3))) + "\n").encode())
                    self.wfile.flush()
                    n_emit += 1
            counter.flush()
            final = counter.summary()
            final.update(final=True, emitted=n_emit)
            self.wfile.write((json.dumps(final) + "\n").encode())
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:                    # noqa: BLE001
            import traceback
            traceback.print_exc()
            try:
                self.wfile.write((json.dumps(dict(error=str(e), final=True)) + "\n").encode())
                self.wfile.flush()
            except OSError:
                pass


def serve(host, port, cfg_path, token, emit_every):
    cfg = stepmod.load_config(cfg_path)
    Handler.cfg = cfg
    Handler.token = token
    Handler.emit_every = max(1, emit_every)
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    return httpd


def main():
    ap = argparse.ArgumentParser(description="step counting over HTTP")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--config", default=DEFAULT_CONFIG)
    ap.add_argument("--token", default=None, help="require Authorization: Bearer <token>")
    ap.add_argument("--emit-every", type=int, default=25,
                    help="in /steps/stream, also emit a heartbeat every N samples")
    a = ap.parse_args()

    httpd = serve(a.host, a.port, a.config, a.token, a.emit_every)
    host, port = httpd.server_address[:2]
    print(json.dumps(dict(listening="http://%s:%d" % (host, port), auth=bool(a.token),
                          endpoints=["/health", "/config", "/steps", "/steps/stream"])))
    sys.stdout.flush()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
