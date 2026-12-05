# WISDM 2.0 evaluation: accelerometer vs gyroscope vs both

Dataset: **WISDM Smartphone and Smartwatch Activity and Biometrics** (UCI 507),
watch sensor only — the wrist, because that is where a band sits. 51 subjects,
18 activities, 3 minutes each, 20 Hz, accelerometer **and** gyroscope.

Run: `./eval_wisdm.py <accel_dir> <gyro_dir>` over the full release.

* 927 usable segments (accelerometer/gyroscope pairs that overlap for ≥5 s)
* 152 locomotion segments: 155.8 min walking, 152.8 min jogging, 146.8 min stairs
* 619 no-step segments: 1854.5 min (30.9 h) of labelled sitting, standing, desk
  and eating activity

## What "ground truth" means here

WISDM 2.0 has **activity labels, not step counts**. Nothing in the release
annotates individual steps, so no number below is "accuracy against true steps".
What is measured:

1. **False positives — hard ground truth.** In sitting, standing, typing,
   writing, clapping, folding and the six eating tasks nobody is walking. A step
   reported there is an error, full stop.
2. **Cadence plausibility on labelled locomotion.** Walking, jogging and stairs
   are annotated; the counter's steps/min must land inside the physiological
   range for that gait.
3. **Agreement between methods on identical samples**, including an independent
   windowed-peak-detection implementation.

## Results — steps per minute, by activity

| activity | accel | gyro | coincide | min | rate-agree | windowed PD |
|---|---|---|---|---|---|---|
| **walking** | **84.5** | 87.1 | 51.2 | 60.0 | 59.3 | 89.2 |
| **jogging** | **156.0** | 111.7 | 133.4 | 108.8 | 115.1 | 144.3 |
| **stairs** | **93.0** | 14.1 | 52.6 | 13.4 | 15.3 | 86.4 |
| sitting | 1.0 | 2.2 | 0.7 | 0.6 | 0.6 | 72.7 |
| standing | 1.3 | 2.8 | 0.6 | 0.7 | 0.6 | 68.6 |
| typing | 1.8 | 5.3 | 0.8 | 1.1 | 1.1 | 73.8 |
| teeth | 19.0 | 25.1 | 12.1 | 11.6 | 13.6 | 99.6 |
| soup | 0.6 | 4.9 | 0.5 | 0.4 | 0.2 | 56.1 |
| chips | 1.1 | 6.2 | 0.4 | 0.7 | 0.3 | 51.8 |
| pasta | 2.8 | 6.4 | 1.4 | 1.8 | 1.6 | 68.7 |
| drinking | 0.7 | 2.6 | 0.3 | 0.3 | 0.2 | 47.9 |
| sandwich | 2.9 | 5.5 | 1.4 | 0.7 | 0.6 | 55.7 |
| writing | 0.6 | 3.4 | 0.2 | 0.4 | 0.1 | 61.7 |
| folding | 4.7 | 0.8 | 6.9 | 0.1 | 0.0 | 66.8 |
| clapping | 54.1 | 64.6 | 53.1 | 46.0 | 44.7 | 101.7 |
| kicking | 11.4 | 1.4 | 12.6 | 0.9 | 0.6 | 63.3 |
| catch | 9.9 | 7.1 | 14.2 | 2.4 | 2.2 | 55.4 |
| dribbling | 57.7 | 47.9 | 50.3 | 36.4 | 34.0 | 85.6 |

## Cadence check on the gaits

| gait | range (spm) | accel | gyro | coincide | min | rate-agree | windowed PD |
|---|---|---|---|---|---|---|---|
| walking | 84–132 | **84.5 ok** | 87.1 ok | 51.2 *out* | 60.0 *out* | 59.3 *out* | 89.2 ok |
| jogging | 132–204 | **156.0 ok** | 111.7 *out* | 133.4 ok | 108.8 *out* | 115.1 *out* | 144.3 ok |
| stairs | 60–120 | **93.0 ok** | 14.1 *out* | 52.6 *out* | 13.4 *out* | 15.3 *out* | 86.4 ok |

Only the accelerometer lands inside the physiological range for **all three**
gaits. The gyroscope misses stairs almost entirely (14 spm against a real 60–120)
and undercounts jogging: arm *rotation* during a stair climb and during fast
jogging is a poor proxy for footfalls.

Per-segment medians agree: walking 304 steps per 3 min (**101 spm**), jogging 475
(**158 spm**), stairs 299 (**100 spm**).

## False positives

Over 1854.5 min of activity in which nobody walked:

