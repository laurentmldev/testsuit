# Copyright (C) 2026 Laurent Millet-Lacombe
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# This file is part of testsuit.
# testsuit is free software: you can redistribute it and/or modify it under the terms of the GNU Affero
# General Public License as published by the Free Software Foundation, either version 3 of the License,
# or (at your option) any later version.
# testsuit is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without even the
# implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU Affero General
# Public License for more details.
# You should have received a copy of the GNU Affero General Public License along with testsuit. If not,
# see <https://www.gnu.org/licenses/>.

"""The modifier chain of the Extract tool: steps applied one after the other to each parameter, a DataFrame indexed
by time in seconds (float, since 1970 or since the start of a recording), one column per value::

    [{"type": "lowpass", "method": "butterworth", "cutoff": "5", "order": "4"},
     {"type": "downsample", "method": "bucket", "period": "100ms", "aggregate": "mean"},
     {"type": "timeOffset", "offset": "2024-10-12 00:00:00"}]

STEPS describes every step type and its parameters (what the page shows: label, hint, options, default, and
``when``: shown only for these values of another parameter). check_steps() checks a chain before it runs (the
first wrong step named), apply_steps() runs it. The steps:

- timeOffset: adds a duration or a date to the times (12584s, 3h, 2024-10-12 00:00:00, now), or a clock drift: a
  parameter whose value at each time is the offset to add there (datatoolbox.applyClockDrift, as the file loaders
  apply shiftDateSec), only the times within those of the drift kept;
- verticalOffset: adds a number to the values, or autoz[:<N>s] (minus their mean over the first N seconds);
- scale: multiplies the values by a factor (unit conversion: 1e-3, 9.81);
- downsample: bucket (one row per period: mean, median, min, max, first or last), minmax (the rows of the min and the
  max of each period: peaks kept) or lttb (Largest Triangle Three Buckets: N points keeping the shape of the curve);
- lowpass, highpass: butterworth or bessel (scipy, order 1 to 8, cutoff in Hz), or moving-average (a window in
  seconds; its high-pass is the signal minus its moving average); zero-phase (forward and backward) or causal.

The filters need a constant sample rate: each parameter is cut into its continuous segments (a gap: more than
GAP_FACTOR sample periods without data) and each segment is filtered alone, at the median rate of the parameter;
a parameter whose sampling is irregular is refused (a downsample bucket step before the filter makes it regular).

parse_instant_ns() reads the dates of the time ranges (Extract's min/max date, the range of Delete DB data) to the
nanosecond: 2024-10-12 12:13:00.123456 (UTC unless it gives its offset), or seconds since 1970 (1728735180.123456).
"""
from __future__ import annotations

import math
import re
from decimal import Decimal, InvalidOperation

import numpy as np
import pandas as pd

GAP_FACTOR = 5          # more than this many median sample periods without data: a gap, segments filtered apart
JITTER_MAX = 0.1        # the spread of the sample periods (5th to 95th percentile) allowed, relative to the median

_METHODS_FILTER = ["butterworth", "bessel", "moving-average"]
_IIR = ["butterworth", "bessel"]
_FILTER_PARAMS = [
    {"key": "method", "label": "Method", "options": _METHODS_FILTER, "default": "butterworth",
     "hint": "butterworth: flat pass band; bessel: no overshoot on steps; moving-average: a window",
     "help": "Butterworth is the usual choice: flat in the pass band, a sharp cut. Bessel keeps the shape of steps "
             "(no overshoot or ringing) at the price of a gentler cut. Moving-average is the simplest: each value "
             "becomes the mean of a window around it."},
    {"key": "cutoff", "label": "Cutoff (Hz)", "hint": "the -3 dB frequency, below half the sample rate: 5, 0.5",
     "help": "The frequency where the signal is attenuated by 3 dB (to 71 %). It must be below half the sample rate "
             "of the parameter (Inspect shows it). Low-pass: what is slower than this stays; high-pass: what is faster.",
     "when": {"method": _IIR}},
    {"key": "order", "label": "Order", "options": [str(i) for i in range(1, 9)], "default": "4",
     "hint": "steeper with a higher order (zero-phase doubles it)",
     "help": "How sharp the cut is: each order adds 6 dB per octave. 2 to 4 suits most data; a high order on a low "
             "cutoff can be unstable.", "when": {"method": _IIR}},
    {"key": "window", "label": "Window", "hint": "a duration: 200ms, 2s",
     "help": "The length of the window averaged, as a duration (200ms, 2s). A longer window smooths more; a "
             "high-pass is the signal minus this average.", "when": {"method": ["moving-average"]}},
    {"key": "phase", "label": "Phase", "options": ["zero", "causal"], "default": "zero",
     "hint": "zero: forward and backward, no delay; causal: as a real-time filter would, with its delay",
     "help": "Zero keeps the filtered curve aligned in time with the original (the filter runs forward and backward, "
             "so its order doubles). Causal gives what a real-time filter would have output, delayed and with its "
             "phase shift."},
]

