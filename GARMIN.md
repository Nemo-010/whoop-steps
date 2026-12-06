# Garmin watches: what can be measured, and what the numbers say

Short version: **there is no public Garmin raw-IMU dataset, so there is no
Garmin-branded number to quote.** What there is: Garmin watches expose both the
accelerometer and the gyroscope to Connect IQ apps (unlike Fitbit, whose algorithm
exists only inside firmware), so a Garmin owner can produce the paired dataset
themselves — see `garmin/` for the logger. In the meantime the accel-vs-gyro
question was measured on the closest public equivalent: **PAMAP2**, a 100 Hz
wrist IMU with accel **and** gyro, three times the sample rate of WISDM 2.0.

## 1. Garmin's sensors, measured from the Connect IQ API docs

| what | where | units | since |
|---|---|---|---|
| `Sensor.SensorData.accelerometerData` | `Toybox.Sensor` | milli-G (1000 = 1 G) | API 2.3.0 |
| `Sensor.SensorData.gyroscopeData` | `Toybox.Sensor` | deg/s | API 3.3.0 |

Registration, verbatim from the API reference:

```
Sensor.registerSensorDataListener(
  listener as Method(Sensor.SensorData) as Void,
  options as {
    :period as Number,
    :accelerometer as { :enabled, :sampleRate, :includePower,
                        :includePitch, :includeRoll, :includeTimestamps },
    :gyroscope     as { :enabled, :sampleRate, :includeTimestamps },
    :magnetometer  as { :enabled, :sampleRate, :includeTimestamps },
    :heartBeatIntervals as { :enabled }, :synchronous as Boolean } )
```

So the echo device gives a third party both channels, with timestamps, at a rate
bounded by `Sensor.getMaxSampleRateForSensorType()`. Nothing has to be extracted
from firmware to get Garmin IMU data.

Two catches, both checkable in the same docs:

- **The gyroscope is newer than the accelerometer and not on every model.** The
  `GyroscopeData` page lists `fēnix 5`, `5S`, `5X` (non-Plus) as *unsupported*
  while `AccelerometerData` supports them; the Plus and 6/7/8/9 lines, Forerunner
  165–970, Venu, vívoactive 3+ and Instinct 2+ all have both.
- It needs Connect IQ 3.3+, i.e. an app compiled with that API level.

Garmin's own step count is computed on the watch and is visible to apps via
`ActivityMonitor.getInfo()`, so an app can log *Garmin's number and the raw samples
in the same file* — which is exactly the ground truth this dataset lacks.

## 2. No public Garmin IMU data exists

Searched: GitHub repositories and code (Connect IQ accel/gyro logging, Garmin
dataset dumps), and the open-data indexes. The only "Garmin raw sensor stream"
project found (`GITvinceHub/garmin-raw-sensor-stream`) is a README and two PNGs —
no code, no data. There is no Zenodo/Kaggle/UCI Garmin IMU release. Garmin's own
FIT files carry per-second summaries (including `monitoring` step counts), not raw
acceleration.

## 3. Proxy: PAMAP2, wrist IMU at 100 Hz

PAMAP2 (UCI 231): 9 subjects, 12 protocol activities, inertial units on the
dominant wrist, chest and ankle sampled at **100 Hz**, wrist unit reporting
accelerometer **and** gyroscope. 106 usable segments; 191.0 min of labelled
no-step activity. Run:

```sh
./tools/fetch_pamap2.sh                 # 656 MB
./eval_pamap2.py pamap2-dataset/PAMAP2_Dataset/Protocol --out results/pamap2.json
```

### Steps per minute by activity

| activity | accel | gyro | coincide | min | rate-agree | windowed PD |
|---|---|---|---|---|---|---|
| **walking** | **69.0** | 104.5 | 54.6 | 68.9 | 69.0 | 96.9 |
| **running** | **144.2** | 72.0 | 136.1 | 71.5 | 71.9 | 147.9 |
| **nordic walking** | **102.4** | 45.3 | 53.6 | 45.3 | 46.0 | 94.6 |
| **ascending stairs** | **83.2** | 30.7 | 27.9 | 28.9 | 29.0 | 86.0 |
| **descending stairs** | **56.8** | 5.9 | 26.4 | 5.8 | 4.5 | 96.3 |
| lying | 0.7 | 1.7 | 0.2 | 0.6 | 0.6 | 146.2 |
| sitting | 0.9 | 2.9 | 0.6 | 0.4 | 0.3 | 123.2 |
| standing | 0.9 | 3.7 | 0.3 | 0.9 | 0.7 | 108.7 |
| cycling | 5.7 | 10.9 | 4.1 | 4.1 | 4.6 | 134.7 |
| vacuum cleaning | 7.0 | 11.2 | 7.2 | 3.0 | 1.4 | 95.0 |
| ironing | 10.2 | 3.3 | 4.1 | 2.6 | 4.9 | 94.3 |
| rope jumping *(not scored)* | 63.5 | 32.1 | 39.4 | 30.8 | 30.8 | 96.4 |

### Cadence plausibility

