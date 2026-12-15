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

// The Plot page of the exploit mode (#/plot) and of the sequencer (#/exploit/plot, on the data of its runs): parameters of data files plotted by hand. Pick data files or folders
// (a folder is one data source, read as a whole by FolderParamMgr)
// (every format of the data loaders), find their parameters by name or regex, plot them in 2D (against time)
// or 3D (X, Y, Z), style each trace on its own, then export the figure (PNG, interactive HTML, or the CSV
// of what the view shows). The figure is made by the plotly plot backend of testsuit (routes /plot,
// testsuit.exploit.editor.plots) and drawn here by plotly.js; the page is kept in the browser's storage.
import { can, needs } from "../auth";
import { useEffect, useMemo, useRef, useState } from "react";
import { ApiError, get, post, url } from "../api";
import { PathList, PathPicker, type Info, type Root } from "../exploit/ExploitPage";
import { DatabaseDialog, dbEntries, dbLabels, useDbSources } from "../extract/ExtractPage";
import { classes, MenuButton, notify, setQuery, useRoute } from "../util";
import { tr, trx } from "../i18n";
import { ago, applySeries, countUpTo, duration, linesOf, sliceLine, Playhead, RATES, windowSeconds, windowText, withDetail, type Detail, type Line, type LiveAnswer, type LiveSettings, type LiveStatus } from "./live";

const BASE = "plot";
const STORE = "mxp.plot";

// plotly's default colors: a new trace takes the first one no trace uses
export const PALETTE = ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd", "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22", "#17becf"];
const LINES: [string, string][] = [["solid", tr("Solid")], ["dashed", tr("Dashed")], ["dotted", tr("Dotted")], ["dashdot", tr("Dash-dot")], ["", tr("No line")]];
const MARKERS: [string, string][] = [[",", tr("None")], [".", tr("Dot")], ["o", tr("Circle")], ["x", tr("Cross")], ["d", tr("Diamond")], ["*", tr("Star")], ["2", tr("Triangle")], ["_", tr("Horizontal bar")], ["|", tr("Vertical bar")]];
const DRAWS: [string, string][] = [["default", tr("Straight")], ["steps-post", tr("Steps (post)")], ["steps-pre", tr("Steps (pre)")], ["steps-mid", tr("Steps (mid)")]];
const FILLS: [string, string][] = [["none", tr("None")], ["solid", tr("Solid")], ["gradient", tr("Gradient")]];
// plotly.js config: drag pans (the wheel zooms), and nothing may leave the page: plotly.js 3 shows a
// "Share to Plotly Cloud" button by default, uploading the figure (plotlyBackend.PRIVATE_CONFIG)
export const CONFIG = { responsive: true, scrollZoom: true, displaylogo: false, showSendToCloud: false,
  plotlyServerURL: "", modeBarButtonsToRemove: ["toImage"] };
const POINTS: [number, string][] = [[20000, "20k"], [100000, "100k"], [500000, "500k"], [2000000, "2M"]];
const MAX_LISTED = 400;
// a data source added with this many fields or fewer, its times left out, is plotted at once
const AUTO_PLOT = 3;
export const TIME = /^(time|times|timestamps?|date|dates|datetime|time_?s|t)$/i;

interface Trace {
  id: string; fields: string[]; label: string; color: string; linestyle: string; marker: string; drawstyle: string;
  offset: string; hidden: boolean; width?: string; size?: string; fill?: string;
}
interface Options {
  projection: "2d" | "3d"; title: string; subtitle: string; xLabel: string; yLabel: string; zLabel: string;
  legend: boolean; xTimestamp: boolean; index: string; maxPoints: number;
  // the Live mode (live.ts): on, the time frame typed ("10m"; empty: the server's default), refreshes per second (0: 2),
  // smooth (the points of each refresh shown as their time comes, the x axis sliding, rather than all at once)
  live: boolean; liveWindow: string; liveRate: number; liveSmooth: boolean;
}
interface State { sources: string[]; traces: Trace[]; options: Options }
interface FileInfo { name: string; path: string; type: string; entries: number | null; info: string[]; error: string | null; copy?: string; copySize?: number }
interface SourceInfo { label: string; path: string; folder: boolean; files: FileInfo[]; fields: number }
interface Sources { sources: SourceInfo[]; fields: string[]; total: number; truncated: boolean; warnings?: string[] }
interface TraceReport { id: string; points: number; shown: number; error: string | null; series: number[] }

const OPTIONS: Options = { projection: "2d", title: "", subtitle: "", xLabel: "", yLabel: "", zLabel: "", legend: true,
  xTimestamp: true, index: "", maxPoints: 100000, live: false, liveWindow: "", liveRate: 0, liveSmooth: true };

function load(): State {
  try {
    const s = JSON.parse(localStorage.getItem(STORE) || "null");
    if (s && Array.isArray(s.sources) && Array.isArray(s.traces)) return { sources: s.sources, traces: s.traces, options: { ...OPTIONS, ...s.options } };
  } catch { /* none kept */ }
  return { sources: [], traces: [], options: OPTIONS };
}

// ── plotly.js, served from the plotly package ─────────────

let plotlyLoading: Promise<any> | null = null;
export function plotly(): Promise<any> {
  const w = window as any;
  if (w.Plotly) return Promise.resolve(w.Plotly);
  plotlyLoading ||= new Promise((resolve, reject) => {
    const s = document.createElement("script");
    s.src = url(`${BASE}/plotly.js`);
    s.onload = () => resolve(w.Plotly);
    s.onerror = () => { plotlyLoading = null; reject(new Error(tr("plotly.js could not be loaded"))); };
    document.head.appendChild(s);
  });
  return plotlyLoading;
}