STEPS: list[dict] = [
    {"type": "timeOffset", "label": "Time offset", "hint": "adds a duration or a date to the times, or the value of "
     "a clock drift parameter at each time",
     "help": "Shifts the times of the parameters, to line up recordings of different clocks or to move them to another "
             "date. Either one offset for all times (a duration, or a date the first time is moved to), or a clock "
             "drift: a parameter that holds, at each time, the seconds to add.", "params": [
        {"key": "by", "label": "From", "options": ["value", "parameter"], "default": "value",
         "hint": "value: one offset for every time; parameter: a clock drift, its value (s) at each time",
         "help": "Value: the same shift everywhere. Parameter: the shift changes along the recording, read from "
                 "another parameter of the input (a clock drift measured against a reference)."},
        {"key": "offset", "label": "Offset", "hint": "12584s, -3h, 1.5D, 2024-10-12 00:00:00 (UTC), now",
         "help": "A duration to add (12584s, -3h, 1.5D; negative to go back), or a date the times are moved to "
                 "(2024-10-12 00:00:00, UTC unless it gives its offset), or now.", "when": {"by": ["value"]}},
        {"key": "param", "label": "Drift parameter", "hint": "a parameter of the input: its value (s) is added at each "
         "time, interpolated",
         "help": "Pick the parameter that holds the correction in seconds. Its value at each time is added to the "
                 "times, interpolated between its samples; only the times within the drift are kept.",
         "when": {"by": ["parameter"]}},
        {"key": "inverted", "label": "Inverted", "options": ["no", "yes"], "default": "no",
         "hint": "yes: the drift is indexed by the corrected times and holds the opposite correction",
         "help": "Leave at no when the drift is read at the times as recorded. Yes when it was measured on the "
                 "corrected time scale and holds the opposite correction.", "when": {"by": ["parameter"]}},
    ]},
    {"type": "verticalOffset", "label": "Vertical offset", "hint": "adds a number to the values, or zeroes them",
     "help": "Adds a constant to every value of the parameters: a sensor offset, a unit zero. autoz removes the mean "
             "of the first seconds, to zero a signal measured at rest.",
     "params": [{"key": "offset", "label": "Offset", "hint": "42, -2.5, autoz (first 1 s), autoz:5s",
                 "help": "A number added to the values (negative to subtract), or autoz: minus the mean of the first "
                         "second; autoz:5s: minus the mean of the first 5 seconds."}]},
    {"type": "scale", "label": "Scale", "hint": "multiplies the values",
     "help": "Multiplies every value by a factor: a unit conversion (mV to V: 1e-3), a gain, a sign change. Applied "
             "after any vertical offset placed before it in the chain.", "params": [
        {"key": "factor", "label": "Factor", "hint": "1e-3, 9.81, -1",
         "help": "A number: 1e-3 for milli, 9.81 for g to m/s², -1 to flip the sign."}]},
    {"type": "downsample", "label": "Downsample", "hint": "fewer rows",
     "help": "Keeps fewer rows: a smaller file, a lighter database, or a constant sample rate before a filter. "
             "Several parameters are brought to the same rows.", "params": [
        {"key": "method", "label": "Method", "options": ["bucket", "minmax", "lttb"], "default": "bucket",
         "hint": "bucket: one row per period; minmax: the min and max of each period (peaks kept); "
                 "lttb: N points keeping the shape (for plots)",
         "help": "Bucket: one row per period, the mean (or another aggregate) of its values. Minmax: the rows of the "
                 "lowest and highest value of each period, so peaks survive. LTTB: a fixed number of points chosen to "
                 "keep the look of the curve."},
        {"key": "period", "label": "Period", "hint": "100ms, 1s, 5m",
         "help": "The length of a bucket, as a duration. One row is written per period.",
         "when": {"method": ["bucket", "minmax"]}},
        {"key": "aggregate", "label": "Aggregate", "options": ["mean", "median", "min", "max", "first", "last"],
         "default": "mean", "help": "What each bucket keeps: the mean, median, minimum, maximum, or its first or last value.",
         "when": {"method": ["bucket"]}},
        {"key": "points", "label": "Points", "hint": "the number of points kept: 2000",
         "help": "How many points to keep in all; fewer than the parameter has.", "when": {"method": ["lttb"]}},
    ]},
    {"type": "lowpass", "label": "Low-pass filter", "hint": "keeps the slow variations",
     "help": "Removes what changes faster than the cutoff: noise, vibration. The parameters need a constant sample "
             "rate (a gap cuts them in segments filtered apart); downsample first when the sampling is irregular.",
     "params": _FILTER_PARAMS},
    {"type": "highpass", "label": "High-pass filter", "hint": "removes the slow variations (drift, offset)",
     "help": "Removes what changes slower than the cutoff: a drift, a constant offset, leaving the oscillations. "
             "Same constant sample rate needed as the low-pass.",
     "params": _FILTER_PARAMS},
]
_BY_TYPE = {s["type"]: s for s in STEPS}
_DURATION = re.compile(r"\s*([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*(ns|us|µs|ms|s|m|min|h|D|d)?\s*")
_UNITS = {"ns": 1e-9, "us": 1e-6, "µs": 1e-6, "ms": 1e-3, "s": 1.0, "m": 60.0, "min": 60.0, "h": 3600.0,
          "D": 86400.0, "d": 86400.0, None: 1.0}
