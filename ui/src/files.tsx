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

// File tree with viewers for text, YAML, CSV, logs and images, plus downloads (sequencer README, section 13.1).
import { useEffect, useMemo, useRef, useState } from "react";
import { parse } from "yaml";
import { get, post, url } from "./api";
import { CodeEditor, DiffView, languageOf, type ValueHover } from "./monaco";
import { classes, openInNewTab, size } from "./util";
import { CONFIG, PALETTE, plotly, themed, TIME } from "./plot/PlotPage";
import { tr, trx } from "./i18n";
import { forgetJq, jqHistory, rememberJq, runJq, type JqResult } from "./jq";
import { JqHelp } from "./jqhelp";

export interface Entry {
  name: string;
  path: string;
  dir: boolean;
  size: number | null;
  /** a file its results zip leaves out (large_files.mode: external): next to the zip, in <name>_results.data/ */
  external?: boolean;
}

const TEXT = /\.(ya?ml|json|txt|log|csv|tsv|md|ini|cfg|conf|sh|py|xml|html?|j2|toml|propj)$/i;
const IMAGE = /\.(png|jpe?g|gif|svg|webp)$/i;

/** An input file of a run found changed on its target when collected (the run's inputs.modified, SPEC section 9.3):
 *  the original deployed (data/<slot>/input/<path>) and what the collect found there (collected_path, in
 *  data/<slot>/input_modified/), each with its size and SHA-256 (null for the side it is missing from). */
export interface InputChange {
  slot: string;
  path: string;
  state: "modified" | "added" | "removed";
  size: number | null;
  sha256: string | null;
  collected_size: number | null;
  collected_sha256: string | null;
  collected_path: string | null;
}

/** The run folder's paths of an input change: its original, and its collected version. */
const originalPath = (c: InputChange) => `data/${c.slot}/input/${c.path}`;

/** The changed inputs by path in the run folder: under their original path and under their collected one. */
function changesByPath(changes: InputChange[] | undefined): Record<string, { change: InputChange; collected: boolean }> {
  const found: Record<string, { change: InputChange; collected: boolean }> = {};
  for (const c of changes || []) {
    if (c.state !== "added") found[originalPath(c)] = { change: c, collected: false };
    if (c.collected_path) found[c.collected_path] = { change: c, collected: true };
  }
  return found;
}

const CHANGE_TEXT: Record<InputChange["state"], () => string> = {
  modified: () => tr("modified on the target"),
  added: () => tr("added on the target"),
  removed: () => tr("removed on the target"),
};

/** What a file of a datapack was rendered from: the keys it used (key -> dictionary), and where each value is. */
export interface RenderedFile {
  keys: Record<string, string>;
  values?: ValueHover[];
}

async function fetchText(href: string): Promise<string | null> {
  try {
    const r = await fetch(href);
    return r.ok ? await r.text() : null;
  } catch {
    return null;
  }
}

/**
 * The rendered files of the datapack at the root of a folder API, by path: keys from datapack.yml (every
 * datapack), values from values.json (datapacks generated since it exists).
 */
async function renderedFiles(base: string, q: string): Promise<Record<string, RenderedFile>> {
  const [pack, values] = await Promise.all([fetchText(url(`${base}/datapack.yml${q}`)), fetchText(url(`${base}/values.json${q}`))]);
  const files: Record<string, RenderedFile> = {};
  try {
    const slots = (pack && parse(pack)?.slots) || {};
    for (const [slot, def] of Object.entries<any>(slots)) {
      for (const input of def?.inputs || []) {
        for (const [name, keys] of Object.entries<any>(input?.keys || {})) files[`data/${slot}/input/${name}`] = { keys: keys || {} };
      }
    }
  } catch {
    // not a datapack, or a datapack.yml this viewer does not read: no keys
  }
  try {
    const found = values ? JSON.parse(values)?.files || {} : {};
    for (const [path, v] of Object.entries<any>(found)) {
      const file = (files[path] ||= { keys: {} });
      const expressions: string[] = v.expressions || [];
      file.values = (v.values || []).map(([start, end, expression, keys]: [number, number, number, string[]]) => ({
        start, end,
        hover: [
          "```jinja\n{{ " + (expressions[expression] ?? "?") + " }}\n```",
          ...(keys.length ? keys.map((k) => `- \`${k}\`` + (file.keys[k] ? tr(" from {0}", file.keys[k]) : "")) : [tr("no key read here (a loop or set variable)")]),
        ].join("\n"),
      }));
    }
  } catch {
    // an unreadable values.json: keys only
  }
  return files;
}

