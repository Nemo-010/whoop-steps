# whoop-steps

Count steps from a WHOOP 4.0 strap, with no WHOOP account and no cloud.

The strap records HR, RR intervals and accelerometer samples to its own flash and
broadcasts them over BLE. Whoop's step numbers are computed in their cloud, so
"getting steps out of a Whoop" really means *counting them yourself from the
accelerometer* — which is what this repo does. Config for the band, capture, CSV
conversion and a dependency-free counter, plus the measurements that say what the
counter does.

```
whoop_steps.toml   config: BLE handles, capture mode, counter parameters
capture.py         scan / live raw accel capture / --simulate / --inspect
jsonl2csv.py       whoop4-ble JSONL -> uniform CSV (actipy-compatible)
steps.py           the counter: gravity removal + positive-lobe counting
stream.py          the same counter, streaming (0.52 s lag) for live data
serve.py           HTTP endpoint: POST CSV or stream samples, get step counts
client.py          client for that endpoint: batch, --follow, --stdin
API.md             the HTTP interface, its latency cost, and measured numbers
fuse.py            accelerometer + gyroscope counting and fusion
eval_wisdm.py      evaluation on WISDM 2.0 (UCI 507), 20 Hz wrist: accel vs gyro
eval_pamap2.py     evaluation on PAMAP2 (UCI 231), 100 Hz wrist: accel vs gyro
sweep.py           threshold tradeoff sweep on the same data
measure_lobes.py   lobe shape/amplitude per activity, used to pick the gates
wisdm.py           parser for the WISDM 2.0 raw format
pamap2.py          parser for the PAMAP2 raw format (wrist IMU)
pamap2csv.py       PAMAP2 .dat -> CSV for steps.py
garmin/            Connect IQ sensors, the counter ported to Monkey C, and how
                   to log your own steps next to Garmin's
WISDM.md           the WISDM evaluation, with numbers
GARMIN.md          Garmin: what is measurable, what is not, and PAMAP2 numbers
test/test_pipeline.py    end-to-end suite, no hardware needed
test/stress.py           measured accuracy and cost under noise/jitter/dropouts
```

## Quickstart

```sh
pip install bleak                 # only for real capture

./capture.py scan                 # find the band
./capture.py --config whoop_steps.toml --seconds 600
./jsonl2csv.py data/accel.jsonl -o data/accel.csv
./steps.py data/accel.csv --config whoop_steps.toml --out data/out
```

`data/out/accel-summary.json` gets the totals, `accel-steps.csv` gets one row per
minute (steps, cadence). Proof without a band:

```sh
./capture.py --simulate data/walk.jsonl 600
./jsonl2csv.py data/walk.jsonl -o data/walk.csv
./steps.py data/walk.csv --config whoop_steps.toml
python3 test/test_pipeline.py     # 1.8 / 1.2 / 2.4 Hz walks, still, sway, drain, 1 h
python3 test/stress.py            # jitter, amplitude wander, noise, dropouts, 24 h
```

## The measurement that decides the design

The band's **stored** accelerometer cannot count steps. A historical record
(`HISTORICAL_DATA`, 0x2F) is one per second and carries two accel samples
(`whoop4-ble` PROTOCOL.md: bytes 33-44 and 49-60, 3x float32 LE in g). Two
samples per second against a ~1.8 Hz stride is below Nyquist: a drain gives you
HR and RR, and steps from it are fiction. `jsonl2csv.py` therefore refuses to
stay silent about it:

```
drain : 600 samples, 2.00 Hz, flagged=True, steps=0  PASS
```

Steps need `REALTIME_RAW_DATA` (0x2B), the live raw stream, on a ≥25 Hz grid that
`steps.py` resamples to. `capture.py` keeps 0x2B packets and pulls the first
plausible float32 triple out of each; that layout is reverse-engineered rather
than documented, so `--inspect <hex>` exists to check candidate offsets against a
packet you trust before believing a capture.

## Over HTTP, live

```sh
python3 serve.py                       # http://127.0.0.1:8080
python3 client.py walk.csv             # -> {"steps": 143, "cadence_spm": 108.0, ...}
python3 client.py --follow cap.csv     # watch the count tick up as the watch walks
curl -s -X POST --data-binary @walk.csv http://127.0.0.1:8080/steps
```

`/steps` takes a whole CSV; `/steps/stream` takes samples one line at a time and
answers as they land. Both use the same counter, so the web answer cannot drift
from the file answer. Streaming costs a measured 0.52 s of lag: the batch counter
centres its gravity window, and a trailing window instead invents steps (tooth
brushing went from 10 to 96 steps/min on WISDM). Details and numbers in
[API.md](API.md).

