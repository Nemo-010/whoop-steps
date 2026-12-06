#!/usr/bin/env python3
"""Streaming version of the counter, for live data and for the HTTP service.

`steps.py` is batch: gravity is removed with a *centred* moving mean, which cannot
be computed until later samples arrive. Two ways to stream that:

  immediate   use a trailing mean: no lag, but the mean lags the signal, which
              leaves a slow component in the high-passed signal. Measured on WISDM
              watch data this cost a lot on hand activity (tooth brushing went from
              10 to 96 steps/min against the batch counter) — it invents steps.
  centred     wait half a window, then use the same centred mean the batch counter
              uses. Costs `lag_s` (0.5 s at the default 1 s gravity window) and in
              exchange agrees with the batch counter.

Centred is the default because a step counter that reports a number half a second
late is fine, and one that invents steps is not. `immediate=True` selects the
zero-lag mode; `test/test_stream_vs_batch.py` measures both on real data.

Peak timestamps are kept (about 2 per second, ~7 KB/hour) so the burst gate — which
needs seconds of history — can be applied when a result is asked for.
"""

import collections
import math
import sys

import steps as stepmod


class StreamingCounter:
    """One sample in, one answer out, with a fixed lag so the maths can be centred."""

    def __init__(self, cfg, fs=None, auto_fs_samples=64, immediate=False):
        self.cfg = dict(cfg)
        self.fs = float(fs) if fs else None
        self.immediate = bool(immediate)
        self._auto_n = max(8, auto_fs_samples)
        self._dts = []
        self._last_t = None

        self._g_mags = collections.deque()
        self._g_times = collections.deque()
        self._s_hp = collections.deque()
        self._s_times = collections.deque()

        self._positive = False
        self._lobe_max = 0.0
        self._lobe_peak_t = None
        self._last_step_t = None
        self._grav = collections.deque()
        self._grav_sum = 0.0
        self._smooth = collections.deque()
        self._smooth_sum = 0.0

        self.peaks = []          # (t, magnitude) of every closed lobe over the gate
        self.n_samples = 0
        self.first_t = None
        self.last_t = None
        self._rejected = 0
        self._g_half = 0
        self._s_half = 0

        if self.fs:
            self._size_buffers()

    # -- geometry --------------------------------------------------------
    def _size_buffers(self):
        fs = self.fs
        g_n = max(2, int(round(self.cfg["hp_window_s"] * fs)))
        self._g_half = g_n // 2
        smooth_ms = self.cfg.get("smooth_ms", 120)
        if fs >= self.cfg.get("smooth_min_fs", 40.0):
            s_n = max(1, int(round(smooth_ms / 1000.0 * fs)))
        else:
            s_n = 1
        self._s_half = s_n // 2 if s_n > 1 else 0

    @property
    def lag_samples(self):
        return 0 if self.immediate else self._g_half + self._s_half

    @property
    def lag_s(self):
        if not self.fs:
            return 0.0
        return self.lag_samples / self.fs

    # -- ingest ----------------------------------------------------------
    def update(self, t, x, y, z):
        """Feed one sample; returns the running state after it."""
        try:
            t = float(t)
            x, y, z = float(x), float(y), float(z)
        except (TypeError, ValueError):
            self._rejected += 1
            return self.state(step=False)
        if any(v != v for v in (x, y, z)):
            self._rejected += 1
            return self.state(step=False)
        if self._last_t is not None:
            if t <= self._last_t:
                self._rejected += 1
                return self.state(step=False)
            self._dts.append(t - self._last_t)
            if len(self._dts) > 4 * self._auto_n:
                del self._dts[: len(self._dts) - self._auto_n]
        self._last_t = t
        if self.first_t is None:
            self.first_t = t
        self.last_t = t
        self.n_samples += 1

        if self.fs is None:
            self._maybe_lock_fs()
            if self.fs is None:
                return self.state(step=False)       # still inferring the rate

        mag = math.sqrt(x * x + y * y + z * z)
        if self.immediate:
            return self.state(step=self._immediate(t, mag))
        return self.state(step=self._centred(t, mag))

    def _maybe_lock_fs(self):
        if len(self._dts) < self._auto_n:
            return
        d = sorted(v for v in self._dts if v > 0)
        if not d:
            return
        med = d[len(d) // 2]
        if med > 0:
            self.fs = 1.0 / med
            self._size_buffers()

    # -- zero-lag mode ---------------------------------------------------
    def _immediate(self, t, mag):
        """Trailing gravity mean; no delay, but a lagging estimate."""
        n = max(2, int(round(self.cfg["hp_window_s"] * self.fs)))
        if len(self._grav) < n:
            self._grav.append(mag)
            self._grav_sum += mag
        else:
            self._grav_sum += mag - self._grav.popleft()
            self._grav.append(mag)
        hp = mag - (self._grav_sum / len(self._grav))
        return self._sig(t, hp)

    # -- centred mode ----------------------------------------------------
    def _centred(self, t, mag):
        """Same windows as the batch counter, at the cost of a fixed lag."""
        g = self._g_half
        s = self._s_half
        self._g_mags.append(mag)
        self._g_times.append(t)
        fired = False

        # A gravity-centred sample needs g samples on each side.
        while len(self._g_mags) >= 2 * g + 1:
            mid = g
            grav = sum(self._g_mags) / len(self._g_mags)
            hp = self._g_mags[mid] - grav
            hp_t = self._g_times[mid]
            self._s_hp.append(hp)
            self._s_times.append(hp_t)
            self._g_mags.popleft()
            self._g_times.popleft()

            # ... and a smoothed sample needs s on each side of the hp series.
            while len(self._s_hp) >= 2 * s + 1:
                smid = s
                sig = sum(self._s_hp) / len(self._s_hp) if s else self._s_hp[smid]
                if self._lobe(sig, self._s_times[smid]):
                    fired = True
                self._s_hp.popleft()
                self._s_times.popleft()
        return fired

    def _sig(self, t, hp):
        """Immediate-mode smoothing, then the lobe test."""
        if self._s_half == 0:
            return self._lobe(hp, t)
        n = 2 * self._s_half + 1
        if len(self._smooth) < n:
            self._smooth.append(hp)
            self._smooth_sum += hp
            return False
        self._smooth_sum += hp - self._smooth.popleft()
        self._smooth.append(hp)
        return self._lobe(self._smooth_sum / n, t)

    # -- detection -------------------------------------------------------
    def _lobe(self, sig, t):
        """Close a positive lobe above the amplitude gate: one step.

        The step is timestamped at the lobe's *peak*, not where it closes, which is
        what the batch counter does. Using the closing edge instead jitters the
        inter-step intervals by a quarter of a stride and pushes their coefficient
        of variation past the burst gate, which then discards whole segments.
        """
        if sig > self._lobe_max:
            self._lobe_max = sig
            self._lobe_peak_t = t
        if sig >= 0.0:
            if not self._positive:
                self._positive = True
                self._lobe_max = sig
                self._lobe_peak_t = t
            return False
        if not self._positive:
            return False
        self._positive = False
        gap = self.cfg["min_step_interval_ms"] / 1000.0
        fired = False
        peak_t = self._lobe_peak_t if self._lobe_peak_t is not None else t
        if (self._lobe_max >= self.cfg["min_amplitude_g"]
                and (self._last_step_t is None or peak_t - self._last_step_t >= gap)):
            self.peaks.append((peak_t, self._lobe_max))
            self._last_step_t = peak_t
            fired = True
        self._lobe_max = 0.0
        return fired

    # -- reporting -------------------------------------------------------
    def state(self, step=False):
        return dict(step=bool(step), steps=len(self.peaks),
                    cadence_spm=self.cadence(), fs=self.fs)

    def cadence(self):
        if len(self.peaks) < 4:
            return 0.0
        ts = [p[0] for p in self.peaks[-20:]]
        gaps = sorted(b - a for a, b in zip(ts, ts[1:]) if b > a)
        if not gaps:
            return 0.0
        med = gaps[len(gaps) // 2]
        return 60.0 / med if med > 0 else 0.0

    def summary(self, gated=True):
        peaks = [(t, 0) for t, _ in self.peaks]
        kept = stepmod.filter_runs(peaks, self.cfg) if gated else peaks
        span = (self.last_t - self.first_t) if self.first_t is not None else 0.0
        rows = stepmod.per_minute(kept, [self.first_t, self.last_t]) if kept else []
        return dict(
            steps=len(kept),
            raw_steps=len(peaks),
            gated=gated,
            first_t=self.first_t,
            last_t=self.last_t,
            duration_s=round(span, 3),
            fs=self.fs,
            lag_s=round(self.lag_s, 3),
            samples=self.n_samples,
            rejected=self._rejected,
            cadence_spm=round(self.cadence(), 1),
            per_minute=[dict(t=round(t, 3), steps=s, cadence_spm=c) for t, s, c in rows],
        )

    def flush(self):
        """Process the samples still inside the delay line (end of stream)."""
        fired = False
        if not self.immediate and self.fs:
            while len(self._g_mags) > self._g_half:
                g = self._g_half
                grav = sum(self._g_mags) / len(self._g_mags)
                hp = self._g_mags[0] - grav if len(self._g_mags) <= g + 1 else \
                    self._g_mags[g] - grav
                hp_t = self._g_times[min(g, len(self._g_times) - 1)]
                self._s_hp.append(hp)
                self._s_times.append(hp_t)
                self._g_mags.popleft()
                self._g_times.popleft()
                while len(self._s_hp) > self._s_half:
                    s = self._s_half
                    sig = (sum(self._s_hp) / len(self._s_hp)) if s else self._s_hp[0]
                    if self._lobe(sig, self._s_times[min(s, len(self._s_times) - 1)]):
                        fired = True
                    self._s_hp.popleft()
                    self._s_times.popleft()
        return fired


def count_stream(samples, cfg, fs=None, gated=True, immediate=False):
    """Convenience: run an iterable of (t, x, y, z) through a fresh counter."""
    c = StreamingCounter(cfg, fs=fs, immediate=immediate)
    for t, x, y, z in samples:
        c.update(t, x, y, z)
    c.flush()
    return c.summary(gated=gated)


if __name__ == "__main__":
    import argparse
    import csv
    import json

    ap = argparse.ArgumentParser(description="count steps from CSV on stdin")
    ap.add_argument("--config", default=None)
    ap.add_argument("--fs", type=float, default=None)
    ap.add_argument("--immediate", action="store_true")
    a = ap.parse_args()
    cfg = stepmod.load_config(a.config)
    c = StreamingCounter(cfg, fs=a.fs, immediate=a.immediate)
    for row in csv.DictReader(sys.stdin):
        c.update(row.get("time"), row.get("x"), row.get("y"), row.get("z"))
    c.flush()
    print(json.dumps(c.summary(), indent=2))