_VERTICAL = re.compile(r"autoz(?::(\d+(?:\.\d+)?)s)?")


class StepError(ValueError):
    """A step that is not valid, or that cannot be applied to a parameter."""


def duration_sec(text: str) -> float:
    """A duration in seconds: 100ms, 2s, 5m, 1.5h, 1D (a number alone: seconds)."""
    m = _DURATION.fullmatch(str(text))
    if not m:
        raise StepError(f"'{text}' is not a duration (100ms, 2s, 5m, 1h)")
    return float(m[1]) * _UNITS[m[2]]


def parse_instant_ns(value) -> int | None:
    """A date to the nanosecond, since 1970 (UTC): '2024-10-12 12:13:00.123456' (UTC unless it gives its offset,
    '...+02:00'), or seconds since 1970 ('1728735180.123456', read exactly: no float rounding). None: empty."""
    if value is None or str(value).strip() == "":
        return None
    text = str(value).strip()
    if re.fullmatch(r"[-+]?\d+(\.\d+)?", text):
        try:
            return int((Decimal(text) * 1_000_000_000).to_integral_value())
        except InvalidOperation as e:
            raise StepError(f"'{text}' is not a date") from e
    try:
        ts = pd.Timestamp(text)
    except (TypeError, ValueError) as e:
        raise StepError(f"'{text}' is not a date: give 2024-10-12 12:13:00.123456 (UTC) or seconds since "
                        "1970 (1728735180.123456)") from e
    if ts is pd.NaT:
        raise StepError(f"'{text}' is not a date")
    if ts.tzinfo is not None:
        ts = ts.tz_convert("UTC").tz_localize(None)
    return int(ts.value)


def _param(step: dict, key: str, spec: dict) -> str:
    p = next(p for p in spec["params"] if p["key"] == key)
    return str(step.get(key) if step.get(key) not in (None, "") else p.get("default", "")).strip()


def _shown(step: dict, spec: dict, p: dict) -> bool:
    return all(_param(step, k, spec) in v for k, v in (p.get("when") or {}).items())


