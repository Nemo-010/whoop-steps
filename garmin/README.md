# garmin/ — reading a Garmin watch's IMU, and the counter for it

Garmin exposes both accelerometer and gyroscope to Connect IQ apps, so a Garmin
owner can produce the accel+gyro dataset that does not publicly exist. This
directory holds what you need to do it and what to do with the result.

| file | what it is |
|---|---|
| `source/StepCounter.mc` | the lobe counter from `steps.py`, ported to Monkey C as a streaming module |
| this file | how to wire it to the sensors, log both counts to FIT, and get the data out |

**Status, stated plainly:** `StepCounter.mc` has **not been compiled**. There is no
Connect IQ SDK (nor a JVM) in the environment it was written in. The algorithm is
a port of the Python counter that is verified against two datasets; the Monkey C
shell was written against the API reference, not built with `monkeyc`. Expect type
fixes on the first build.

## 1. Sensors

From the Connect IQ API reference (`Toybox.Sensor`):

| field | units | since |
|---|---|---|
| `Sensor.SensorData.accelerometerData.x/y/z` | **milli-G** (1000 = 1 g) | API 2.3.0 |
| `Sensor.SensorData.gyroscopeData.x/y/z` | **deg/s** | API 3.3.0 |

Each is an `Array` of samples batched into one callback, with an optional
`timestamp` array (milliseconds) if `:includeTimestamps` is set.

```monkeyc
import Toybox.Sensor;

var rate = Sensor.getMaxSampleRateForSensorType(Sensor.SENSOR_DATA_TYPE_ACCELEROMETER);
var counter = new StepCounter(rate);

Sensor.registerSensorDataListener(
    method(:onImu),
    {
        :period => 1,
        :accelerometer => { :enabled => true, :sampleRate => rate, :includeTimestamps => true },
        :gyroscope     => { :enabled => true, :sampleRate => 25, :includeTimestamps => true }
    });

function onImu(data as Sensor.SensorData) as Void {
    var acc = data.accelerometerData;
    if (acc == null) { return; }
    var ts = acc.timestamp;
    for (var i = 0; i < acc.x.size(); i++) {
        // milli-G -> g, which is what the counter expects
        counter.update(acc.x[i] / 1000.0, acc.y[i] / 1000.0, acc.z[i] / 1000.0, ts[i]);
    }
}
```

Do not call `Sensor.enableSensorType()` from a **data field**: the docs say it
crashes there. Run this from a watch app, or from a data field using only
`registerSensorDataListener` if your device tolerates it (untested here).

Gyro is not on every model. `Sensor.GyroscopeData` lists `fēnix 5 / 5S / 5X`
(non-Plus) as unsupported while `AccelerometerData` supports them; the Plus and
6/7/8/9 lines, Forerunner 165–970, Venu, vívoactive 3+ and Instinct 2+ have both.
It also needs Connect IQ 3.3+.

## 2. Log both counts side by side

The measurement that matters — ours vs Garmin's — needs both numbers in one FIT
file. `FitContributor` gives an app custom fields on `RECORD` messages:

```monkeyc
import Toybox.FitContributor;

var ourSteps = createField("ourSteps",
    { :fieldId => 0, :mesgType => FIT_MESG_TYPE_RECORD,
      :type => FIT_FIELD_TYPE_UINT32, :units => "steps" });
var garminSteps = createField("garminSteps",
    { :fieldId => 1, :mesgType => FIT_MESG_TYPE_RECORD,
      :type => FIT_FIELD_TYPE_UINT32, :units => "steps" });
var ourCadence = createField("ourCadence",
    { :fieldId => 2, :mesgType => FIT_MESG_TYPE_RECORD,
      :type => FIT_FIELD_TYPE_UINT8, :units => "spm" });

// once per second, e.g. from a Timer:
ourSteps.setData(counter.getSteps());
ourCadence.setData(counter.getCadenceSpm().toNumber());
garminSteps.setData(ActivityMonitor.getInfo().steps);
```

`ActivityMonitor.getInfo().steps` is Garmin's own count for the day, so log its
delta rather than the absolute value. `FitContributor` allows only a handful of
custom fields per message type; four is safe.

## 3. Getting the data out

1. Build with your developer key: `monkeyc -f monkey.jungle -o RawImu.prg -y key.der -d fenix7`.
2. Record a walk with the app running.
3. Export the activity from Garmin Connect as the original FIT file.
4. Convert records to CSV — `fitdecode` (Python, MIT) or Garmin's FIT SDK — and
   pull out `ourSteps`, `garminSteps`, `ourCadence` per second.
5. Compare. That file is the ground truth this repository otherwise lacks: two
   counters, same wrist, same minute.

For a *raw* sample log (to replay through `steps.py` exactly), FIT records are
1 Hz and cannot carry 25–100 samples per second. Either log per-second summaries
(mean, peak, zero-crossings of the gravity-removed magnitude) or stream the samples
over BLE to a phone with your own GATT service — a Connect IQ app cannot write
high-rate raw IMU into FIT.

## 4. What the counter does, in one paragraph

Gravity is removed by subtracting a 1 s moving mean of `|a|`. Above 40 Hz a 120 ms
mean is applied first, because a heel strike is a 1–2 sample spike that splits one
step into two lobes. Then every completed positive lobe that reached 0.15 g counts
as a step, with a 250 ms refractory period. Bursts are additionally gated on
cadence (1.0–3.0 Hz) and interval regularity (CV ≤ 0.30) — in the app you will
probably want to skip the burst gate and use the raw step count, because the gate
needs seconds of history to decide and under-counts short walks; see `GARMIN.md`
§4 for the measured cost.

## 5. Why not the gyroscope

Measured twice, on two datasets: fusion with the gyro reduces false positives but
discards real steps, and on stairs the gyro is nearly blind (5.9 spm descending on
PAMAP2, 14.1 on WISDM stair climbs). If you log the gyro anyway, do it to check
this on your own device rather than to count with it.
