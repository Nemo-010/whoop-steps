// StepCounter.mc — the whoop-steps lobe counter, as a Connect IQ module.
//
// A direct port of steps.py: gravity removed by a 1 s moving mean, a short mean
// above 40 Hz to damp heel-impact spikes, then one step per positive lobe of the
// remainder gated at 0.15 g with a 250 ms refractory period.
//
// It is streaming and allocation-free after construction, so it can run per
// sample inside a sensor callback.
//
// NOT COMPILED: there is no Connect IQ SDK in the environment this was written
// in. The logic is a port of the verified Python counter; the Monkey C around it
// was checked against the Sensor and FitContributor API docs but has not been
// built with monkeyc. Expect to fix types.

import Toybox.Lang;
import Toybox.Math;

class StepCounter {

    // gates, matching whoop_steps.toml
    const AMPLITUDE_G   = 0.15;   // a positive lobe must reach this
    const REFRACTORY_MS = 250;    // 4 steps/s ceiling
    const SMOOTH_MS     = 120;    // impact damping window
    const SMOOTH_MIN_HZ = 40;     // ... applied only above this sample rate
    const GRAVITY_S     = 1.0;    // gravity removal window

    private var mFloor as Array<Float>;
    private var mFloorIdx as Number = 0;
    private var mFloorSum as Float = 0.0;

    private var mSmooth as Array<Float>;
    private var mSmoothIdx as Number = 0;
    private var mSmoothSum as Float = 0.0;
    private var mSmoothOn as Boolean = false;

    private var mPositive as Boolean = false;
    private var mLobeMax as Float = 0.0;
    private var mLastStepMs as Number = -1;

    private var mSteps as Number = 0;
    private var mCadenceSpm as Float = 0.0;

    function initialize(sampleRate as Number) as Void {
        var n = sampleRate > 0 ? sampleRate : 25;

        var floorN = (n * GRAVITY_S).toNumber();
        if (floorN < 2) {
            floorN = 2;
        }
        mFloor = new Array<Float>[floorN];
        for (var i = 0; i < floorN; i++) {
            mFloor[i] = 0.0;
        }

        var smoothN = 1;
        if (n >= SMOOTH_MIN_HZ) {
            smoothN = (n * SMOOTH_MS / 1000).toNumber();
            if (smoothN < 1) {
                smoothN = 1;
            }
        }
        mSmoothOn = smoothN > 1;
        mSmooth = new Array<Float>[smoothN];
        for (var j = 0; j < smoothN; j++) {
            mSmooth[j] = 0.0;
        }
    }

    // ax/ay/az in g: divide Connect IQ's milli-G by 1000 before calling.
    function update(ax as Float, ay as Float, az as Float, timestampMs as Number) as Void {
        var mag = Math.sqrt(ax * ax + ay * ay + az * az);

        // gravity: running mean over the last second
        mFloorSum -= mFloor[mFloorIdx];
        mFloor[mFloorIdx] = mag;
        mFloorSum += mag;
        mFloorIdx = (mFloorIdx + 1) % mFloor.size();
        var hp = mag - (mFloorSum / mFloor.size());

        // impact damping
        var sig = hp;
        if (mSmoothOn) {
            mSmoothSum -= mSmooth[mSmoothIdx];
            mSmooth[mSmoothIdx] = hp;
            mSmoothSum += hp;
            mSmoothIdx = (mSmoothIdx + 1) % mSmooth.size();
            sig = mSmoothSum / mSmooth.size();
        }

        // one step per completed positive lobe
        if (sig > mLobeMax) {
            mLobeMax = sig;
        }
        if (sig >= 0.0) {
            if (!mPositive) {
                mPositive = true;
                mLobeMax = sig;
            }
        } else if (mPositive) {
            mPositive = false;
            if (mLobeMax >= AMPLITUDE_G) {
                if (mLastStepMs < 0 || (timestampMs - mLastStepMs) >= REFRACTORY_MS) {
                    if (mLastStepMs >= 0) {
                        var gap = timestampMs - mLastStepMs;
                        if (gap > 0) {
                            mCadenceSpm = 60000.0 / gap;
                        }
                    }
                    mSteps += 1;
                    mLastStepMs = timestampMs;
                }
            }
            mLobeMax = 0.0;
        }
    }

    function getSteps() as Number {
        return mSteps;
    }

    function getCadenceSpm() as Float {
        return mCadenceSpm;
    }

    function reset() as Void {
        for (var i = 0; i < mFloor.size(); i++) {
            mFloor[i] = 0.0;
        }
        for (var j = 0; j < mSmooth.size(); j++) {
            mSmooth[j] = 0.0;
        }
        mFloorSum = 0.0;
        mSmoothSum = 0.0;
        mFloorIdx = 0;
        mSmoothIdx = 0;
        mPositive = false;
        mLobeMax = 0.0;
        mLastStepMs = -1;
        mSteps = 0;
        mCadenceSpm = 0.0;
    }
}