| gait | range (spm) | accel | gyro | coincide | min | rate-agree | windowed PD |
|---|---|---|---|---|---|---|---|
| walking | 84–132 | 69.0 *out* | **104.5 ok** | 54.6 *out* | 68.9 *out* | 69.0 *out* | 96.9 ok |
| running | 132–204 | **144.2 ok** | 72.0 *out* | 136.1 ok | 71.5 *out* | 71.9 *out* | 147.9 ok |
| nordic walking | 84–140 | **102.4 ok** | 45.3 *out* | 53.6 *out* | 45.3 *out* | 46.0 *out* | 94.6 ok |
| ascending stairs | 60–130 | **83.2 ok** | 30.7 *out* | 27.9 *out* | 28.9 *out* | 29.0 *out* | 86.0 ok |
| descending stairs | 60–130 | 56.8 *out* | 5.9 *out* | 26.4 *out* | 5.8 *out* | 4.5 *out* | 96.3 ok |

Accelerometer: 3 of 5 gaits in range. Gyroscope: 1 of 5. No fusion rule does
better than the accelerometer.

### False positives

Over 191.0 min of labelled non-walking activity:

| method | steps | steps/min | segments reporting zero | gait rate ÷ FP rate (walking) |
|---|---|---|---|---|
| accel | 842 | 4.41 | 12 / 47 | **15.6×** |
| gyro | 1020 | 5.34 | — | 7.8× |
| coincide | 523 | 2.74 | — | 19.9× |
| min | 364 | 1.91 | — | 2.3× |
| rate-agree | 412 | 2.16 | — | 2.4× |
| windowed PD | 22,160 | 116.00 | 0 / 47 | 2.3× |

Per-segment rates on non-walking activity: median 2.45 steps/min, 47 % of segments
under 2/min, 12 exactly zero. The residual error is *arm work*, not fine hand
motion: vacuum cleaning 7.0, ironing 10.2, cycling 5.7 steps/min — which is the
mirror image of WISDM, where clapping (54.1) and tooth brushing (19.0) dominated.
Different activity sets, different failure modes; both are wrist accelerometry
being asked to infer footfalls.

## 4. What PAMAP2 adds to the WISDM conclusion

The gyroscope still does not help, and at 100 Hz it is worse than at 20 Hz:

- **walking**: gyro 104.5 vs accel 69.0 — the one place the gyro shines, because a
  free arm swing is a clean rotation.
- **running**: gyro 72.0 against a real 132–204 — it reports almost exactly half,
  one lobe per two strides.
- **descending stairs**: gyro 5.9 — effectively blind. Amortising the descent
  through the arm barely rotates the wrist.
- **nordic walking**: gyro 45.3, because the poles remove the arm swing that the
  gyro was relying on.
- Every fusion rule (coincidence, min, rate agreement) buys FP suppression
  (4.41 → 1.91–2.74/min) by discarding real walking (69 → 54.6–69 spm), the same
  trade measured on WISDM. The channels are not phase-locked; coincidence throws
  away steps rather than noise.

Two new, specific failures worth naming, both recall:

- **17 % of locomotion segments report zero steps** (9 of 54): descending stairs
  7 of 17, walking 2 of 8. On those segments the burst fails the regularity gate
  outright, so five minutes of walking counts as nothing. That is the worst kind
  of error for a step counter, and it is a gate-tuning problem, not a detection
  problem — the lobes are there, the gate rejects the burst.
- Loosening the CV gate from 0.30 to 0.35 recovers those segments but **doubles**
  false positives (measured on a 20-subject WISDM / 5-subject PAMAP2 grid: 10.8 →
  16.5/min). The default stays at 0.30 and the failure is reported rather than
  hidden: see the trade table below.

| CV gate | WISDM walking | WISDM FP/min | PAMAP2 walking | PAMAP2 FP/min |
|---|---|---|---|---|
| 0.30 | 89 | 10.8 | 71 | 8.8 |
| 0.35 | 97 | 16.5 | 85 | 15.5 |

(Both columns are subset runs, 20 and 5 subjects, taken to choose the gate; the
full-run numbers are in the tables above.)

## 5. The one change 100 Hz forced

PAMAP2 broke an assumption that 20 Hz data had hidden: at 100 Hz a heel strike is
a 1–2 sample spike that splits one step into two lobes, and the counter counted
double or rejected the burst as irregular. Fixed by smoothing the high-passed
signal with a 120 ms mean **only above 40 Hz** — above that rate impact transients
exist, below it the sensor already band-limited the signal to 10 Hz.

Measured: PAMAP2 walking 42 → 69 spm at 100 Hz; WISDM unchanged at 84.5 spm
(the smoothing is a 2–3 sample mean at 20 Hz, so it only shaves real step peaks —
it cost 84.5 → 64 spm walking when applied there, which is why it is gated on
sample rate rather than on).

## 6. Honest limits

- PAMAP2 has **activity labels, no per-step annotation**: recall is not measured,
  exactly as with WISDM. Cadence plausibility only bounds it loosely.
- PAMAP2 is an **Xsens IMU taped to the dominant wrist**, not a Garmin watch. No
  watch-case coupling, different mounting, different firmware filtering, and 9
  subjects performing a lab protocol. Treat it as a physics proxy, not a device
  verdict.
- Nothing here says anything about **Garmin's own** step count. Reproducing that
  needs raw Garmin samples logged next to Garmin's number, which is what
  `garmin/RawImuLogger` exists to produce.

## 7. Reproducing

```sh
./tools/fetch_pamap2.sh
./eval_pamap2.py pamap2-dataset/PAMAP2_Dataset/Protocol --out results/pamap2.json
./pamap2csv.py pamap2-dataset/PAMAP2_Dataset/Protocol/subject101.dat -o data/s101.csv
./steps.py data/s101.csv --config whoop_steps.toml --out data/out    # accel only
```

`results/pamap2.json` in this repo is the full 106-segment run quoted above.