def check_steps(steps) -> list[dict]:
    """The chain as it runs: each step {type, ...its parameters (defaults filled, those not shown left out)},
    checked; StepError names the first step that is wrong ("step 2 (Low-pass filter): ...")."""
    if steps in (None, ""):
        return []
    if not isinstance(steps, list):
        raise StepError("steps: a list is expected")
    out = []
    for i, step in enumerate(steps, 1):
        if not isinstance(step, dict) or step.get("type") not in _BY_TYPE:
            known = ", ".join(_BY_TYPE)
            raise StepError(f"step {i}: unknown type '{(step or {}).get('type') if isinstance(step, dict) else step}'"
                            f" (known: {known})")
        spec = _BY_TYPE[step["type"]]
        clean = {"type": step["type"]}
        for p in spec["params"]:
            if _shown(step, spec, p):
                v = _param(step, p["key"], spec)
                if v:
                    clean[p["key"]] = v
        try:
            _check(clean)
        except StepError as e:
            raise StepError(f"step {i} ({spec['label']}): {e}") from None
        out.append(clean)
    return out


def _check(step: dict) -> None:
    t = step["type"]
    if t == "timeOffset":
        if step.get("by") == "parameter":
            if not step.get("param"):
                raise StepError("give the drift parameter")
            return
        if "offset" not in step:
            raise StepError("give the offset")
        offset_sec(step)
    elif t == "verticalOffset":
        v = step.get("offset", "")
        if not v:
            raise StepError("give the offset")
        if not _VERTICAL.fullmatch(v):
            _number(v, "offset")
    elif t == "scale":
        if "factor" not in step:
            raise StepError("give the factor")
        _number(step["factor"], "factor")
    elif t == "downsample":
        if step["method"] in ("bucket", "minmax"):
            if "period" not in step:
                raise StepError("give the period")
            if duration_sec(step["period"]) <= 0:
                raise StepError("the period must be positive")
        else:
            n = step.get("points", "")
            if not n.isdigit() or int(n) < 3:
                raise StepError("points: a whole number, 3 or more")
    else:       # lowpass, highpass
        if step["method"] in _IIR:
            if "cutoff" not in step:
                raise StepError("give the cutoff frequency")
            if _number(step["cutoff"], "cutoff") <= 0:
                raise StepError("the cutoff must be positive")
        else:
            if "window" not in step:
                raise StepError("give the window")
            if duration_sec(step["window"]) <= 0:
                raise StepError("the window must be positive")


def _number(text: str, what: str) -> float:
    try:
        v = float(text)
    except ValueError:
        raise StepError(f"{what}: '{text}' is not a number") from None
    if not math.isfinite(v):
        raise StepError(f"{what}: a finite number is expected")
    return v


def offset_sec(step: dict) -> float:
    """The seconds a timeOffset step adds: a duration, or a date (seconds since 1970), or now."""
    v = step["offset"]
    if v == "now":
        return pd.Timestamp.now(tz="UTC").value / 1e9
    if _DURATION.fullmatch(v):
        return duration_sec(v)
    try:
        return parse_instant_ns(v) / 1e9
    except StepError:
        raise StepError(f"'{v}' is neither a duration (12584s, 3h) nor a date (2024-10-12 00:00:00)") from None


# ── applying the chain ─────────────────────────────────────────────────

def apply_steps(df: pd.DataFrame, steps: list[dict]) -> pd.DataFrame:
    """The parameter (index: seconds, sorted) through every step of a checked chain (check_steps)."""
    for i, step in enumerate(steps, 1):
        if not len(df):
            return df
        try:
            df = _APPLY[step["type"]](df, step)
        except StepError as e:
            raise StepError(f"step {i} ({_BY_TYPE[step['type']]['label']}): {e}") from None
    return df


def _numeric(df: pd.DataFrame) -> pd.DataFrame:
    bad = [c for c in df.columns if not pd.api.types.is_numeric_dtype(df[c]) or pd.api.types.is_bool_dtype(df[c])]
    if bad:
        raise StepError(f"'{bad[0]}' holds text or booleans, not numbers")
    return df.astype("float64")


