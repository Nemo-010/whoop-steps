# API: count steps over HTTP, live

Two files, standard library only: `serve.py` (the endpoint) and `client.py` (the
caller). Built so a PowerShell script, a curl, or anything that speaks HTTP can
turn accelerometer samples into a step count — batch, or sample by sample as they
arrive.

```sh
python3 serve.py                      # http://127.0.0.1:8080
python3 client.py walk.csv            # POST a file, get JSON back
python3 client.py --follow cap.csv    # tail a capture, watch the count tick up
curl -s -X POST --data-binary @walk.csv http://127.0.0.1:8080/steps
```

## Endpoints

| method | path | body | answer |
|---|---|---|---|
| GET | `/health` | — | `{"ok":true,"version":..,"auth":bool}` |
| GET | `/config` | — | the counter's gates, so a caller can show them |
| POST | `/steps` | whole CSV (`text/csv`) | one JSON summary |
| POST | `/steps/stream` | NDJSON or CSV lines, may be chunked | NDJSON, one line per event, ending with `final` |

### POST /steps

CSV with columns `time,x,y,z` (time may be `timestamp` or `ts`; extra columns are
ignored). `;`-terminated WISDM-style lines work too.

```json
{
  "steps": 143, "fs_hz": 25.0, "duration_s": 119.96, "samples": 3000,
  "cadence_spm": 108.0, "steps_per_hour": 4291.4,
  "per_minute": [{"t": 1778500000.0, "steps": 108, "cadence_spm": 108.0}, ...],
  "service": "whoop-steps", "version": "1.0.0"
}
```

This runs the same `steps.count_steps` as the CLI, so the HTTP answer and the file-
based answer cannot drift apart. `test/test_api.py` asserts equality.

### POST /steps/stream

One sample per line, either JSON

```json
{"t": 1778500000.04, "x": 0.16, "y": 0.39, "z": 1.28}
```

or bare CSV `t,x,y,z`. Send it with `Transfer-Encoding: chunked` and keep the
request open; the response streams back as events happen:

```json
{"n": 7, "step": true, "steps": 1, "cadence_spm": 0.0, "fs": 25.0, "lag_s": 0.52}
{"n": 25, "step": false, "steps": 2, "cadence_spm": 107.1, "fs": 25.0, "lag_s": 0.52}
{"steps": 143, "raw_steps": 146, "duration_s": 119.9, "fs": 25.0, "lag_s": 0.52,
 "samples": 3000, "rejected": 0, "cadence_spm": 107.1, "per_minute": [...], "final": true}
```

Query parameters: `fs=25` declares the sample rate (otherwise it is inferred from
the first 64 intervals, and samples before that are not counted), and
`mode=immediate` picks the zero-lag variant described below.

## What "live" costs: a measured 0.52 s of lag

The batch counter removes gravity with a **centred** 1 s moving mean, which needs
future samples. A streaming counter therefore has two honest options:

| mode | lag | agreement with batch (WISDM watch data, 51 segments) |
|---|---|---|
| `centred` (default) | 0.52 s at 25 Hz, 0.56 s at 100 Hz | **median 0.00 %**, p90 19 % |
| `immediate` | 0 s | median 5.0 %, mean 42 % |

Immediate mode uses a trailing mean, which lags the signal and leaves a slow
component in the high-passed signal. On real wrist data that inflates steps on hand
activity — tooth brushing went from 10 to 96 steps/min against the batch counter —
so it invents steps rather than delaying them. Half a second late is the better
trade, and it is what the service does by default. `test/test_stream_vs_batch.py`
reproduces both columns:

```sh
WISDM_DIR=wisdm-dataset python3 test/test_stream_vs_batch.py
```

On synthetic input the two agree to 0.7 % (143 vs 142 steps over 2 minutes) and at
100 Hz to 4.2 % (48 vs 46 over 40 s), where the impact-smoothing stage is active.

## Measured performance

From `test/test_api.py`, this machine, loopback:

| what | number |
|---|---|
| batch, 3000 samples (2 min at 25 Hz) | 0.015 s → **~195,000 samples/s** end to end |
| streaming, paced by the client | 220 samples/s achieved at a 250/s pace, i.e. no backlog |
| result latency after a sample is sent | **median 4.7 ms**, p90 5.0 ms, max 68 ms |
| first step result | after 34 samples (~1.4 s at 25 Hz), one full stride |

The counter is not the bottleneck; the socket is. A wrist at 25–100 Hz is three
orders of magnitude below this.

## Running it somewhere

```sh
python3 serve.py --host 0.0.0.0 --port 8080 --token <shared-secret>
python3 client.py --url http://host:8080 --token <shared-secret> walk.csv
```

Deliberate limits, since this is an instrument and not a product: no TLS (put it
behind something that terminates it), a single bearer token if you set one, a 64 MiB
request cap on batch uploads, no persistence, and it binds `127.0.0.1` unless told
otherwise. Live mode speaks plain `http://` only — the client opens a raw socket for
chunked streaming and does not do TLS.

## Failure behaviour

Bad input is rejected, not guessed at: missing columns, fewer than 3 rows, or a
non-numeric `fs` return 400 with the reason, and error responses close the
connection so an unread body cannot be parsed as the next request. Out-of-order or
NaN samples inside a stream are counted in `rejected` and skipped. If the client
disconnects mid-stream, the server stops quietly and keeps the peaks it has.

## Tests

```sh
python3 test/test_api.py               # server in a thread: batch/stream/auth/reject/perf
WISDM_DIR=wisdm-dataset python3 test/test_stream_vs_batch.py
```
