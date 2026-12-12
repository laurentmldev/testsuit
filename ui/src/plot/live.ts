// Copyright (C) 2026 Laurent Millet-Lacombe
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// This file is part of testsuit.
// testsuit is free software: you can redistribute it and/or modify it under the terms of the GNU Affero
// General Public License as published by the Free Software Foundation, either version 3 of the License,
// or (at your option) any later version.
// testsuit is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without even the
// implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU Affero General
// Public License for more details.
// You should have received a copy of the GNU Affero General Public License along with testsuit. If not,
// see <https://www.gnu.org/licenses/>.

// The Live mode of the Plot page: the lines of the figure that follow a database or a CSV file being written
// (routes /plot/live and /plot/live/detail, testsuit.exploit.editor.live). The server sends the whole figure once,
// then at each refresh only the points from a time on, for each line followed; the page keeps the window. A zoom
// asks for the range shown at its own resolution (the detail), drawn over the window, which keeps coming.

/** What the server offers ([plot] of testsuit.toml). */
export interface LiveSettings { enabled: boolean; max_rate: number; window: number; max_window: number }

/** The answer of a refresh. */
export interface LiveAnswer {
  figure?: any; series?: { index: number; since: number | null; x: (number | null)[]; y: (number | null)[]; z?: (number | null)[]; t?: number[] }[];
  signature: [string, string][]; start: number | null; newest: number | null; lag: number | null; bucket: number;
  window: number; throttled: boolean; errors: Record<string, string>; dropped: number; status: LiveStatus;
  traces: { id: string; points: number; shown: number; error: string | null; series: number[] }[];
}

/** The connection light (LiveFeeds.status): the worst state of the sources followed. state: ok (new values come), quiet
 * (connected, nothing new for a while, or no value at all: empty), slow (the last query took longer than a refresh),
 * error (kind: credentials, unreachable, missing, query; tried again in retry seconds). Seconds: last (since the last
 * query that succeeded), quiet (since new values came), took (the slowest last query). */
export interface LiveStatus {
  state: "ok" | "quiet" | "slow" | "error"; kind: "credentials" | "unreachable" | "missing" | "query" | null;
  error: string | null; retry: number | null; last: number | null; quiet: number | null; empty: boolean; took: number;
}

/** A line followed: in 2D, y against the time x; in 3D, the points (x, y, z) at the times t. */
export interface Line { x: number[]; y: (number | null)[]; z?: (number | null)[]; t?: number[] }

/** The times of a line's points, by which it is kept: t in 3D, x in 2D. */
export const timesOf = (line: Line): number[] => line.t ?? line.x;

/** The points [from, to) of a line. */
export function sliceLine(line: Line, from: number, to?: number): Line {
  const out: Line = { x: line.x.slice(from, to), y: line.y.slice(from, to) };
  if (line.t) { out.t = line.t.slice(from, to); out.z = (line.z || []).slice(from, to); }
  return out;
}

/** The detail of a zoom: the lines followed within [x0, x1] (seconds), by index of line. */
export interface Detail { x0: number; x1: number; lines: Record<number, Line> }

export const RATES = [0.2, 0.5, 1, 2, 5, 10];

/** Seconds of a time frame typed: "30s", "10m", "2h", "1d", or seconds; null when it is not one. */
export function windowSeconds(text: string): number | null {
  const m = /^\s*(\d+(?:\.\d+)?)\s*(s|sec|m|min|h|d)?\s*$/i.exec(text);
  if (!m) return null;
  const unit = ({ s: 1, sec: 1, m: 60, min: 60, h: 3600, d: 86400 } as Record<string, number>)[(m[2] || "s").toLowerCase()];
  return Number(m[1]) * unit;
}

/** "10m" of 600 seconds. */
export function windowText(seconds: number): string {
  for (const [u, n] of [["d", 86400], ["h", 3600], ["m", 60]] as [string, number][]) if (seconds >= n && seconds % n === 0) return `${seconds / n}${u}`;
  return `${seconds}s`;
}

/** The lines of a figure sent whole, as the page keeps them. */
export function linesOf(figure: any): Line[] {
  return (figure?.data || []).map((d: any) => {
    const line: Line = { x: Array.from(d.x || []) as number[], y: Array.from(d.y || []) as (number | null)[] };
    if (d.type === "scatter3d") { line.z = Array.from(d.z || []) as (number | null)[]; line.t = Array.from(d.customdata || []) as number[]; }
    return line;
  });
}

