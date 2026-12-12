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

"""Min/max aggregation by time buckets: what a plot of a series shows at a given width, with far fewer points.

The buckets are on a fixed grid: bucket ``k`` holds the times ``[k * width, (k + 1) * width)`` (seconds since
1970), whatever the range asked, so that a bucket has the same bounds from one query to the next (the Live mode of
the Plot page appends new buckets to those it holds, and asks again for the last one, still filling).

Each bucket gives its min at the time of its min and its max at the time of its max, in time order (one point when
they are the same row): peaks are drawn where they happened. The database loaders compute the same in their query
(``AFileMgr.loadAggregated``); ``minmax_buckets`` does it in pandas, for the others and for CSV files.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

# "nice" bucket widths: 1, 2 and 5 times a power of 10 (seconds), so that a slightly different width of the plot
# (a resize, a scrollbar) keeps the same grid
_NICE = (1.0, 2.0, 5.0)
MIN_BUCKET = 1e-6


def nice_bucket(span: float, pixels: int) -> float:
    """The bucket width (seconds) to show span seconds on pixels pixels: span / pixels, rounded down to 1, 2 or 5
    times a power of 10 (so a bucket is at most a pixel, and at least half of one), at least a microsecond (the
    resolution of the times of the databases)."""
    raw = max(MIN_BUCKET, float(span) / max(1, int(pixels)))
    exp = math.floor(math.log10(raw) + 1e-9)
    w = max(m * 10 ** exp for m in _NICE if m * 10 ** exp <= raw * (1 + 1e-9))
    return max(MIN_BUCKET, float(f"{w:.6g}"))


def buckets_at_most(span: float, count: int) -> int:
    """The pixels to give nice_bucket so that span holds at most count buckets: the bucket rounded up to 1, 2 or 5
    times a power of 10 instead of down (a budget of points, not a width to fill)."""
    raw = max(MIN_BUCKET, float(span) / max(1, int(count)))
    exp = math.floor(math.log10(raw) - 1e-9)
    w = min(m * 10 ** e for e in (exp, exp + 1) for m in _NICE if m * 10 ** e >= raw * (1 - 1e-9))
    return max(1, int(math.floor(float(span) / w * (1 + 1e-9))))


def bucket_start(t: float, width: float) -> float:
    """The start of the bucket holding the time t."""
    return math.floor(t / width) * width


def minmax_buckets(frame: pd.DataFrame | pd.Series, width: float) -> pd.DataFrame:
    """The min and the max of each bucket of width seconds of a series indexed by seconds (a one-column DataFrame
    or a Series), at their own times, in time order; the empty values dropped. Several columns: each one alone,
    the union of their times kept (the columns of a row picked for one of them come with it)."""
    df = frame.to_frame() if isinstance(frame, pd.Series) else frame
    if df is None or not len(df):
        return df if df is not None else pd.DataFrame()
    t = np.asarray(df.index, dtype="float64")
    ids = np.floor(t / width).astype("int64")
    keep = np.zeros(len(df), dtype=bool)
    for col in range(df.shape[1]):
        values = pd.to_numeric(df.iloc[:, col], errors="coerce").to_numpy(dtype="float64")
        ok = ~np.isnan(values)
        if not ok.any():
            continue
        pos = np.flatnonzero(ok)
        s = pd.Series(values[pos], index=pos)
        g = s.groupby(ids[pos])
        keep[g.idxmin().to_numpy()] = True
        keep[g.idxmax().to_numpy()] = True
    return df.iloc[np.flatnonzero(keep)]


def from_bucket_rows(name: str, tmin, vmin, tmax, vmax) -> pd.DataFrame:
    """A one-column DataFrame indexed by seconds from the rows of an aggregated query: for each bucket, the time
    (seconds) and value of its min, then of its max. A row of one point (min and max the same) gives it once."""
    tmin, vmin, tmax, vmax = (np.asarray(a, dtype="float64") for a in (tmin, vmin, tmax, vmax))
    t = np.concatenate([tmin, tmax])
    v = np.concatenate([vmin, vmax])
    ok = ~(np.isnan(t) | np.isnan(v))
    df = pd.DataFrame({name: v[ok]}, index=t[ok])
    df = df[~df.index.duplicated(keep="first")].sort_index(kind="stable")
    return df


def align_xyz(frames: list[pd.DataFrame | pd.Series]) -> pd.DataFrame:
    """The 3D points of three min/max series (X, Y, Z), each held by time buckets at its own times: at every time
    one of them has a value (its min or its max of a bucket), the other two interpolated in time between their own
    values. The extremes of each axis are kept where they happened (a short excursion stays seen); the coordinates
    interpolated are off by at most what that axis moves within one bucket. Only the times all three cover: {x, y,
    z} by time, in time order."""
    series = []
    for f in frames:
        s = f.iloc[:, 0] if isinstance(f, pd.DataFrame) else f
        s = pd.to_numeric(s, errors="coerce").dropna()
        s = s[~s.index.duplicated(keep="last")].sort_index()
        series.append(s)
    if any(not len(s) for s in series):
        return pd.DataFrame({"x": [], "y": [], "z": []}, dtype="float64")
    t0 = max(float(s.index[0]) for s in series)
    t1 = min(float(s.index[-1]) for s in series)
    times = np.unique(np.concatenate([np.asarray(s.index, dtype="float64") for s in series]))
    times = times[(times >= t0) & (times <= t1)]
    cols = {name: np.interp(times, np.asarray(s.index, dtype="float64"), s.to_numpy(dtype="float64"))
            for name, s in zip("xyz", series)}
    return pd.DataFrame(cols, index=times)