/** Browses a folder API: base + "/" + path lists a folder (JSON array) or downloads a file. With plot, plot +
 * "/" + path says whether the Plot page can open the file (a data loader reads it): it then gets a link there.
 * With inputs (a run's inputs.modified), the inputs found changed on their target are marked in the tree, listed
 * above it, and shown against their other version (a diff of their whole contents, or their sizes and checksums). */
export function FileBrowser({ base, query, initial, line, plot, inputs }: { base: string; query?: string; initial?: string; line?: number | null; plot?: string;
  inputs?: InputChange[] }) {
  const [open, setOpen] = useState<Record<string, Entry[]>>({});
  const [expanded, setExpanded] = useState<Set<string>>(new Set([""]));
  const [selected, setSelected] = useState<Entry | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [rendered, setRendered] = useState<Record<string, RenderedFile>>({});
  const q = query ? `?${query}` : "";
  const changes = useMemo(() => changesByPath(inputs), [inputs]);
  const load = async (path: string) => {
    try {
      const list = await get<Entry[]>(`${base}/${path}${q}`);
      setOpen((o) => ({ ...o, [path]: Array.isArray(list) ? list : [] }));
    } catch (e: any) {
      setError(e.message);
    }
  };
  useEffect(() => {
    setOpen({});
    setExpanded(new Set([""]));
    setSelected(null);
    setError(null);
    setRendered({});
    load("");
    let current = true;
    renderedFiles(base, q).then((r) => current && setRendered(r));
    return () => {
      current = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [base, query]);
  useEffect(() => {
    if (!initial) return;
    setSelected({ name: initial.split("/").pop()!, path: initial, dir: false, size: null });
    // its folders opened in the tree
    const parts = initial.split("/").slice(0, -1);
    const folders = parts.map((_, i) => parts.slice(0, i + 1).join("/"));
    if (folders.length) {
      setExpanded((e) => new Set([...e, ...folders]));
      folders.forEach((f) => load(f));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initial, base]);
  /** Opens a file, its folders opened in the tree. */
  const reveal = (path: string) => {
    setSelected({ name: path.split("/").pop()!, path, dir: false, size: null });
    const parts = path.split("/").slice(0, -1);
    const folders = parts.map((_, i) => parts.slice(0, i + 1).join("/"));
    setExpanded((e) => new Set([...e, ...folders]));
    folders.forEach((f) => !open[f] && load(f));
  };
  const toggle = (e: Entry) => {
    if (!e.dir) return setSelected(e);
    const next = new Set(expanded);
    if (next.has(e.path)) next.delete(e.path);
    else {
      next.add(e.path);
      if (!open[e.path]) load(e.path);
    }
    setExpanded(next);
  };
  const changedUnder = (folder: string) => Object.keys(changes).filter((p) => p.startsWith(folder + "/")).length;
  const render = (path: string, depth: number): any =>
    (open[path] || []).map((e) => {
      const marked = !e.dir && changes[e.path];
      const inside = e.dir ? changedUnder(e.path) : 0;
      return (
      <div key={e.path}>
        <div className={classes("tree-row", selected?.path === e.path && "selected", marked && "input-changed")} style={{ paddingLeft: 8 + depth * 14 }}
          onClick={() => toggle(e)}>
          <span className="tree-icon">{e.dir ? (expanded.has(e.path) ? "▾" : "▸") : "·"}</span>
          {e.name}
          {!e.dir && <span className="muted small"> {size(e.size)}</span>}
          {marked && <> <span className={classes("chip small", marked.collected ? "warn" : "bad")}
            title={marked.collected ? tr("The version of this input found on the target when collected: its original is {0}", originalPath(marked.change))
              : tr("This input was changed on the target during the run: the run is non-conform")}>
            {marked.change.state === "added" ? tr("⚠ added") : marked.collected ? tr("⚠ collected") : marked.change.state === "removed" ? tr("⚠ removed") : tr("⚠ modified")}</span></>}
          {inside > 0 && !expanded.has(e.path) && <> <span className="chip small bad" title={tr("Inputs changed on the target in this folder")}>⚠ {inside}</span></>}
          {e.external && <> <span className="chip small" title={tr("Not in the results zip (large_files.mode: external): it is kept next to it, in <datapack>_results.data/, and linked here")}>{tr("🔗 external")}</span></>}
        </div>
        {e.dir && expanded.has(e.path) && render(e.path, depth + 1)}
      </div>
      );
    });
  const picked = selected && changes[selected.path];
  return (
    <div className="file-browser">
      <div className="tree-box">
        {error && <div className="error-box">{error}</div>}
        {inputs && inputs.length > 0 && (
          <div className="banner warn small inputs-changed">
            <strong>{tr("{0} input file(s) changed on their target during the run: the run is non-conform.", inputs.length)}</strong>
            <ul>{inputs.map((c) => (
              <li key={`${c.slot}/${c.path}`}>
                <button className="link" onClick={() => reveal(c.state === "added" ? c.collected_path! : originalPath(c))}><code>{c.slot}/{c.path}</code></button>
                {" "}<span className="muted">{CHANGE_TEXT[c.state]()}</span>
              </li>))}</ul>
          </div>
        )}
        {render("", 0)}
      </div>
      <div className="viewer">
        {selected ? <FileView href={url(`${base}/${selected.path}${q}`)} path={selected.path} rendered={rendered[selected.path]}
          plot={plot && `${plot}/${selected.path}`} line={selected.path === initial ? line : null}
          change={picked ? { ...picked, originalHref: url(`${base}/${originalPath(picked.change)}${q}`),
            collectedHref: picked.change.collected_path ? url(`${base}/${picked.change.collected_path}${q}`) : null,
            open: reveal } : undefined} /> : <p className="muted">{tr("Pick a file to see it.")}</p>}
      </div>
    </div>
  );
}

/** The file on this host and its data format, when the Plot page can open it (GET plot: 404 when not). */
interface Readable { path: string; format: string; fields: number | null; label: string; names: string[] | null; size: number }

// a data file plotted where it is shown: 3 fields or fewer (its times left out), of 2 to 100k values
const INLINE_FIELDS = 3;
const INLINE_MIN = 2;
const INLINE_MAX = 100_000;
const INLINE_BYTES = 20 << 20;      // a bigger file holds more values: not loaded to find out

/** Why a data file is not plotted where it is shown, known before loading it; null when it may be. */
function quickPlotRefused(file: Readable): string | null {
  if (file.fields == null) return tr("its loader takes too long to list its fields");
  const fields = file.names?.filter((f) => !TIME.test(f));
  if (!fields || fields.length > INLINE_FIELDS)
    return tr("{0} fields besides its times, more than {1}", fields?.length ?? file.fields, INLINE_FIELDS);
  if (!fields.length) return tr("no field besides its times");
  if (file.size > INLINE_BYTES) return tr("{0}, too big to be loaded for a quick look", size(file.size));
  return null;
}

/** The fields of a small data file, plotted (2D, against time) by the Plot page's backend; nothing when it has
 *  too few or too many values. */
function InlinePlot({ file, onSkip }: { file: Readable; onSkip: (why: string) => void }) {
  const box = useRef<HTMLDivElement>(null);
  const [shown, setShown] = useState(false);
  const fields = (file.names || []).filter((f) => !TIME.test(f));
  const key = `${file.path}|${fields.join(",")}`;
  useEffect(() => {
    setShown(false);
    let current = true;
    const spec = { sources: [file.path], projection: "2d", legend: fields.length > 1, xTimestamp: true, maxPoints: INLINE_MAX,
      traces: fields.map((f, i) => ({ id: f, fields: [`${file.label}::${f}`], label: "", color: PALETTE[i % PALETTE.length],
        linestyle: "solid", marker: ",", drawstyle: "default", offset: "", hidden: false })) };
    Promise.all([plotly(), post<{ figure: any; traces: { points: number; error: string | null }[] }>("plot/figure", spec)])
      .then(async ([P, answer]) => {
        if (!current || !box.current) return;
        const points = Math.max(0, ...answer.traces.map((t) => t.points || 0));
        const failed = answer.traces.find((t) => t.error)?.error;
        if (points > INLINE_MAX) return onSkip(tr("{0} values, more than {1}", points.toLocaleString("en-US"), INLINE_MAX.toLocaleString("en-US")));
        if (!answer.figure || points < INLINE_MIN) return onSkip(failed || tr("{0} value{1}, fewer than {2}", points, points === 1 ? "" : "s", INLINE_MIN));
        setShown(true);
        const { data, layout } = themed(answer.figure, key);
        // a quick look: sized to its box, no toolbar (the Plot… button has the rest)
        await P.react(box.current, data, { ...layout, title: undefined, autosize: false, width: box.current.clientWidth, height: 298,
          margin: { l: 50, r: 20, t: 10, b: 40 } }, { ...CONFIG, displayModeBar: false });
      })
      .catch((e) => current && onSkip(e.message || String(e)));
    return () => { current = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  // plotly marks the div it draws in with classes of its own: React must not set its className again
  return <div className={classes("file-plot", !shown && "hidden")}><div ref={box} className="file-plot-canvas" /></div>;
}

// what the viewer shows of a file at first, and adds on each "Load more": a part only, the rest is not downloaded
// (a data file can be GBs)
const VIEW_BYTES = 5 << 20;
// what it shows at most (Load whole file included): past this, the editor and the table freeze; Download, or Plot
const VIEW_MAX = 50 << 20;

/** A part of a file: its bytes from start (max at most), whether the file has more after them, its size when
 *  the server tells it. */
interface Part { bytes: Uint8Array; more: boolean; total: number | null }

/** The bytes [skip, skip + want) of a response's body, at most: the download stops there. */
async function readBody(r: Response, skip: number, want: number): Promise<Uint8Array> {
  const out = new Uint8Array(want);
  let at = 0;
  if (!r.body) {
    const all = new Uint8Array(await r.arrayBuffer()).subarray(skip, skip + want);
    out.set(all);
    return out.subarray(0, all.length);
  }
  const reader = r.body.getReader();
  let seen = 0;     // bytes of the body read, the skipped ones included
  while (at < want) {
    const { done, value } = await reader.read();
    if (done) break;
    const from = Math.max(0, skip - seen);
    seen += value.length;
    if (from >= value.length) continue;
    const take = value.subarray(from, from + want - at);
    out.set(take, at);
    at += take.length;
  }
  if (at >= want) reader.cancel().catch(() => { /* the connection is closed anyway */ });
  return out.subarray(0, at);
}

/** The bytes of the file at href from start, max at most: asked as an HTTP range (206), or, from a server that
 *  answers with the whole file (200), read through the body up to them. One byte more is read to know whether
 *  the file goes on. */
async function readPart(href: string, start: number, max: number, signal: AbortSignal): Promise<Part> {
  const r = await fetch(href, { signal, headers: { Range: `bytes=${start}-${start + max}` } });
  if (r.status === 416) return { bytes: new Uint8Array(0), more: false, total: start };
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  const ranged = r.status === 206;
  const totalHeader = ranged ? r.headers.get("Content-Range")?.split("/")[1] : r.headers.get("Content-Length");
  const total = totalHeader && /^\d+$/.test(totalHeader) ? Number(totalHeader) : null;
  const bytes = await readBody(r, ranged ? 0 : start, max + 1);
  return { bytes: bytes.subarray(0, max), more: bytes.length > max, total };
}

/** Where to cut UTF-8 bytes so that no character is split: before the last one when it is incomplete. */
function utf8Cut(bytes: Uint8Array): number {
  let i = bytes.length;
  let back = 0;
  // up to 3 continuation bytes (10xxxxxx) before the lead byte of the last character
  while (i > 0 && back < 4 && (bytes[i - 1] & 0xc0) === 0x80) { i--; back++; }
  if (i === 0) return bytes.length;
  const lead = bytes[i - 1];
  const len = lead >= 0xf0 ? 4 : lead >= 0xe0 ? 3 : lead >= 0xc0 ? 2 : 1;
  return back + 1 >= len ? bytes.length : i - 1;
}

/** An input changed on its target, as shown with one of its versions: which one, and where both are. */
interface ShownChange {
  change: InputChange;
  collected: boolean;
  originalHref: string;
  collectedHref: string | null;
  open: (path: string) => void;
}

export function FileView({ href, path, rendered, plot, line, change }: { href: string; path: string; rendered?: RenderedFile; plot?: string | false;
  line?: number | null; change?: ShownChange }) {
  const [text, setText] = useState<string | null>(null);
  // how far the text shown goes in the file (bytes), whether the file has more, its size (when known)
  const [shown, setShown] = useState<{ next: number; more: boolean; total: number | null }>({ next: 0, more: false, total: null });
  const [loading, setLoading] = useState(false);
  const loads = useRef<AbortController | null>(null);
  const [readable, setReadable] = useState<Readable | null>(null);
  const [skipped, setSkipped] = useState<string | null>(null);    // why the quick plot was not drawn, found when trying it
  useEffect(() => {
    setReadable(null);
    setSkipped(null);
    if (!plot) return;
    let current = true;
    get<Readable>(plot).then((r) => current && setReadable(r)).catch(() => { /* no data loader reads it */ });
    return () => { current = false; };
  }, [plot]);
  const [error, setError] = useState<string | null>(null);
  const [mode, setMode] = useState<"auto" | "raw">("auto");
  // a file rendered from a template is text, whatever its extension
  const isText = TEXT.test(path) || !!rendered || !!line;      // a line to show: a text file (a script)
  /** Shows the bytes of the file from start, max at most, after the text shown (from 0: instead of it). */
  const load = (start: number, max: number) => {
    loads.current?.abort();
    const aborted = (loads.current = new AbortController());
    setLoading(true);
    readPart(href, start, max, aborted.signal)
      .then(({ bytes, more, total }) => {
        if (aborted.signal.aborted) return;
        // cut at a byte: a character split there is left for the next part
        const end = more ? utf8Cut(bytes) : bytes.length;
        const part = new TextDecoder().decode(bytes.subarray(0, end));
        setText((t) => (start && t !== null ? t + part : part));
        setShown({ next: start + end, more, total: total ?? (more ? null : start + end) });
      })
      .catch((e) => !aborted.signal.aborted && setError(e.message))
      .finally(() => !aborted.signal.aborted && setLoading(false));
  };
  useEffect(() => {
    setText(null);
    setError(null);
    setShown({ next: 0, more: false, total: null });
    if (IMAGE.test(path) || !isText) return;
    load(0, VIEW_BYTES);
    // another file picked meanwhile: the rest of this one is not downloaded
    return () => loads.current?.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [href, path, isText]);
  const room = VIEW_MAX - shown.next;         // what may still be shown
  const loadMore = () => load(shown.next, Math.min(VIEW_BYTES, room));
  const wholeFits = shown.total !== null && shown.total <= VIEW_MAX;
  const loadWhole = () => shown.total !== null && load(shown.next, shown.total - shown.next);
  const keys = Object.entries(rendered?.keys || {});
  const openPlot = () => readable && openInNewTab({ path: "exploit/plot", query: { source: readable.path } });
  const noQuickPlot = readable && (skipped || quickPlotRefused(readable));
  const isJson = JSON_FILE.test(path);
  const jq = useJq(isJson ? path : null, text, shown.more, wholeFits, loading, loadWhole);
  return (
    <div className="file-view">
      <div className="file-view-head">
        <code>{path}</code>
        <span className="spacer" />
        {/\.(csv|tsv)$/i.test(path) && (
          <button className="small" onClick={() => setMode(mode === "auto" ? "raw" : "auto")}>{mode === "auto" ? tr("raw text") : "table"}</button>
        )}
        {readable && (
          <button className="small" onClick={openPlot}
            title={tr("Open it in the Plot subtab of the Exploit tab, in a new browser tab (read as {0}{1})", readable.format, readable.fields != null ? `, ${readable.fields} field${readable.fields === 1 ? "" : "s"}` : "")}>{tr("Plot…")}</button>
        )}
        <a className="button small" href={href} download={path.split("/").pop()}>{tr("Download")}</a>
      </div>
      {error && <div className="error-box">{error}</div>}
      {change && <InputChangeView key={path} shown={change} />}
      {isJson && <JqBar jq={jq} />}
      {keys.length > 0 && (
        <details className="file-keys">
          <summary>
            {trx("{0} key{1} used to generate this file{2}", keys.length, keys.length > 1 ? "s" : "", rendered?.values?.length ? <span className="muted">{tr(": hover an underlined value to see its expression and keys")}</span> : null)}
          </summary>
          <table className="grid compact">
            <tbody>{keys.map(([k, origin]) => <tr key={k}><td><code>{k}</code></td><td className="muted">{origin}</td></tr>)}</tbody>
          </table>
        </details>
      )}
      {readable && (noQuickPlot
        ? <div className="file-plot-note muted small">{trx("No quick plot: {0}.", noQuickPlot)}{" "}
            <button className="link" onClick={openPlot}>{tr("Open it in the Plot tab")}</button>{" "}{tr("(a new browser tab).")}</div>
        : <InlinePlot key={readable.path} file={readable} onSkip={setSkipped} />)}
      {text !== null && shown.more && (
        <div className="file-more muted small">
          {trx("Showing the first {0}{1}, the rest not downloaded. {2}{3}", size(shown.next), shown.total !== null ? tr(" of {0}", size(shown.total)) : "", room > 0 ? <>
            <button className="small" disabled={loading} onClick={loadMore}>{trx("Load {0} more", size(Math.min(VIEW_BYTES, room)))}</button>{" "}
            {wholeFits && <button className="small" disabled={loading} onClick={loadWhole}>{tr("Load whole file")}</button>}
            {!wholeFits && <>{" "}{trx("More than {0} is not shown here: Download it{1}.", size(VIEW_MAX), readable ? tr(", or plot it") : "")}</>}
          </> : <>{trx("The viewer shows {0} at most: Download it{1} for the rest.", size(VIEW_MAX), readable ? tr(", or plot it") : "")}</>, loading && <span>{" "}{tr("Loading…")}</span>)}
        </div>
      )}
      {IMAGE.test(path) && <img className="file-image" src={href} alt={path} />}
      {!IMAGE.test(path) && !isText && <p className="muted">{tr("Binary file: download it to open it.")}</p>}
      {text !== null && /\.(csv|tsv)$/i.test(path) && mode === "auto" && <CsvTable key={href} text={text} tab={/\.tsv$/i.test(path)} partial={shown.more}
        onMore={shown.more && room > 0 && !loading ? loadMore : undefined} />}
      {jq.applied !== null && (jq.result?.error ? <div className="error-box">{jq.result.error}</div>
        : jq.result && !jq.result.output.trim() ? <p className="muted">{tr("No result: the expression outputs nothing.")}</p>
        : jq.result && <CodeEditor uri={`file:///jq/${encodeURIComponent(href)}`} value={jq.result.output} readOnly language="json" height="calc(100vh - 300px)" />)}
      {jq.applied === null && text !== null && !(/\.(csv|tsv)$/i.test(path) && mode === "auto") && (
        /\.(log|txt)$/i.test(path) && !rendered?.values?.length && !line ? <pre className="log">{text}</pre>
          : <CodeEditor uri={`file:///view/${encodeURIComponent(href)}`} value={text} readOnly language={languageOf(path)} height="calc(100vh - 260px)"
            values={rendered?.values} revealLine={line} />
      )}
    </div>
  );
}

const JSON_FILE = /\.json$/i;

// the inputs compared as text at most (each side): bigger ones, their sizes and checksums only
const DIFF_MAX = 10 << 20;

const shortSum = (sum: string | null) => (sum ? sum.slice(0, 16) + "…" : "—");

/** The text of a file's bytes, null when they look binary (a NUL byte, or not UTF-8). */
function asText(bytes: Uint8Array): string | null {
  if (bytes.subarray(0, 8192).includes(0)) return null;
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch {
    return null;
  }
}

async function fetchBytes(href: string): Promise<Uint8Array | null> {
  try {
    const r = await fetch(href);
    return r.ok ? new Uint8Array(await r.arrayBuffer()) : null;
  } catch {
    return null;
  }
}

/** An input changed on its target during the run (SPEC section 9.3): its size and SHA-256 as deployed and as found
 *  at the collect, and, for a modified text file (whatever its extension), the diff of its whole contents (both
 *  versions loaded). The file itself (its table, its quick plot) is shown below it as any other. */
function InputChangeView({ shown }: { shown: ShownChange }) {
  const c = shown.change;
  // both versions as text; "binary" when one is not text
  const [sides, setSides] = useState<{ original: string; collected: string } | "binary" | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [sideBySide, setSideBySide] = useState(true);
  const comparable = c.state === "modified" && (c.size ?? 0) <= DIFF_MAX && (c.collected_size ?? 0) <= DIFF_MAX;
  useEffect(() => {
    setSides(null);
    setProblem(null);
    if (!comparable || !shown.collectedHref) return;
    let current = true;
    Promise.all([fetchBytes(shown.originalHref), fetchBytes(shown.collectedHref)]).then(([a, b]) => {
      if (!current) return;
      if (a === null || b === null) return setProblem(tr("One of its versions cannot be read."));
      const original = asText(a);
      const collected = asText(b);
      setSides(original === null || collected === null ? "binary" : { original, collected });
    });
    return () => { current = false; };
  }, [shown.originalHref, shown.collectedHref, comparable]);
  const other = shown.collected ? (c.state !== "added" ? originalPath(c) : null) : c.collected_path;
  return (
    <div className="input-change">
      <div className="input-change-head">
        <span className="chip bad">⚠ {CHANGE_TEXT[c.state]()}</span>
        <span className="small">{shown.collected ? tr("The version found on the target when collected.") : tr("The input as deployed.")}
          {" "}{tr("The run is non-conform.")}</span>
        <span className="spacer" />
        {other && <button className="small" onClick={() => shown.open(other)}>{shown.collected ? tr("Open the original") : tr("Open the collected version")}</button>}
      </div>
      <table className="grid compact input-change-sums">
        <thead><tr><th /><th>{tr("Size")}</th><th>SHA-256</th></tr></thead>
        <tbody>
          <tr><td>{tr("Deployed")}</td><td>{c.size === null ? "—" : trx("{0} ({1} bytes)", size(c.size), c.size)}</td><td title={c.sha256 || ""}><code>{shortSum(c.sha256)}</code></td></tr>
          <tr className={c.state !== "removed" ? "differs" : ""}><td>{tr("Found at collect")}</td>
            <td>{c.collected_size === null ? tr("missing") : trx("{0} ({1} bytes)", size(c.collected_size), c.collected_size)}</td>
            <td title={c.collected_sha256 || ""}><code>{shortSum(c.collected_sha256)}</code></td></tr>
        </tbody>
      </table>
      {sides === "binary" && <p className="muted small">{tr("Binary file: only its size and checksum are compared.")}</p>}
      {c.state === "modified" && !comparable && <p className="muted small">{tr("Too big to be compared here: download both versions to compare them.")}</p>}
      {problem && <div className="error-box">{problem}</div>}
      {sides && sides !== "binary" && (
        <>
          <div className="input-change-diff-head small">
            <span>{tr("Whole contents, deployed (left) against found at collect (right)")}</span>
            <span className="spacer" />
            <button className="small" onClick={() => setSideBySide(!sideBySide)}>{sideBySide ? tr("inline") : tr("side by side")}</button>
          </div>
          <DiffView original={sides.original} modified={sides.collected} language={languageOf(c.path)} height={360} sideBySide={sideBySide} />
        </>
      )}
      {comparable && !sides && !problem && <p className="muted small">{tr("Loading…")}</p>}
    </div>
  );
}

interface Jq {
  name: string;
  input: string;
  setInput: (v: string) => void;
  /** the expression filtering the file, null: the file as it is */
  applied: string | null;
  /** applies the expression typed, or the one given (put in the field) */
  apply: (expression?: string) => void;
  clear: () => void;
  result: JqResult | null;
  running: boolean;
  history: string[];
  forget: (expression: string) => void;
}

/** The jq filter of a JSON file (path; null: not one): the expression typed, the one applied and its result, and
 *  the expressions used before on files of the same name (kept in the browser). jq reads the whole file: applied
 *  while only a part is loaded, the rest is loaded first when it fits in the viewer (loadWhole). */
function useJq(path: string | null, text: string | null, partial: boolean, wholeFits: boolean, loading: boolean, loadWhole: () => void): Jq {
  const name = path?.split("/").pop() || "";
  const [input, setInput] = useState("");
  const [applied, setApplied] = useState<string | null>(null);
  const [result, setResult] = useState<JqResult | null>(null);
  const [running, setRunning] = useState(false);
  const [history, setHistory] = useState<string[]>([]);
  useEffect(() => {
    setHistory(name ? jqHistory(name) : []);
    setInput("");
    setApplied(null);
    setResult(null);
  }, [path, name]);
  useEffect(() => {
    if (applied === null || text === null) return setRunning(false);
    if (partial) {
      if (wholeFits) {
        setRunning(true);
        if (!loading) loadWhole();
      } else {
        setRunning(false);
        setResult({ output: "", error: tr("jq needs the whole file, and it is too big for the viewer: Download it and run jq on it.") });
      }
      return;
    }
    let current = true;
    setRunning(true);
    runJq(text, applied).then((r) => {
      if (!current) return;
      setResult(r);
      setRunning(false);
      if (!r.error) setHistory(rememberJq(name, applied));
    });
    return () => { current = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [applied, text, partial]);
  return {
    name, input, setInput, applied, result, running, history,
    apply: (given?: string) => {
      if (given !== undefined) setInput(given);
      const expression = (given ?? input).trim();
      if (!expression) return setApplied(null);
      setResult(null);
      // the same expression again: run again (its result may have been an error of a part)
      setApplied(applied === expression ? null : expression);
      if (applied === expression) setTimeout(() => setApplied(expression));
    },
    clear: () => { setApplied(null); setResult(null); },
    forget: (expression: string) => setHistory(forgetJq(name, expression)),
  };
}

/** The jq expression of a JSON file: typed (Enter applies it), or picked among the ones used before on files of
 *  the same name. */
function JqBar({ jq }: { jq: Jq }) {
  const [help, setHelp] = useState(false);
  const list = `jq-history-${jq.name}`;
  const known = jq.history.includes(jq.input.trim());
  return (
    <div className="file-jq">
      <label className="small" htmlFor={`${list}-input`}>{tr("jq expression")}</label>
      <input id={`${list}-input`} className="mono" list={list} value={jq.input} placeholder={jq.history[0] || ".items[] | select(.status == \"failed\")"}
        spellCheck={false} autoComplete="off" onChange={(e) => jq.setInput(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter") jq.apply();
          if (e.key === "Escape") jq.clear();
        }}
        title={tr("Filters the file with jq (Enter). The expressions used on files named {0} are kept in this browser and offered here.", jq.name)} />
      <datalist id={list}>{jq.history.map((h) => <option key={h} value={h} />)}</datalist>
      <button className="small" disabled={!jq.input.trim() || jq.running} onClick={() => jq.apply()}>{tr("Filter")}</button>
      {jq.applied !== null && <button className="small" onClick={jq.clear} title={tr("Show the file as it is")}>{tr("Clear")}</button>}
      {known && <button className="small link" onClick={() => jq.forget(jq.input.trim())}
        title={tr("Remove this expression from the ones kept for files named {0}", jq.name)}>{tr("Forget")}</button>}
      {jq.running && <span className="muted small">{tr("Filtering…")}</span>}
      <button className="small" onClick={() => setHelp(true)} title={tr("jq cheatsheet: the expressions most needed, to run with a click")}>?</button>
      {help && <JqHelp use={(expression) => jq.apply(expression)} onClose={() => setHelp(false)} />}
    </div>
  );
}

const CSV_ROWS = 1000;

/** A CSV text as a table, CSV_ROWS rows at first, more on demand; partial: the text is the start of the file
 *  (its last line may be cut: left out), onMore loads more of it. */
function CsvTable({ text, tab, partial, onMore }: { text: string; tab?: boolean; partial?: boolean; onMore?: () => void }) {
  const [limit, setLimit] = useState(CSV_ROWS);
  const lines = useMemo(() => {
    const all = text.split(/\r?\n/);
    if (partial) all.pop();
    return all.filter(Boolean);
  }, [text, partial]);
  const sep = useMemo(() => {
    const first = lines[0] || "";
    return tab ? "\t" : first.includes(";") && !first.includes(",") ? ";" : ",";
  }, [lines, tab]);
  const rows = useMemo(() => lines.slice(0, limit + 1).map((line) => line.split(sep)), [lines, limit, sep]);
  if (!rows.length) return <p className="muted">{partial ? tr("No complete line yet: load more of the file.") : tr("Empty file.")}</p>;
  const hidden = lines.length - rows.length;
  return (
    <div className="csv">
      <table className="grid compact">
        <thead><tr>{rows[0].map((c, i) => <th key={i}>{c}</th>)}</tr></thead>
        <tbody>{rows.slice(1).map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j}>{c}</td>)}</tr>)}</tbody>
      </table>
      <p className="muted small">
        {(rows.length - 1).toLocaleString("en-US")}{" "}{tr("rows shown")}{hidden > 0 ? tr(", {0} more loaded", hidden.toLocaleString("en-US")) : ""}
        {partial ? tr(", the file goes on") : ""}.{" "}
        {hidden > 0 && <button className="small" onClick={() => setLimit(limit + CSV_ROWS)}>{trx("Show {0} more rows", Math.min(CSV_ROWS, hidden).toLocaleString("en-US"))}</button>}
        {hidden === 0 && onMore && <button className="small" onClick={onMore}>{tr("Load more of the file")}</button>}
        {hidden === 0 && partial && !onMore && tr(" Download the file for the rest.")}
      </p>
    </div>
  );
}