def _time_offset(df: pd.DataFrame, step: dict) -> pd.DataFrame:
    if step.get("by") != "parameter":
        return df.set_axis(df.index.to_numpy(dtype="float64") + offset_sec(step))
    from testsuit.datatools.datatoolbox import applyClockDrift
    drift = step.get("_drift")
    if drift is None:
        raise StepError(f"the drift parameter '{step['param']}' is not loaded")
    out = applyClockDrift(df, drift, step.get("inverted") == "yes")
    if out is None:
        raise StepError(f"the times of the drift parameter '{step['param']}' do not overlap those of the parameter")
    return out


def _vertical_offset(df: pd.DataFrame, step: dict) -> pd.DataFrame:
    df = _numeric(df)
    m = _VERTICAL.fullmatch(step["offset"])
    if not m:
        return df + float(step["offset"])
    seconds = float(m[1]) if m[1] else 1.0
    t = df.index.to_numpy(dtype="float64")
    return df - df[t < t[0] + seconds].mean()


def _scale(df: pd.DataFrame, step: dict) -> pd.DataFrame:
    return _numeric(df) * float(step["factor"])


def _per_column(df: pd.DataFrame, fn) -> pd.DataFrame:
    """fn(times, values) -> (times, values) on each column alone (without its missing values), joined back."""
    parts = []
    for c in df.columns:
        s = df[c].dropna()
        if not len(s):
            continue
        t, v = fn(s.index.to_numpy(dtype="float64"), s.to_numpy(dtype="float64"))
        parts.append(pd.DataFrame({c: v}, index=t))
    if not parts:
        return df.iloc[:0]
    out = parts[0] if len(parts) == 1 else parts[0].join(parts[1:], how="outer")
    return out.sort_index()


def _downsample(df: pd.DataFrame, step: dict) -> pd.DataFrame:
    method = step["method"]
    if method == "bucket":
        period = duration_sec(step["period"])
        agg = step.get("aggregate", "mean")
        if agg not in ("first", "last"):
            df = _numeric(df)
        t = df.index.to_numpy(dtype="float64")
        buckets = np.floor(t / period) * period
        out = df.groupby(buckets, sort=True).agg(agg)
        return out.dropna(how="all")
    df = _numeric(df)
    if method == "minmax":
        period = duration_sec(step["period"])
        return _per_column(df, lambda t, v: _minmax(t, v, period))
    n = int(step["points"])
    return _per_column(df, lambda t, v: _lttb(t, v, n))


def _minmax(t: np.ndarray, v: np.ndarray, period: float):
    buckets = np.floor(t / period)
    frame = pd.DataFrame({"b": buckets, "v": v, "i": np.arange(len(v))})
    g = frame.groupby("b", sort=True)["v"]
    keep = np.unique(np.concatenate([g.idxmin().to_numpy(), g.idxmax().to_numpy()]))
    return t[keep], v[keep]


def _lttb(t: np.ndarray, v: np.ndarray, n: int):
    """Largest Triangle Three Buckets (Steinarsson, 2013): the first and last points, then in each of n-2 buckets the
    point making the largest triangle with the point kept before and the mean of the next bucket."""
    size = len(t)
    if n >= size:
        return t, v
    edges = np.linspace(1, size - 1, n - 1).astype(int)       # n-2 buckets over the points between the ends
    kept = [0]
    a = 0
    for b in range(n - 2):
        lo, hi = edges[b], max(edges[b + 1], edges[b] + 1)
        nlo, nhi = hi, (edges[b + 2] if b + 2 < len(edges) else size)
        nlo, nhi = min(nlo, size - 1), max(min(nhi, size), min(nlo, size - 1) + 1)
        ct, cv = t[nlo:nhi].mean(), v[nlo:nhi].mean()
        area = np.abs((t[a] - ct) * (v[lo:hi] - v[a]) - (t[a] - t[lo:hi]) * (cv - v[a]))
        a = lo + int(np.argmax(area))
        kept.append(a)
    kept.append(size - 1)
    kept = np.unique(kept)
    return t[kept], v[kept]


def _filter(df: pd.DataFrame, step: dict) -> pd.DataFrame:
    df = _numeric(df)
    high = step["type"] == "highpass"
    return _per_column(df, lambda t, v: (t, _filter_column(t, v, step, high)))