/** The figure in the colors of the page (light or dark), filling its box. */
export function themed(fig: any, uirevision: string): any {
  const css = getComputedStyle(document.documentElement);
  const v = (n: string) => css.getPropertyValue(n).trim();
  const text = v("--text"), grid = v("--border"), panel = v("--panel");
  const axis = { gridcolor: grid, zerolinecolor: grid, linecolor: grid, color: text };
  const layout = { ...fig.layout, autosize: true, uirevision, paper_bgcolor: panel, plot_bgcolor: panel, dragmode: "pan",
    font: { ...(fig.layout?.font || {}), color: text }, legend: { ...(fig.layout?.legend || {}), bgcolor: panel + "cc", font: { color: text } },
    xaxis: { ...(fig.layout?.xaxis || {}), ...axis }, yaxis: { ...(fig.layout?.yaxis || {}), ...axis },
    margin: { l: 70, r: 20, t: fig.layout?.title?.text ? 80 : 30, b: 60 } };
  if (layout.scene) layout.scene = { ...layout.scene, bgcolor: panel, xaxis: { ...layout.scene.xaxis, ...axis, backgroundcolor: panel },
    yaxis: { ...layout.scene.yaxis, ...axis, backgroundcolor: panel }, zaxis: { ...layout.scene.zaxis, ...axis, backgroundcolor: panel } };
  delete layout.width; delete layout.height;
  return { data: fig.data, layout };
}

/** The value of a line of the figure (its calcdata: points {x, y}, x in order) at x: interpolated, or held
 * as the line draws it in steps; null outside the line. */
function valueAt(points: any[] | undefined, x: number, drawstyle: string): number | null {
  if (!points?.length || x < points[0].x || x > points[points.length - 1].x) return null;
  let lo = 0, hi = points.length - 1;
  while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (points[mid].x <= x) lo = mid; else hi = mid; }
  const p = points[lo], q = points[hi];
  if (!Number.isFinite(p.y) || !Number.isFinite(q.y)) return null;
  if (q.x === p.x || drawstyle === "steps-post") return x >= q.x ? q.y : p.y;
  if (drawstyle === "steps-pre") return x <= p.x ? p.y : q.y;
  if (drawstyle === "steps-mid") return x < (p.x + q.x) / 2 ? p.y : q.y;
  return p.y + ((q.y - p.y) * (x - p.x)) / (q.x - p.x);
}

const fmt = (v: number) => (Math.abs(v) >= 1e5 || (Math.abs(v) < 1e-3 && v !== 0) ? v.toExponential(3) : String(Math.round(v * 1e4) / 1e4));

/** Seconds of a date of plotly's date axis ("2026-11-18 09:30:12.5", UTC), or the number itself. */
function seconds(v: any): number {
  if (typeof v === "number") return v;
  return Date.parse(String(v).replace(" ", "T") + "Z") / 1000;
}

/** The fields matching a filter: words anywhere (case ignored), or regexes, "file::param". */
function matcher(filter: string): (field: string) => boolean {
  const f = filter.trim();
  if (!f) return () => true;
  const re = (s: string) => { try { return new RegExp(s, "i"); } catch { return null; } };
  if (f.includes("::")) {
    const [file, param] = f.split("::", 2);
    const rf = re(file), rp = re(param);
    if (rf && rp) return (x) => { const [a, b] = x.includes("::") ? x.split("::", 2) : ["", x]; return rf.test(a) && rp.test(b); };
  }
  const r = re(f);
  if (r) return (x) => r.test(x);
  const low = f.toLowerCase();
  return (x) => x.toLowerCase().includes(low);
}

const fileOf = (f: string) => (f.includes("::") ? f.split("::")[0] : "");
const paramOf = (f: string) => (f.includes("::") ? f.slice(f.indexOf("::") + 2) : f);
const count = (n: number) => n.toLocaleString("en-US");