/** The points of a refresh applied to the lines kept: those from since on replaced, then those before start dropped
 * (start: where the window begins, in the unit of x). */
export function applySeries(lines: Line[], series: LiveAnswer["series"], start: number | null): void {
  for (const s of series || []) {
    const line = lines[s.index];
    if (!line) continue;
    const times = timesOf(line);
    let keep = times.length;
    if (s.since == null) keep = 0;
    else while (keep > 0 && times[keep - 1] >= s.since) keep--;
    const kept = sliceLine(line, 0, keep);
    line.x = kept.x.concat(s.x as number[]);
    line.y = kept.y.concat(s.y);
    if (line.t) { line.t = kept.t!.concat(s.t || []); line.z = kept.z!.concat(s.z || []); }
  }
  if (start == null) return;
  for (const line of lines) {
    const times = timesOf(line);
    let drop = 0;
    while (drop < times.length && times[drop] < start) drop++;
    if (drop) Object.assign(line, sliceLine(line, drop));
  }
}

/** A line as drawn: the window kept, with the detail of a zoom in the place of its points within [x0, x1]
 * (x0 and x1 in the unit of x). */
export function withDetail(line: Line, detail: Line | undefined, x0: number, x1: number): Line {
  if (!detail || !detail.x.length) return line;
  const x: number[] = [], y: (number | null)[] = [];
  let i = 0;
  for (; i < line.x.length && line.x[i] < x0; i++) { x.push(line.x[i]); y.push(line.y[i]); }
  for (let j = 0; j < detail.x.length; j++) { x.push(detail.x[j]); y.push(detail.y[j]); }
  while (i < line.x.length && line.x[i] <= x1) i++;
  for (; i < line.x.length; i++) { x.push(line.x[i]); y.push(line.y[i]); }
  return { x, y };
}

/** "0.4 s", "12 s", "3 min" */
export function ago(seconds: number): string {
  if (seconds < 10) return `${Math.max(0, seconds).toFixed(1)} s`;
  if (seconds < 120) return `${Math.round(seconds)} s`;
  if (seconds < 7200) return `${Math.round(seconds / 60)} min`;
  return `${Math.round(seconds / 3600)} h`;
}

/** "400 ms", "2 s" */
export function duration(seconds: number): string {
  if (seconds < 1e-3) return `${Math.round(seconds * 1e6)} µs`;
  if (seconds < 1) return `${+(seconds * 1e3).toPrecision(3)} ms`;
  return `${+seconds.toPrecision(3)} s`;
}

/** How many points of a line have a time <= xMax (in order). */
export function countUpTo(line: Line, xMax: number): number {
  const times = timesOf(line);
  let lo = 0, hi = times.length;
  while (lo < hi) { const mid = (lo + hi) >> 1; if (times[mid] <= xMax) lo = mid + 1; else hi = mid; }
  return lo;
}

/** The time shown as "now" in Smooth mode: it moves on with the clock, a little behind the newest data received
 * (delay: about one refresh), so that the points of each refresh appear as their time comes instead of all at once.
 * Each refresh nudges its speed (0.5 to 2 times the clock) to keep that delay; far off, it jumps. It never passes the
 * newest data: a source that stops writing stops it. Times in seconds; wall times from performance.now() / 1000. */
export class Playhead {
  private data: number | null = null;
  private wall = 0;
  private speed = 1;
  private newest = -Infinity;
  constructor(public delay: number) {}

  reset(): void { this.data = null; this.speed = 1; this.newest = -Infinity; }

  update(newest: number | null, wall: number): void {
    if (newest == null) return;
    this.newest = newest;
    const target = newest - this.delay;
    if (this.data == null) { this.data = target; this.wall = wall; this.speed = 1; return; }
    const at = this.at(wall);
    const error = target - at;
    if (Math.abs(error) > 5 * this.delay + 2) { this.data = target; this.wall = wall; this.speed = 1; return; }
    this.data = at; this.wall = wall;
    this.speed = Math.min(2, Math.max(0.5, 1 + error / (2 * this.delay)));
  }

  at(wall: number): number {
    if (this.data == null) return this.newest;
    return Math.min(this.newest, this.data + (wall - this.wall) * this.speed);
  }
}