def _segments(t: np.ndarray) -> tuple[float, list[slice]]:
    """(the median sample period, the continuous segments: cut where more than GAP_FACTOR periods are missing);
    StepError when the sampling is irregular."""
    if len(t) < 2:
        return 0.0, [slice(0, len(t))]
    dt = np.diff(t)
    median = float(np.median(dt))
    if median <= 0:
        raise StepError("several values at the same time: downsample (bucket) first")
    gaps = np.nonzero(dt > GAP_FACTOR * median)[0]
    inner = np.delete(dt, gaps)
    if len(inner) >= 10:
        lo, hi = np.percentile(inner, [5, 95])
        if (hi - lo) / median > JITTER_MAX:
            raise StepError(f"the sampling is irregular (periods from {lo:.6g} s to {hi:.6g} s): filters need a "
                            "constant rate, add a Downsample (bucket) step before")
    bounds = [0, *(gaps + 1).tolist(), len(t)]
    return median, [slice(a, b) for a, b in zip(bounds, bounds[1:])]


def _filter_column(t: np.ndarray, v: np.ndarray, step: dict, high: bool) -> np.ndarray:
    period, segments = _segments(t)
    out = np.empty_like(v)
    method, causal = step["method"], step.get("phase") == "causal"
    if method in _IIR:
        from scipy import signal
        fs = 1.0 / period if period else 0.0
        cutoff = float(step["cutoff"])
        if period and cutoff >= fs / 2:
            raise StepError(f"the cutoff ({cutoff:g} Hz) must be below half the sample rate ({fs / 2:.6g} Hz)")
        order = int(step.get("order", "4"))
        design = signal.butter if method == "butterworth" else signal.bessel
        kw = {} if method == "butterworth" else {"norm": "phase"}
        sos = design(order, cutoff, btype="highpass" if high else "lowpass", fs=fs, output="sos", **kw) if period else None
    else:
        window = max(1, int(round(duration_sec(step["window"]) / period))) if period else 1
    for seg in segments:
        x = v[seg]
        if len(x) < 2:
            out[seg] = 0.0 if high else x
            continue
        if method in _IIR:
            from scipy import signal
            if causal:
                zi = signal.sosfilt_zi(sos) * x[0]
                y, _ = signal.sosfilt(sos, x, zi=zi)
            else:
                padlen = min(3 * (2 * len(sos) + 1), len(x) - 1)
                y = signal.sosfiltfilt(sos, x, padlen=padlen)
        else:
            s = pd.Series(x)
            y = s.rolling(window, center=not causal, min_periods=1).mean().to_numpy()
            y = x - y if high else y
        out[seg] = y
    return out


_APPLY = {"timeOffset": _time_offset, "verticalOffset": _vertical_offset, "scale": _scale,
          "downsample": _downsample, "lowpass": _filter, "highpass": _filter}


def describe_steps(steps: list[dict]) -> str:
    """The chain as people read it, in the order applied: "1. Low-pass filter (method butterworth, cutoff 5,
    order 4, phase zero); 2. Downsample (method bucket, period 1s, aggregate mean)" (its parameters as checked:
    check_steps; private ones, _..., left out)."""
    labels = {s["type"]: s for s in STEPS}
    out = []
    for i, step in enumerate(steps, 1):
        spec = labels.get(step["type"], {"label": step["type"], "params": []})
        names = {p["key"]: p["label"].split(" (")[0].lower() for p in spec["params"]}
        args = ", ".join(f"{names.get(k, k)} {v}" for k, v in step.items() if k != "type" and not k.startswith("_"))
        out.append(f"{i}. {spec['label']}" + (f" ({args})" if args else ""))
    return "; ".join(out)


def order_warnings(steps: list[dict]) -> list[str]:
    """Advice on the order of a chain: a decimation (minmax, lttb, or a bucket that is not a mean) before a
    filter aliases what the filter would have removed."""
    out = []
    for i, s in enumerate(steps):
        if s["type"] == "downsample" and (s["method"] != "bucket" or s.get("aggregate", "mean") not in ("mean", "median")):
            if any(x["type"] in ("lowpass", "highpass") for x in steps[i + 1:]):
                out.append(f"step {i + 1} ({s['method']}) decimates before a filter: put the low-pass first to avoid "
                           "aliasing")
    return out