async function download(path: string, body: unknown, name: string) {
  const r = await fetch(url(path), { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
  if (!r.ok) {
    let detail = r.statusText;
    try { detail = (await r.json()).detail || detail; } catch { /* text */ }
    throw new Error(detail);
  }
  const a = document.createElement("a");
  a.href = URL.createObjectURL(await r.blob());
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

// ── the page ───────────────────────────────────────────────────────────


/** The connection light of the Live mode, and what it says: grey (paused, waiting for the first answer), red (testsuit
 * or the source not answering, why, when it is tried again), yellow (slow queries), blinking green (connected, no new
 * value), green (new values come). since: seconds since the status came. */
function lightOf(status: LiveStatus | undefined, down: string | null, paused: boolean, since: number): { state: string; text: string } {
  if (paused) return { state: "idle", text: tr("paused") };
  if (down) return { state: "error", text: down };
  if (!status) return { state: "idle", text: tr("waiting for data") };
  const retry = status.retry == null ? "" : " · " + tr("tried again in {0}", duration(Math.max(1, Math.ceil(status.retry - since))));
  switch (status.state) {
    case "error": return { state: "error", text: ({
      credentials: tr("Access refused: check the user, password or token of the connection"),
      unreachable: tr("Cannot reach the database (address, port, network, or the server is down)"),
      missing: tr("File not found"),
      query: tr("The query failed (table, measurement or field?)"),
    } as Record<string, string>)[status.kind || "query"] + retry };
    case "quiet": return { state: "quiet", text: status.empty ? tr("connected, no data in the time frame")
      : tr("connected, nothing new for {0}", ago((status.quiet ?? 0) + since)) };
    case "slow": return { state: "slow", text: tr("connected, slow: the last query took {0}", duration(status.took)) };
    default: return { state: "ok", text: tr("receiving data") };
  }
}

export function PlotPage() {
  const [state, setState] = useState<State>(load);
  const { sources, traces, options } = state;
  const [info, setInfo] = useState<Info | null>(null);
  const [found, setFound] = useState<Sources | null>(null);
  const [opening, setOpening] = useState(false);
  const [sourceError, setSourceError] = useState<string | null>(null);
  const [picker, setPicker] = useState(false);
  const [database, setDatabase] = useState(false);
  const dbSources = useDbSources();        // Database… only when a database source is declared
  const [editing, setEditing] = useState<string | null>(null);     // the database input being changed (its temporary file)
  const [filter, setFilter] = useState("");
  const [picked, setPicked] = useState<string[]>([]);          // in the order they were ticked: X, Y, Z
  const [open, setOpen] = useState<string | null>(null);       // the trace whose style is shown
  const [reports, setReports] = useState<Record<string, TraceReport>>({});
  const [drawing, setDrawing] = useState(false);
  const [figError, setFigError] = useState<string | null>(null);
  const [empty, setEmpty] = useState(true);
  const plotBox = useRef<HTMLDivElement>(null);
  const view = useRef<{ x?: number[]; y?: number[] }>({});
  const roots: Root[] = info?.roots || [];
  const fresh = useRef<Set<string>>(new Set());                // sources just added: plotted at once when small
  // the Live mode: what the server offers, whether the x axis follows the newest data, paused, the last refresh
  const [liveSettings, setLiveSettings] = useState<LiveSettings | null>(null);
  const [follow, setFollow] = useState(true);
  const [paused, setPaused] = useState(false);
  const [liveStatus, setLiveStatus] = useState<LiveAnswer | null>(null);
  const [now, setNow] = useState(Date.now());
  const [liveAt, setLiveAt] = useState(0);              // when the last answer came (Date.now())
  const [liveDown, setLiveDown] = useState<string | null>(null);   // why the last poll failed
  const followRef = useRef(true), pausedRef = useRef(false);
  useEffect(() => { followRef.current = follow; }, [follow]);
  useEffect(() => { pausedRef.current = paused; }, [paused]);
  // the figure followed: its lines as sent, the window of each line kept, the detail of a zoom
  const live = useRef<{ data: any[]; layout: any; lines: Line[]; signature: any; detail: Detail | null; unit: number;
    start: number | null; newest: number | null; window: number }>({ data: [], layout: null, lines: [], signature: null, detail: null, unit: 1, start: null, newest: null, window: 600 });

  useEffect(() => { get<Info>("exploit").then(setInfo).catch(() => setInfo(null)); }, []);
  useEffect(() => { get<LiveSettings>(`${BASE}/live`).then(setLiveSettings).catch(() => setLiveSettings(null)); }, []);
  useEffect(() => { try { localStorage.setItem(STORE, JSON.stringify(state)); } catch { /* full */ } }, [state]);

  const setOptions = (o: Partial<Options>) => setState((s) => ({ ...s, options: { ...s.options, ...o } }));
  const setTraces = (f: (t: Trace[]) => Trace[]) => setState((s) => ({ ...s, traces: f(s.traces) }));
  const editTrace = (id: string, t: Partial<Trace>) => setTraces((all) => all.map((x) => (x.id === id ? { ...x, ...t } : x)));

  // the fields of the sources
  useEffect(() => {
    setFound(null); setSourceError(null);
    if (!sources.length) return;
    setOpening(true);
    post<Sources>(`${BASE}/sources`, { paths: sources })
      .then((s) => {
        setFound(s); setPicked((p) => p.filter((f) => s.fields.includes(f)));
        // a time field kept from other inputs is not one of these: back to automatic (the list would show it so, and
        // formats that carry their own times, DXD for one, refuse any other)
        setState((st) => (st.options.index && !s.fields.includes(st.options.index) ? { ...st, options: { ...st.options, index: "" } } : st));
        // a source just added with 3 fields or fewer (its times left out): its fields plotted at once (2D)
        const auto: string[] = [];
        s.sources.forEach((src, i) => {
          if (!fresh.current.has(sources[i])) return;
          const fields = s.fields.filter((f) => fileOf(f) === src.label && f !== options.index && !TIME.test(paramOf(f)));
          if (fields.length && fields.length <= AUTO_PLOT) auto.push(...fields);
        });
        fresh.current.clear();
        if (auto.length && options.projection === "2d") setState((st) => {
          const shown = new Set(st.traces.flatMap((t) => t.fields));
          const used = st.traces.map((t) => t.color);
          return { ...st, traces: [...st.traces, ...auto.filter((f) => !shown.has(f)).map((f) => newTrace([f], used))] };
        });
      })
      .catch((e) => setSourceError(e.message))
      .finally(() => setOpening(false));
  }, [sources]);

  const match = useMemo(() => matcher(filter), [filter]);
  const matching = useMemo(() => (found?.fields || []).filter((f) => f !== options.index && match(f)), [found, match, options.index]);
  const byFile = useMemo(() => {
    const g: [string, string[]][] = [];
    for (const f of matching.slice(0, MAX_LISTED)) {
      const file = fileOf(f);
      const last = g[g.length - 1];
      if (last && last[0] === file) last[1].push(f); else g.push([file, [f]]);
    }
    return g;
  }, [matching]);
  const plotted = useMemo(() => new Set(traces.flatMap((t) => t.fields)), [traces]);

  const newTrace = (fields: string[], used: string[]): Trace => {
    const color = PALETTE.find((c) => !used.includes(c)) || PALETTE[used.length % PALETTE.length];
    used.push(color);
    return { id: Math.random().toString(36).slice(2, 10), fields, label: "", color, linestyle: "solid",
      marker: ",", drawstyle: "default", offset: "", hidden: false };
  };
  const add = (fields: string[]) => {
    if (!fields.length) return;
    const used = traces.map((t) => t.color);
    const added = options.projection === "3d" && fields.length === 3 ? [newTrace(fields, used)] : fields.map((f) => newTrace([f], used));
    setTraces((t) => [...t, ...added]);
    setPicked([]);
  };
  const toggle = (f: string) => setPicked((p) => (p.includes(f) ? p.filter((x) => x !== f) : [...p, f]));

  // the figure, made again when what it shows changes (not on a new label being typed: debounced)
  const spec = useMemo(() => ({ sources, ...options, index: options.index || null, traces }), [sources, options, traces]);
  const specText = JSON.stringify(spec);
  const uirevision = `${sources.join("|")}#${options.projection}`;
  const liveOn = !!(options.live && liveSettings?.enabled);
  const liveRate = Math.min(options.liveRate || 2, liveSettings?.max_rate || 2);
  useEffect(() => {
    if (liveOn) return;           // the Live mode draws it (below)
    const visible = traces.filter((t) => !t.hidden);
    if (!sources.length || !visible.length) {
      setEmpty(true); setFigError(null); setReports({});
      if (plotBox.current) plotly().then((P) => P.purge(plotBox.current)).catch(() => undefined);
      return;
    }
    let stale = false;
    const timer = setTimeout(async () => {
      setDrawing(true);
      try {
        const [P, answer] = await Promise.all([plotly(), post<{ figure: any; traces: TraceReport[] }>(`${BASE}/figure`, JSON.parse(specText))]);
        if (stale) return;
        setReports(Object.fromEntries(answer.traces.map((r) => [r.id, r])));
        if (!answer.figure) { setEmpty(true); setFigError(tr("No trace could be drawn: see the traces.")); P.purge(plotBox.current); return; }
        const { data, layout } = themed(answer.figure, uirevision);
        await P.react(plotBox.current, data, layout, CONFIG);
        setEmpty(false); setFigError(null);
      } catch (e: any) {
        if (!stale) setFigError(e.message || String(e));
      } finally {
        if (!stale) setDrawing(false);
      }
    }, 250);
    return () => { stale = true; clearTimeout(timer); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [specText, liveOn]);

  // ── the Live mode ─────────────────────────────────────────────────────
  // the lines followed, with the detail of a zoom, drawn; the x axis on the window while following
  // Smooth: the time shown as now, a refresh behind the newest data, moving on with the clock (live.ts)
  const playhead = useRef(new Playhead(0.75));
  const smoothRef = useRef(true);
  const drawLive = async (at?: number) => {
    const L = live.current, gd = plotBox.current as any;
    if (!gd || !L.layout) return;
    const P = await plotly();
    const d = L.detail;
    const cut = at !== undefined && followRef.current ? at * L.unit : undefined;
    const data = L.data.map((t, i) => {
      const line = L.lines[i] || { x: [], y: [] };
      let shown = d && !line.t ? withDetail(line, d.lines[i], d.x0 * L.unit, d.x1 * L.unit) : line;
      if (cut !== undefined) shown = sliceLine(shown, 0, countUpTo(shown, cut));
      // 3D: the points up to the playhead (their times as customdata), the camera left as the user put it
      return line.t ? { ...t, x: shown.x, y: shown.y, z: shown.z, customdata: shown.t } : { ...t, x: shown.x, y: shown.y };
    });
    const end = cut ?? (L.newest != null ? L.newest * L.unit : null);
    const layout = followRef.current && end != null && !L.lines.some((l) => l.t)
      ? { ...L.layout, xaxis: { ...L.layout.xaxis, range: [end - L.window * L.unit, end], autorange: false } } : L.layout;
    await P.react(gd, data, layout, CONFIG);
  };
  // the refreshes: at the rate picked, none while paused or while the tab is hidden; what the page holds is sent, so
  // that only the points added come back
  useEffect(() => {
    if (!liveOn) { setLiveStatus(null); return; }
    const visible = traces.filter((t) => !t.hidden);
    if (!sources.length || !visible.length) {
      setEmpty(true); setFigError(null); setReports({}); setLiveStatus(null);
      if (plotBox.current) plotly().then((P) => P.purge(plotBox.current)).catch(() => undefined);
      return;
    }
    const L = live.current;
    L.signature = null; L.detail = null; L.unit = options.xTimestamp ? 1e3 : 1;
    const body = JSON.parse(specText);
    let stopped = false, timer = 0;
    const tick = async () => {
      if (stopped) return;
      const t0 = performance.now();
      if (!pausedRef.current && !document.hidden) {
        try {
          const have = L.signature ? L.lines.map((l) => (l.x.length ? l.x[l.x.length - 1] : null)) : null;
          // Smooth flow shows a refresh behind the newest data: the window asked is longer by that much, so that its
          // left edge is not empty
          playhead.current.delay = 1 / liveRate + 0.25;
          const typed = options.liveWindow.trim(), base = (typed ? windowSeconds(typed) : null) ?? liveSettings!.window;
          const margin = smoothRef.current && base <= liveSettings!.max_window ? Math.ceil(playhead.current.delay) : 0;
          const asked = margin ? Math.min(base + margin, liveSettings!.max_window) : typed;
          const answer = await post<LiveAnswer>(`${BASE}/live`, { ...body, live: { window: asked, shown: margin ? base : undefined,
            width: plotBox.current?.clientWidth || 1200, signature: L.signature, have } });
          if (stopped) return;
          setReports(Object.fromEntries(answer.traces.map((r) => [r.id, r])));
          setLiveStatus(answer); setNow(Date.now()); setLiveAt(Date.now()); setLiveDown(null);
          L.start = answer.start; L.newest = answer.newest; L.window = margin ? base : answer.window;
          if (answer.figure) {
            const { data, layout } = themed(answer.figure, uirevision);
            L.data = data; L.layout = layout; L.lines = linesOf(answer.figure); L.signature = answer.signature;
          } else if (answer.series) applySeries(L.lines, answer.series, answer.start);
          else { L.layout = null; L.signature = null; }
          if (answer.figure) playhead.current.reset();
          playhead.current.update(answer.newest, performance.now() / 1000);
          if (!L.layout) { setEmpty(true); setFigError(tr("No trace could be drawn: see the traces.")); if (plotBox.current) (await plotly()).purge(plotBox.current); }
          else {
            // Smooth: the animation below draws (the first figure at once)
            if (!smoothRef.current || !followRef.current || answer.figure) await drawLive(smoothRef.current ? playhead.current.at(performance.now() / 1000) : undefined);
            setEmpty(false); setFigError(null);
          }
        } catch (e: any) {
          // refused by testsuit (a file gone, a field no longer there): its reason; else testsuit itself does not answer
          if (!stopped) setLiveDown(e instanceof ApiError ? e.message : tr("testsuit does not answer: {0}", e.message || String(e)));
        }
      }
      if (!stopped) timer = window.setTimeout(tick, Math.max(50, 1000 / liveRate - (performance.now() - t0)));
    };
    tick();
    return () => { stopped = true; clearTimeout(timer); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [liveOn, specText, liveRate]);
  // Smooth: about 30 frames a second, each showing the points up to the playhead, the x axis sliding with it
  useEffect(() => { smoothRef.current = options.liveSmooth; }, [options.liveSmooth]);
  useEffect(() => {
    if (!liveOn || !options.liveSmooth || !follow || paused || empty) return;
    let frame = 0, last = 0, busy = false, stopped = false;
    const step = (t: number) => {
      if (stopped) return;
      frame = requestAnimationFrame(step);
      if (busy || t - last < 33 || document.hidden) return;
      last = t; busy = true;
      drawLive(playhead.current.at(t / 1000)).catch(() => undefined).finally(() => { busy = false; });
    };
    frame = requestAnimationFrame(step);
    return () => { stopped = true; cancelAnimationFrame(frame); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [liveOn, options.liveSmooth, follow, paused, empty]);
  // "updated 0.4 s ago" moves on between refreshes
  useEffect(() => {
    if (!liveOn) return;
    const t = window.setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [liveOn]);
  // a zoom: the x axis stops following, and the range shown is asked at its own resolution (the window goes on)
  const detailTimer = useRef(0);
  const askDetail = (x0: number, x1: number) => {
    clearTimeout(detailTimer.current);
    detailTimer.current = window.setTimeout(async () => {
      const L = live.current;
      if (!(x1 > x0) || x1 - x0 >= 0.9 * L.window) { L.detail = null; drawLive().catch(() => undefined); return; }
      try {
        const answer = await post<{ signature: any; x0: number; x1: number; series: { index: number; x: number[]; y: (number | null)[] }[] }>(
          `${BASE}/live/detail`, { ...JSON.parse(specText), live: { window: options.liveWindow.trim(), width: plotBox.current?.clientWidth || 1200, detail: { x0, x1 } } });
        if (JSON.stringify(answer.signature) !== JSON.stringify(L.signature)) return;     // another figure since
        L.detail = { x0: answer.x0, x1: answer.x1, lines: Object.fromEntries(answer.series.map((s) => [s.index, { x: s.x, y: s.y }])) };
        await drawLive();
      } catch (e: any) { notify(e.message || String(e), "error"); }
    }, 300);
  };
  useEffect(() => {
    const el = plotBox.current as any;
    if (!el || empty || !liveOn) return;
    const on = (e: any) => {
      const L = live.current;
      if (e["xaxis.autorange"]) { followNow(); return; }      // a double-click: the whole time frame again, followed
      const r = e["xaxis.range[0]"] !== undefined ? [e["xaxis.range[0]"], e["xaxis.range[1]"]] : e["xaxis.range"];
      if (!r) return;
      setFollow(false); followRef.current = false;
      askDetail(seconds(r[0]) / (typeof r[0] === "number" ? L.unit : 1), seconds(r[1]) / (typeof r[1] === "number" ? L.unit : 1));
    };
    el.on?.("plotly_relayout", on);
    return () => el.removeListener?.("plotly_relayout", on);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [empty, liveOn, specText]);
  const followNow = () => { setFollow(true); followRef.current = true; live.current.detail = null; drawLive().catch(() => undefined); };

  // the view (zoom) of a 2D figure: the CSV export keeps to it
  useEffect(() => {
    const el = plotBox.current as any;
    if (!el || empty) return;
    const on = (e: any) => {
      if (e["xaxis.autorange"]) view.current.x = undefined;
      if (e["yaxis.autorange"]) view.current.y = undefined;
      if (e["xaxis.range[0]"] !== undefined) view.current.x = [seconds(e["xaxis.range[0]"]), seconds(e["xaxis.range[1]"])];
      if (e["yaxis.range[0]"] !== undefined) view.current.y = [e["yaxis.range[0]"], e["yaxis.range[1]"]];
    };
    el.on?.("plotly_relayout", on);
    return () => el.removeListener?.("plotly_relayout", on);
  }, [empty]);
  useEffect(() => { view.current = {}; }, [uirevision]);


  const fileName = (options.title || traces.find((t) => !t.hidden)?.fields.map(paramOf).join("_") || "plot").replace(/[^\w.-]+/g, "_").slice(0, 80);
  const exportPng = async () => {
    const P = await plotly();
    await P.downloadImage(plotBox.current, { format: "png", filename: fileName, width: 1600, height: 900, scale: 1 });
  };
  const exportFile = async (kind: "html" | "csv") => {
    try {
      await download(`${BASE}/export/${kind}`, { ...spec, view: kind === "csv" ? view.current : undefined }, `${fileName}.${kind}`);
    } catch (e: any) { notify(e.message, "error"); }
  };

  const addSources = (p: string[]) => {
    for (const x of p) if (!sources.includes(x)) fresh.current.add(x);
    setState((s) => ({ ...s, sources: [...s.sources, ...p.filter((x) => !s.sources.includes(x))] }));
  };
  const removeSource = (p: string) => setState((s) => ({ ...s, sources: s.sources.filter((x) => x !== p) }));
  // ?source=<path>: a data file opened from elsewhere (the Plot… button of a file of a run in tsqd), added to the
  // sources and its fields shown; taken out of the address then, so that reloading the page does not add it again
  const linked = useRoute().query.get("source");
  useEffect(() => {
    if (!linked) return;
    addSources([linked]);
    const name = linked.split(/[\\/]/).filter(Boolean).pop() || "";
    setFilter(name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));      // its fields: the filter is a regex
    setQuery("source", null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [linked]);
  const clear = () => { setTraces(() => []); setOpen(null); };
  const visibleCount = traces.filter((t) => !t.hidden).length;
  const is3d = options.projection === "3d";

  // the delta between two traces (2D): a vertical segment between them at the mouse, with their difference
  const [delta, setDelta] = useState<string[]>([]);
  const toggleDelta = (id: string) => setDelta((d) => (d.includes(id) ? d.filter((x) => x !== id) : [...d, id].slice(-2)));
  useEffect(() => {
    const gd = plotBox.current as any;
    const pair = delta.filter((id) => traces.some((t) => t.id === id && !t.hidden) && reports[id]?.series?.length);
    if (!gd || empty || is3d || pair.length !== 2) return;
    const [a, b] = pair.map((id) => ({ trace: traces.find((t) => t.id === id)!, index: reports[id].series[0] }));
    let frame = 0;
    const css = getComputedStyle(document.documentElement);
    const text = css.getPropertyValue("--text").trim(), panel = css.getPropertyValue("--panel").trim();
    const clear = () => {
      cancelAnimationFrame(frame);
      if (gd._fullLayout?.shapes?.length || gd._fullLayout?.annotations?.some((n: any) => n.name === "delta"))
        plotly().then((P) => P.relayout(gd, { shapes: [], annotations: [] })).catch(() => undefined);
    };
    const move = (e: MouseEvent) => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        const xa = gd._fullLayout?.xaxis, area = gd.querySelector(".nsewdrag")?.getBoundingClientRect();
        if (!xa || !area || e.clientX < area.left || e.clientX > area.right || e.clientY < area.top || e.clientY > area.bottom) return clear();
        const x = xa.p2c(e.clientX - area.left);
        const ya = valueAt(gd.calcdata?.[a.index], x, a.trace.drawstyle), yb = valueAt(gd.calcdata?.[b.index], x, b.trace.drawstyle);
        if (ya === null || yb === null) return clear();
        const name = (t: Trace) => t.label || t.fields.map(paramOf).join(" / ");
        plotly().then((P) => P.relayout(gd, {
          shapes: [{ type: "line", xref: "x", yref: "y", x0: x, x1: x, y0: ya, y1: yb, line: { color: text, width: 2, dash: "dot" } }],
          annotations: [{ name: "delta", xref: "x", yref: "y", x, y: (ya + yb) / 2, xanchor: "left", xshift: 8, showarrow: false,
            align: "left", bgcolor: panel, bordercolor: text, borderwidth: 1, borderpad: 4, font: { color: text, size: 12 },
            text: tr("{0} − {1}<br><b>Δ = {2}</b>", name(b.trace), name(a.trace), fmt(yb - ya)) }],
        })).catch(() => undefined);
      });
    };
    gd.addEventListener("mousemove", move);
    gd.addEventListener("mouseleave", clear);
    return () => { gd.removeEventListener("mousemove", move); gd.removeEventListener("mouseleave", clear); clear(); };
  }, [delta, reports, empty, is3d, traces]);
  const addLabel = is3d && picked.length === 3 ? tr("Plot X, Y, Z") : tr("Plot {0}", picked.length || "");

  return (
    <div className="plot-page">
      <aside className="plot-side">
        <section className="card plot-section">
          <div className="card-head"><span className="input-title"><strong>{tr("1. Input")}</strong><span className="muted small">{tr("files or folders, any format")}</span></span>
            <span className="input-buttons"><button className="small" onClick={() => setPicker(true)}>{tr("File…")}</button>
            {dbSources && <button className="small" onClick={() => setDatabase(true)} title={tr("Read a database: its connection is written to a temporary file the data loaders read")} {...needs("editor")}>{tr("Database…")}</button>}</span></div>
          <PathList paths={sources} roots={roots} labels={dbLabels} onEdit={(p) => setEditing(p)} onRemove={removeSource} empty={tr("Pick recordings: TDMS, MDF, CSV, HDF5, DXD… or a folder of them, read as one source (a recording split in several files is merged in time).")} />
          {opening && <p className="muted small">{tr("Opening…")}</p>}
          {sourceError && <div className="banner error">{sourceError}</div>}
          {found?.warnings?.map((w) => <div key={w} className="banner warn small">{w}</div>)}
          {found?.sources.map((src) => (
            // a folder is one data source: a parameter of several of its files is one field, merged in time
            <details key={src.path} className="small plot-files" title={src.path}>
              <summary><span className="mono">{src.label}</span>{" "}
                <span className="muted">{src.folder ? tr("folder of {0} file{1}", src.files.length, src.files.length > 1 ? "s" : "") : src.files[0]?.type}, {count(src.fields)}{" "}{tr("fields")}</span>
                {src.files.some((f) => f.error) && <span className="badge bad">{trx("{0} unreadable", src.files.filter((f) => f.error).length)}</span>}</summary>
              <table className="plot-files-table"><tbody>
                {src.files.map((f) => (
                  <tr key={f.path} title={f.path}><td className="mono">{f.name}</td><td><span className="badge">{f.type}</span>{f.copy && <span className="badge warn" title={tr("Not readable where it is (a cloud client's mounted folder?): read from a copy in the cache folder, {0}", f.copy)}>{tr("local copy")}</span>}</td>
                    <td className={f.error ? "plot-file-error" : "muted"}>{f.error || [...(f.entries != null && f.entries > 1 ? [tr("{0} rows", count(f.entries))] : []), ...f.info].join(", ")}</td></tr>
                ))}
              </tbody></table>
            </details>
          ))}
        </section>

        <section className="card plot-section plot-fields">
          <div className="card-head"><strong>{tr("2. Parameters")}</strong>
            <span className="muted small">{found ? tr("{0} of {1}", count(matching.length), count(found.total)) : tr("of the input")}</span></div>
          <input className="mono" value={filter} onChange={(e) => setFilter(e.target.value)} disabled={!found}
            placeholder={tr("filter: words or regex, source::param")} title={tr("Words found anywhere in the name (case ignored), or a regex. 'source::param' matches the source (file or folder) and the parameter apart. Double-click a field to plot it.")} />
          <div className="plot-field-list">
            {!found && <p className="muted small">{tr("Pick an input first.")}</p>}
            {found && !matching.length && <p className="muted small">{tr("No field matches.")}</p>}
            {byFile.map(([file, fields]) => (
              <div key={file}>
                {(found?.sources.length || 0) > 1 && <div className="plot-file-head muted small">{file}</div>}
                {fields.map((f) => (
                  <label key={f} className={classes("plot-field", picked.includes(f) && "selected")} title={f} onDoubleClick={(e) => { e.preventDefault(); add([f]); }}>
                    <input type="checkbox" checked={picked.includes(f)} onChange={() => toggle(f)} />
                    <span className="mono cut-start"><bdi>{paramOf(f)}</bdi></span>
                    {is3d && picked.includes(f) && picked.length <= 3 && <span className="badge info">{"XYZ"[picked.indexOf(f)]}</span>}
                    {plotted.has(f) && <span className="plot-dot" title="plotted" style={{ background: traces.find((t) => t.fields.includes(f))?.color }} />}
                  </label>
                ))}
              </div>
            ))}
            {matching.length > MAX_LISTED && <p className="muted small">{trx("{0} more: refine the filter.", count(matching.length - MAX_LISTED))}</p>}
          </div>
          <div className="plot-field-actions">
            <button className="primary" disabled={!picked.length} onClick={() => add(picked)}
              title={is3d ? tr("3 fields ticked: one 3D trace, X, Y and Z in the order ticked. Otherwise each field must have 3 columns.") : tr("One trace per field")}>{addLabel}</button>
            <button className="small" disabled={!matching.length || matching.length > 50} onClick={() => setPicked(matching.slice(0, 50))} title={tr("Tick every field listed (50 at most)")}>{tr("Tick all")}</button>
            {picked.length > 0 && <button className="small" onClick={() => setPicked([])}>{tr("Untick")}</button>}
            <span style={{ flex: 1 }} />
            {found && !is3d && (
              <select className="small" value={options.index} onChange={(e) => setOptions({ index: e.target.value })}
                title={tr("The time of the values: as the format gives it (automatic), or another field")}>
                <option value="">{tr("time: automatic")}</option>
                {found.fields.map((f) => <option key={f} value={f}>{tr("time:")}{" "}{paramOf(f)}</option>)}
              </select>
            )}
          </div>
        </section>

        <section className="card plot-section">
          <div className="card-head"><strong>{tr("3. Traces")}</strong><span className="muted small">{traces.length ? tr("{0} shown", visibleCount) : ""}</span>
            <span style={{ flex: 1 }} />{traces.length > 0 && <button className="small" onClick={clear}>{tr("Clear")}</button>}</div>
          {!traces.length && <p className="muted small">{tr("Tick fields and plot them, or double-click one.")}</p>}
          {traces.map((t) => {
            const r = reports[t.id];
            return (
              <div key={t.id} className={classes("plot-trace", t.hidden && "hidden", open === t.id && "open")}>
                <div className="plot-trace-row">
                  <input type="color" value={t.color} onChange={(e) => editTrace(t.id, { color: e.target.value })} title={tr("Color")} />
                  <button className="link plot-trace-name" onClick={() => setOpen(open === t.id ? null : t.id)} title={tr("{0}\nClick for its style", t.fields.join("\n"))}>
                    {t.label || t.fields.map(paramOf).join(" / ")}
                  </button>
                  {r?.error ? <span className="badge bad" title={r.error}>{tr("error")}</span>
                    : r && r.shown < r.points ? <span className="muted small" title={tr("{0} points, {1} drawn (min and max kept)", count(r.points), count(r.shown))}>{count(r.shown)}/{count(r.points)}</span>
                    : r ? <span className="muted small">{trx("{0} pts", count(r.points))}</span> : null}
                  {!is3d && <button className={classes("icon", "plot-delta", delta.includes(t.id) && "on")} onClick={() => toggleDelta(t.id)}
                    title={tr("Delta: pick two traces, then move the mouse over the figure to see the difference between them")}>Δ</button>}
                  <button className="icon" title={t.hidden ? tr("Show") : tr("Hide")} onClick={() => editTrace(t.id, { hidden: !t.hidden })}>{t.hidden ? "◌" : "●"}</button>
                  <button className="icon" title={tr("Remove")} onClick={() => setTraces((all) => all.filter((x) => x.id !== t.id))}>×</button>
                </div>
                {r?.error && <div className="small plot-trace-error">{r.error}</div>}
                {open === t.id && (
                  <div className="plot-trace-style">
                    <label>{tr("Label")}<input value={t.label} placeholder={t.fields.map(paramOf).join(" / ")} onChange={(e) => editTrace(t.id, { label: e.target.value })} /></label>
                    <label>{tr("Line")}<select value={t.linestyle} onChange={(e) => editTrace(t.id, { linestyle: e.target.value })}>{LINES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
                    <label>{tr("Markers")}<select value={t.marker} onChange={(e) => editTrace(t.id, { marker: e.target.value })}>{MARKERS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
                    {!is3d && <label>{tr("Drawn")}<select value={t.drawstyle} onChange={(e) => editTrace(t.id, { drawstyle: e.target.value })}>{DRAWS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>}
                    <label>{tr("Line width")}<input type="number" min={0} max={20} step={0.5} value={t.width ?? ""} placeholder="2" onChange={(e) => editTrace(t.id, { width: e.target.value })} /></label>
                    <label>{tr("Dot size")}<input type="number" min={1} max={40} step={1} value={t.size ?? ""} placeholder={is3d ? "3" : "6"} onChange={(e) => editTrace(t.id, { size: e.target.value })} /></label>
                    {!is3d && <label title={tr("Fill between the line and zero: plain, or fading from the line down")}>{tr("Fill")}<select value={t.fill || "none"} onChange={(e) => editTrace(t.id, { fill: e.target.value })}>{FILLS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>}
                    <label title={tr("Added to the values: a number or expression ('-12', '1e3/2'), or 'autoz:XXs' to start from zero (minus the mean of the first XX seconds)")}>{tr("Offset")}
                      <input className="mono" value={t.offset} placeholder={tr("0, -12, autoz:2s")} onChange={(e) => editTrace(t.id, { offset: e.target.value })} /></label>
                    <div className="muted small mono plot-trace-fields">{t.fields.join("\n")}</div>
                  </div>
                )}
              </div>
            );
          })}
        </section>
      </aside>

      <section className="plot-main">
        <div className="plot-toolbar">
          <div className="segmented">
            <button className={classes(!is3d && "selected")} onClick={() => setOptions({ projection: "2d" })} title={tr("Values against time")}>2D</button>
            <button className={classes(is3d && "selected")} onClick={() => setOptions({ projection: "3d" })} title={tr("Trajectories: X, Y, Z")}>3D</button>
          </div>
          <input className="plot-title" value={options.title} onChange={(e) => setOptions({ title: e.target.value })} placeholder={tr("Figure title")} />
          <input className="plot-subtitle" value={options.subtitle} onChange={(e) => setOptions({ subtitle: e.target.value })} placeholder="subtitle" />
          <span style={{ flex: 1 }} />
          {drawing && <span className="muted small">{tr("drawing…")}</span>}
          <MenuButton label={tr("Export")} disabled={empty} items={[
            { label: tr("PNG image"), title: tr("The figure as it is shown, 1600×900"), onClick: exportPng },
            // the data itself (HTML holds the points, CSV is them): editors only, with login on
            ...(can("editor") && !liveOn ? [{ label: tr("Interactive HTML"), title: tr("A page of its own (works offline): zoom, hover, rotate"), onClick: () => exportFile("html") }] : []),
            ...(!is3d && can("editor") && !liveOn ? [{ label: tr("CSV of the view"), title: tr("Every point inside the current zoom, all traces on one time column"), onClick: () => exportFile("csv") }] : []),
          ]} />
        </div>
        <div className="plot-toolbar plot-axes">
          <label>X<input value={options.xLabel} onChange={(e) => setOptions({ xLabel: e.target.value })} placeholder={is3d ? "X" : tr("time range (automatic)")} /></label>
          <label>Y<input value={options.yLabel} onChange={(e) => setOptions({ yLabel: e.target.value })} placeholder={is3d ? "Y" : tr("Values")} /></label>
          {is3d && <label>Z<input value={options.zLabel} onChange={(e) => setOptions({ zLabel: e.target.value })} placeholder="Z" /></label>}
          <label className="check"><input type="checkbox" checked={options.legend} onChange={(e) => setOptions({ legend: e.target.checked })} />{tr("Legend")}</label>
          {!is3d && <label className="check" title={tr("The x values are dates (seconds since 1970): shown as times of day")}><input type="checkbox" checked={options.xTimestamp} onChange={(e) => setOptions({ xTimestamp: e.target.checked })} />{tr("Time axis")}</label>}
          <label title={tr("Points drawn per trace at most: beyond, the min and max of each slice are kept, so peaks stay. Exports to CSV take every point.")}>{tr("Points")}
            <select value={options.maxPoints} onChange={(e) => setOptions({ maxPoints: Number(e.target.value) })}>
              {POINTS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select></label>
          {liveSettings?.enabled && (
            <label className="check" title={is3d
              ? tr("Follow the newest data of a database, or of a CSV file being written: refreshed a few times a second, by time buckets sized to the Points budget (the min and max of X, Y and Z in each, the other two coordinates interpolated)")
              : tr("Follow the newest data of a database, or of a CSV file being written: refreshed a few times a second, each line aggregated to the plot's width (the min and max of each pixel)")}>
              <input type="checkbox" checked={options.live} onChange={(e) => { setOptions({ live: e.target.checked }); setFollow(true); setPaused(false); }} />{tr("Live")}</label>
          )}
        </div>
        {liveOn && (
          <div className="plot-toolbar plot-live">
            <label title={tr("The time frame followed, back from the newest value: 30s, 10m, 2h, 1d (at most {0})", windowText(liveSettings!.max_window))}>{tr("Last")}
              <input className="mono plot-live-window" value={options.liveWindow} placeholder={windowText(liveSettings!.window)}
                onChange={(e) => setOptions({ liveWindow: e.target.value })}
                style={options.liveWindow.trim() && windowSeconds(options.liveWindow) === null ? { borderColor: "var(--bad)" } : undefined} /></label>
            <label title={tr("Refreshes per second (at most {0}, set in testsuit.toml)", liveSettings!.max_rate)}>{tr("Rate")}
              <select value={liveRate} onChange={(e) => setOptions({ liveRate: Number(e.target.value) })}>
                {[...new Set([...RATES.filter((r) => r <= liveSettings!.max_rate), liveRate])].sort((a, b) => a - b).map((r) => <option key={r} value={r}>{tr("{0}/s", r)}</option>)}
              </select></label>
            <label className="check" title={tr("The points of each refresh appear as their time comes, the time axis sliding smoothly, a refresh behind the newest data; off: each refresh is drawn at once")}>
              <input type="checkbox" checked={options.liveSmooth} onChange={(e) => setOptions({ liveSmooth: e.target.checked })} />{tr("Smooth flow")}</label>
            <button className="small" onClick={() => setPaused(!paused)} title={paused ? tr("Refresh again") : tr("Stop refreshing (the figure stays as it is)")}>{paused ? tr("Resume") : tr("Pause")}</button>
            {!follow && <button className="small primary" onClick={followNow} title={tr("Back to the whole time frame, the x axis following the newest data")}>{tr("Follow")}</button>}
            {(() => { const l = lightOf(liveStatus?.status, liveDown, paused, Math.max(0, (now - liveAt) / 1000));
              return <span className={classes("live-light", l.state)} role="img" aria-label={l.text}
                title={`${l.text}\n\n${tr("Steady green: new values come in. Blinking green: connected, but no new value (or none in the time frame). Yellow: connected, the queries are slow. Red: no connection (the reason is shown), tried again shortly. Grey: paused or waiting.")}`} />; })()}
            <span className={classes("small", liveDown || liveStatus?.status?.state === "error" ? "live-bad" : liveStatus?.status?.state === "slow" ? "live-slow" : "muted")}>
              {lightOf(liveStatus?.status, liveDown, paused, Math.max(0, (now - liveAt) / 1000)).text}
              {!paused && liveStatus?.newest != null
                ? <> · {tr("newest value {0} ago", ago(Math.max(0, now / 1000 - liveStatus.newest)))}</> : null}
              {liveStatus?.bucket ? <> · {is3d
                ? <span title={tr("Each time bucket gives the min and the max of X, Y and Z where they happened, the other two coordinates interpolated; more Points: shorter buckets")}>{tr("{0} per bucket", duration(liveStatus.bucket))}</span>
                : <span title={tr("Each pixel of the plot shows the min and the max of this much time; zoom in for more")}>{tr("{0} per pixel", duration(liveStatus.bucket))}</span>}</> : null}
              {!follow && live.current.detail ? <> · {tr("zoom detail")}</> : null}
              {liveStatus?.dropped ? <> · <span title={tr("Rows older than the newest one read: left out (rows are expected in time order)")}>{trx("{0} rows out of order", liveStatus.dropped)}</span></> : null}
            </span>
          </div>
        )}
        {liveOn && liveStatus && Object.entries(liveStatus.errors).map(([f, e]) => <div key={f} className="banner warn small">{tr("{0}: {1} (tried again shortly; the data shown stays)", paramOf(f), e)}</div>)}
        {figError && <div className="banner error">{figError}</div>}
        <div className={classes("plot-figure", liveOn && !paused && (liveDown || liveStatus?.status?.state === "error") && "plot-stale")}>
          <div ref={plotBox} className="plot-canvas" />
          {empty && !figError && (
            <div className="plot-empty muted">
              {!sources.length ? tr("1. Pick data files or folders.") : !traces.length ? tr("2. Tick fields, then Plot (or double-click a field).") : tr("Every trace is hidden.")}
              <div className="small">{is3d ? tr("Drag to rotate, scroll to zoom") : tr("Drag to pan, scroll to zoom on a point, double-click to reset; Δ on two traces measures them")}.</div>
            </div>
          )}
        </div>
      </section>

      {(database || editing) && <DatabaseDialog edit={editing} onClose={() => { setDatabase(false); setEditing(null); }}
        onAdd={(p, label, was) => {
          dbLabels.set(p, label);
          // a changed connection takes the place of the one it replaces
          if (was && was !== p) { dbLabels.delete(was); dbEntries.delete(was); setState((s) => ({ ...s, sources: s.sources.map((x) => (x === was ? p : x)) })); fresh.current.add(p); }
          else addSources([p]);
        }} />}
      {picker && <PathPicker remote="plot" memory="plot" title={tr("Add data (files or folders)")} pick="any" roots={roots}
        start={sources[0] ? sources[0].replace(/\/[^/]*$/, "") : roots.find((r) => r.kind === "data")?.path || null}
        onPick={addSources} onClose={() => setPicker(false)} />}
    </div>
  );
}