| method | steps | steps/min | segments reporting zero | gait rate ÷ FP rate |
|---|---|---|---|---|
| accel | 14,071 | 7.59 | 63.0% | **14.7** |
| gyro | 20,139 | 10.86 | 37.8% | 6.6 |
| coincide | 12,204 | 6.58 | 67.9% | 12.0 |
| min | 10,016 | 5.40 | 73.3% | 11.4 |
| rate-agree | 9,904 | 5.34 | **83.2%** | 12.0 |
| windowed PD | 127,553 | 68.78 | 0.0% | 1.6 |

Where they come from, accelerometer only:

| activity | steps/min | segments reporting zero |
|---|---|---|
| clapping | 54.1 | 51.9% |
| teeth (brushing) | 19.0 | 36.5% |
| folding | 4.7 | 53.8% |
| pasta / sandwich | ~2.9 | ~55% |
| everything else | < 2 | 67–81% |

Brushing teeth and clapping are the classic wrist-counter failures, and this
measures how much: a rhythmic hand motion at 1.5–2.5 Hz is, to an accelerometer,
indistinguishable from walking. Most of the residual error is those two
activities.

## Does the gyroscope help? No.

Every fusion rule reduces false positives and pays for it in real steps:

- **coincidence** (±200 ms between accelerometer and gyroscope lobes) cuts FP
  7.59 → 6.58/min but drops walking from 84.5 → 51.2 spm, below the physiological
  floor. The two channels are not phase-locked: measured strides put the
  accelerometer at 1.71 Hz and the gyroscope at 1.83 Hz, so they drift through
  each other's tolerance and most real steps are thrown away.
- **min** of the two counts: FP 5.40, walking 60.0, stairs 13.4 — inherits the
  gyroscope's blindness to stairs.
- **rate agreement** (both channels must report the same cadence): best
  precision, 83.2% of no-step segments clean, FP 5.34 — but walking 59.3 and
  stairs 15.3, which is worse than useless for a step counter.

The accelerometer alone has the best separation between gait and non-gait
(14.7×) of any method tested. The gyroscope is a useful *activity* signal and a
poor *step* signal.

One thing the comparison does establish: the independent windowed-peak-detection
implementation reports the same cadence on gaits (86–89 spm walking) but 4× the
false positives, which is the evidence that the gait gate in `steps.py` — rate
band plus interval regularity — is doing real work rather than adding a knob.

## What this changed in the counter

The gate that `steps.py` applies was derived from these measurements, not
guessed:

- accepted cadence **1.0–3.0 Hz** (60–180 spm). The upper bound is measured:
  widening it to 3.5 Hz doubles the false-positive rate on this data, and
  nothing physiological above 180 spm needs counting.
- burst regularity **CV ≤ 0.30** over inter-step intervals, after trimming gaps
  longer than 1.8× the median so that a *missed* step is not read as
  irregularity. Measured CV: walking 0.24, clapping 0.34, folding 0.57, desk and
  eating tasks above 0.65.
- minimum run 2 s and amplitude gate 0.15 g are unchanged; raising the amplitude
  gate to 0.30 g halves false positives but also halves walking, so it is not
  worth it.

Synthetic tests still pass unchanged (`test/test_pipeline.py`), including the
1.2 Hz slow walk that motivated the 1.0 Hz floor.

## Limitations

- No step-level ground truth exists in WISDM, so recall — the fraction of real
  steps counted — is **not** measured here. The cadence check bounds it only in
  the sense that a counter reporting a plausible cadence cannot be off by more
  than that plausibility band allows.
- Watch data only. The release also has phone (pocket) data; the same scripts
  accept it by pointing at `raw/phone/...`.
- Clapping and tooth brushing are counted as steps. No single-wrist sensor
  configuration in this dataset separates them; doing better needs more context
  (on-wrist detection, heart rate, multi-device) than WISDM provides.
- WISDM's subjects are young adults performing scripted activities in a lab.

## Reproducing

```sh
# 310 MB, redirects and ignores Range, so one sequential pass
curl -L -o wisdm.zip \
  'https://archive.ics.uci.edu/static/public/507/wisdm+smartphone+and+smartwatch+activity+and+biometrics+dataset.zip'
unzip -q wisdm.zip && unzip -q wisdm-dataset.zip
./eval_wisdm.py wisdm-dataset/raw/watch/accel wisdm-dataset/raw/watch/gyro \
    --out results/wisdm.json          # ~90 s for all 51 subjects
./sweep.py     wisdm-dataset/raw/watch/accel wisdm-dataset/raw/watch/gyro --subjects 10
./measure_lobes.py wisdm-dataset/raw/watch/accel wisdm-dataset/raw/watch/gyro
```

`results/wisdm.json` in this repo is the full 927-segment run quoted above.