## Evaluated on real wrist data, twice

WISDM 2.0 (UCI 507), 51 subjects, watch accelerometer **and** gyroscope, 20 Hz:
927 segments, including 30.9 hours of labelled non-walking activity. Full tables
in [WISDM.md](WISDM.md); the short version:

| | walking | jogging | stairs | false positives |
|---|---|---|---|---|
| accelerometer | **84.5 spm** | **156.0 spm** | **93.0 spm** | 7.6 /min |
| gyroscope | 87.1 | 111.7 (low) | 14.1 (fails) | 10.9 /min |
| fused, best rule | 51.2 (low) | 133.4 | 52.6 (low) | 6.6 /min |

Only the accelerometer lands inside the physiological cadence range for all three
gaits; every fusion rule trades real steps for false-positive suppression. 63% of
non-walking segments report zero steps, and the residual error is concentrated in
clapping (54 spm) and tooth brushing (19 spm) — rhythmic hand motion that a wrist
accelerometer cannot tell from walking.

The same question was then put to a 100 Hz wrist IMU with gyro, PAMAP2 (UCI 231,
9 subjects): accelerometer 3 of 5 gaits in range at 4.41 false steps/min, gyroscope
1 of 5, and again no fusion rule beats the accelerometer. It also caught a real
bug that 20 Hz data hid — at 100 Hz a heel strike splits one step into two lobes —
which is why `steps.py` now damps impacts above 40 Hz. Details in
[GARMIN.md](GARMIN.md).

Garmin's own sensors are the one thing you cannot download: no public Garmin IMU
dataset exists, but Connect IQ hands apps both accelerometer (milli-G) and
gyroscope (deg/s), so `garmin/` exists to log your own samples next to Garmin's
step count.

## The counter

1. magnitude `|a|` from the three axes (orientation-independent),
2. gravity removed by a 1 s moving average,
3. **one step per positive lobe** of the remainder, gated at 0.15 g,
4. refractory 250 ms (4 steps/s ceiling),
5. bursts with gaps > 2 s split, bursts shorter than 2 s dropped.

The lobe choice is the part that matters. Thresholding an RMS *envelope* of a
rectified sinusoid counts two steps per stride, because the envelope pulsates at
twice the stride rate — that mistake cost 20% (undercount) and then 3x
(overcount) while this was being written. The band-passed signal itself has
exactly one positive lobe per step, and the lobe height is a direct amplitude
test, which is what keeps a still wrist at zero instead of counting noise.

## Measured (synthetic, `test/stress.py`, 600 s at 25 Hz unless stated)

| case | expected | counted | error |
|---|---|---|---|
| clean 1.8 Hz | 1080 | 1080 | 0.00% |
| stride jitter 15% | 1088 | 1089 | +0.09% |
| amplitude wander 30% | 1080 | 1080 | 0.00% |
| noise 0.12 g | 1080 | 1081 | +0.09% |
| noise 0.20 g | 1080 | 1099 | +1.76% |
| 5% samples dropped | 1080 | 1080 | 0.00% |
| half walk / half still | 540 | 541 | +0.19% |
| 24 h walk (2.16 M samples) | 156,025 | 156,026 | 0.00%, 5.9 s |

Standing still and arm sway with no stride both report **0**.

These are properties of this code on generated input. They are *not* a claim about
any band: no WHOOP and no reference device were in reach, so real-world accuracy
against ground truth is unmeasured. For context, a published open-source counter
on a wrist-worn device scored 94%, level with the BMA421 hardware counter
(Brondin, Salvi et al., *Open source step counter algorithm for wearable devices*,
IoT'20 Companion) — that is the class of accuracy to expect once someone walks
with a real band and a manual count.

## What this deliberately does not do

- No cloud, no account, no WHOOP API. The band's own flash is the source.
- No claim that Whoop's number is reproducible: their steps are computed
  server-side from data the client never sees all of.
- `tools/stepcount.sh` wraps the Oxford `stepcount` model for comparison. It pins
  `numpy 1.24 / scipy 1.10 / pandas 1.5`, so it needs Python ≤ 3.11; this repo's
  counter is stdlib-only precisely so it runs anywhere, including 3.13.

## Files that matter if you only read two

`whoop_steps.toml` (what to capture and how to count) and `steps.py` (the maths).
Both are commented; nothing imports anything outside the standard library.
