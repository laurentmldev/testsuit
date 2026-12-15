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

// Small helpers: hash routing, formatting, light Markdown for help texts, notifications.
import { CSSProperties, Fragment, ReactNode, useEffect, useLayoutEffect, useRef, useState } from "react";
import { i18nTexts, tr } from "./i18n";

// ── routing (#/page/arg?key=value) ─────────────────────────────────────

export interface Route {
  parts: string[];
  query: URLSearchParams;
}

function parseHash(): Route {
  const hash = window.location.hash.replace(/^#\/?/, "");
  const [path, query] = hash.split("?");
  return { parts: path.split("/").filter(Boolean).map(decodeURIComponent), query: new URLSearchParams(query || "") };
}

export function useRoute(): Route {
  const [route, setRoute] = useState(parseHash);
  useEffect(() => {
    const on = () => setRoute(parseHash());
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return route;
}

function hashOf(path: string, query?: Record<string, string | null | undefined>): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(query || {})) if (v) q.set(k, v);
  const s = q.toString();
  return "#/" + path.replace(/^\//, "") + (s ? "?" + s : "");
}

export function navigate(path: string, query?: Record<string, string | null | undefined>) {
  window.location.hash = hashOf(path, query);
}

// Opens a route of this app in a new browser tab. The tab is opened at once (inside the click, so the
// browser does not block it as a popup); `target` may be a promise for the route, resolved afterwards, and
// the tab is closed again if it resolves to nothing.
export async function openInNewTab(target: { path: string; query?: Record<string, string | null | undefined> } | null
  | Promise<{ path: string; query?: Record<string, string | null | undefined> } | null>) {
  const base = window.location.href.split("#")[0];
  const tab = window.open("", "_blank");
  let t = null;
  try { t = await target; } catch { /* reported by the caller */ }
  if (!t) { tab?.close(); return; }
  const url = base + hashOf(t.path, t.query);
  if (tab) tab.location.href = url;
  else window.location.hash = hashOf(t.path, t.query);  // popups blocked: open here instead
}

export function setQuery(key: string, value: string | null) {
  const route = parseHash();
  const q = route.query;
  if (value) q.set(key, value);
  else q.delete(key);
  const s = q.toString();
  const hash = "#/" + route.parts.map(encodeURIComponent).join("/") + (s ? "?" + s : "");
  if (window.location.hash !== hash) window.history.replaceState(null, "", hash), window.dispatchEvent(new HashChangeEvent("hashchange"));
}

// ── formatting ──────────────────────────────────────────────────────────

export function ago(iso?: string | null): string {
  if (!iso) return "";
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 0) return "now";
  if (s < 60) return tr("{0}s ago", Math.floor(s));
  if (s < 3600) return tr("{0} min ago", Math.floor(s / 60));
  if (s < 86400) return tr("{0} h {1} min ago", Math.floor(s / 3600), Math.floor((s % 3600) / 60));
  return tr("{0} d ago", Math.floor(s / 86400));
}

/** Renders again every `ms` while `on`: durations and "ago" times of what is still running keep up. */
export function useTick(on: boolean, ms = 1000) {
  const [, setTick] = useState(0);
  useEffect(() => {
    if (!on) return;
    const timer = window.setInterval(() => setTick((t) => t + 1), ms);
    return () => window.clearInterval(timer);
  }, [on, ms]);
}

/** A duration, counting every second while it has no end (a run or step still running): only it renders again. */
export function Elapsed({ from, to }: { from?: string | null; to?: string | null }) {
  useTick(!!from && !to);
  return <>{duration(from, to)}</>;
}

export function duration(from?: string | null, to?: string | null): string {
  if (!from) return "";
  const s = ((to ? new Date(to).getTime() : Date.now()) - new Date(from).getTime()) / 1000;
  if (s < 60) return `${s.toFixed(0)} s`;
  if (s < 3600) return tr("{0} min {1} s", Math.floor(s / 60), Math.floor(s % 60));
  return tr("{0} h {1} min", Math.floor(s / 3600), Math.floor((s % 3600) / 60));
}

export function time(iso?: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  return d.toLocaleString(undefined, { dateStyle: "short", timeStyle: "medium" });
}

export function size(n?: number | null): string {
  if (n === null || n === undefined) return "";
  if (n < 1024) return `${n} B`;
  if (n < 1 << 20) return tr("{0} KB", (n / 1024).toFixed(1));
  if (n < 1 << 30) return tr("{0} MB", (n / (1 << 20)).toFixed(1));
  return tr("{0} GB", (n / (1 << 30)).toFixed(2));
}

export function shortId(id: string): string {
  return id.length > 12 ? id.slice(0, 12) : id;
}

// ── light Markdown: `code`, **bold**, *italic*, [links](https://…), ![pictures](path), headings, lists, code blocks ──

/** Where a picture of a Markdown text is: a web address as is, a relative path from `base` (a datapack's folder). */
function pictureSrc(src: string, base?: string): string | null {
  if (/^(https?:|data:image\/)/i.test(src)) return src;
  if (/^[a-z][a-z0-9+.-]*:/i.test(src) || src.startsWith("//")) return null;    // never javascript: or the like
  return base ? base + src.replace(/^\.\//, "") : null;
}

function inline(text: string, key: number, base?: string): ReactNode {
  const parts = text.split(/(`[^`]+`|\*\*[^*]+\*\*|\*[^*\s][^*]*\*|!\[[^\]]*\]\(<?[^)\s>]+>?(?:\s+"[^"]*")?\)|\[[^\]]+\]\([^)\s]+\)|https?:\/\/[^\s<>()]*[^\s<>().,;:!?'"])/g);
  return (
    <Fragment key={key}>
      {parts.map((p, i) => {
        if (p.startsWith("`") && p.endsWith("`") && p.length > 1) return <code key={i}>{p.slice(1, -1)}</code>;
        if (p.startsWith("**") && p.endsWith("**") && p.length > 4) return <strong key={i}>{p.slice(2, -2)}</strong>;
        if (p.startsWith("*") && p.endsWith("*") && p.length > 2) return <em key={i}>{p.slice(1, -1)}</em>;
        const pic = /^!\[([^\]]*)\]\(<?([^)\s>]+)>?(?:\s+"([^"]*)")?\)$/.exec(p);
        if (pic) {
          const src = pictureSrc(pic[2], base);
          return src ? <a key={i} href={src} target="_blank" rel="noopener noreferrer" className="md-picture" onClick={(e) => e.stopPropagation()}>
            <img src={src} alt={pic[1]} title={pic[3] || pic[1]} loading="lazy" /></a> : <span key={i} className="muted">[{pic[1] || pic[2]}]</span>;
        }
        const md = /^\[([^\]]+)\]\(([^)\s]+)\)$/.exec(p);
        const href = md ? md[2] : /^https?:\/\//.test(p) ? p : null;
        if (href && /^(https?:|mailto:)/i.test(href))   // only web and mail links: never javascript: or the like
          return <a key={i} href={href} target="_blank" rel="noopener noreferrer" onClick={(e) => e.stopPropagation()}>{md ? md[1] : p}</a>;
        return p;
      })}
    </Fragment>
  );
}

/** A small spinning ring, with what is being waited for next to it. */
export function Spinner({ text, className }: { text?: string; className?: string }) {
  return (
    <span className={classes("spinner-line", className)} role="status" aria-live="polite">
      <span className="spinner" aria-hidden="true" />{text && <span>{text}</span>}
    </span>
  );
}

/** The comments of a command or a status probe (notes for the people, never run), read-only. */
export function CommentsNote({ text, compact }: { text?: string | null; compact?: boolean }) {
  if (typeof text !== "string" || !text.trim()) return null;
  return (
    <div className={classes("comments-note", compact && "compact")}>
      <span className="comments-label">{tr("Comments")}</span>
      <Markdown text={text} />
    </div>
  );
}

/** Light Markdown. base: where the relative paths of its pictures are (a datapack's folder, as an API URL). */
export function Markdown({ text, className, base }: { text?: string | null; className?: string; base?: string }) {
  if (!text) return null;
  const blocks: ReactNode[] = [];
  let list: string[] = [];
  let ordered = false;
  const flush = () => {
    if (list.length) {
      const items = list.map((l, i) => <li key={i}>{inline(l, i, base)}</li>);
      blocks.push(ordered ? <ol key={blocks.length}>{items}</ol> : <ul key={blocks.length}>{items}</ul>);
    }
    list = [];
  };
  for (const para of text.split(/\n\n+/)) {
    if (para.trimStart().startsWith("```")) {              // a code block (without blank lines in it)
      flush();
      blocks.push(<pre key={blocks.length} className="md-code">{para.trim().split("\n").slice(1).filter((l, i, all) => i < all.length - 1 || !l.startsWith("```")).join("\n")}</pre>);
      continue;
    }
    for (const line of para.split("\n")) {
      const item = /^\s*(?:([-*])|(\d+)[.)])\s+(.*)$/.exec(line);
      const heading = /^(#{1,4})\s+(.*)$/.exec(line);
      if (item) {
        if (list.length && ordered !== !item[1]) flush();
        ordered = !item[1];
        list.push(item[3]);
      } else {
        flush();
        if (heading) blocks.push(<div key={blocks.length} className={`md-h md-h${heading[1].length}`}>{inline(heading[2], 0, base)}</div>);
        else if (line.trim()) blocks.push(<p key={blocks.length}>{inline(line, 0, base)}</p>);
      }
    }
    flush();
  }
  return <div className={"md " + (className || "")}>{blocks}</div>;
}

// ── notifications ───────────────────────────────────────────────────────

type Toast = { id: number; text: string; kind: "ok" | "error" | "info" };
let toasts: Toast[] = [];
const toastListeners = new Set<(t: Toast[]) => void>();
let nextToast = 1;

export function notify(text: string, kind: Toast["kind"] = "ok") {
  const toast = { id: nextToast++, text, kind };
  toasts = [...toasts, toast];
  toastListeners.forEach((l) => l(toasts));
  window.setTimeout(() => {
    toasts = toasts.filter((t) => t.id !== toast.id);
    toastListeners.forEach((l) => l(toasts));
  }, kind === "error" ? 9000 : 4000);
}

export function Toasts() {
  const [list, setList] = useState<Toast[]>(toasts);
  useEffect(() => {
    toastListeners.add(setList);
    return () => {
      toastListeners.delete(setList);
    };
  }, []);
  return (
    <div className="toasts">
      {list.map((t) => (
        <div key={t.id} className={"toast " + t.kind}>
          {t.text}
        </div>
      ))}
    </div>
  );
}

/** Runs an action, notifying its error (and its success message when given). */
export async function attempt<T>(action: () => Promise<T>, success?: string): Promise<T | undefined> {
  try {
    const result = await action();
    if (success) notify(success);
    return result;
  } catch (e: any) {
    notify(String(e?.message || e), "error");
    return undefined;
  }
}

export function classes(...names: (string | false | null | undefined)[]): string {
  return names.filter(Boolean).join(" ");
}

export const STATE_COLORS: Record<string, string> = {
  succeeded: "ok", passed: "ok", running: "run", active: "run", queued: "wait", waiting: "wait", "waiting for lab resources": "wait", pending: "wait",
  failed: "bad", error: "bad", broken: "bad", offline: "bad", cancelled: "muted", killed: "bad", skipped: "muted",
  idle: "idle", configured: "info", unknown: "muted", done: "ok", OK: "ok", FAILED: "bad",
};

/** A component's address: its name of the lab's host names (tsq_hosts) when it has one, the address it stands for
 *  shown when pointed at; else the address. */
export function Address({ host, alias }: { host?: string | null; alias?: string | null }) {
  if (!alias) return <>{host}</>;
  return <span className="host-alias" title={tr("{0} is {1} (the lab's host names)", alias, host)}>{alias}</span>;
}

// the states and verdicts a badge shows, as the server sends them: shown translated
const STATE_WORDS = new Set(i18nTexts(["succeeded", "passed", "running", "active", "queued", "waiting", "waiting for lab resources", "pending",
  "failed", "error", "broken", "offline", "cancelled", "killed", "skipped", "idle", "configured", "unknown", "done", "OK", "FAILED",
  "reserved", "selftest", "cleaning", "waiting_resources", "conform", "non-conform", "not run", "loaded", "not loaded", "partial",
  "uncovered", "accepted", "rejected", "open", "closed", "starting", "restarting", "stopped", "unreachable", "hold", "maintenance"]));

export function Badge({ value, title }: { value?: string | null; title?: string }) {
  if (!value) return null;
  return (
    <span className={"badge " + (STATE_COLORS[value] || "muted")} title={title}>
      {STATE_WORDS.has(value) ? tr(value) : value}
    </span>
  );
}

/** What the user types in an id field, as an id: other characters than letters, digits and "_" as "_". Unlike slug(),
 * nothing is trimmed and nothing is made up, so an empty field stays empty (and shows as invalid). */
export function idInput(text: string): string {
  return text.replace(/[^A-Za-z0-9_]+/g, "_");
}

/** The same for a lab id (stage, component, lab role or component, stage type): components (inventory host
 * names) may also have "." and "-". */
export function labIdInput(text: string): string {
  return text.replace(/[^A-Za-z0-9_.-]+/g, "_");
}

/** A lab id for a name. */
export function labId(name: string): string {
  return labIdInput(name).replace(/^_+/, "");
}

/** Why a lab id is not usable, or null. */
export function labIdProblem(id: string, taken: Iterable<string> = []): string | null {
  return idProblem(id, taken);
}

/** Why an id is not usable, or null. */
export function idProblem(id: string, taken: Iterable<string> = []): string | null {
  if (!id) return "required";
  if (!/[A-Za-z0-9]/.test(id)) return tr("letters or digits needed");
  if ([...taken].includes(id)) return tr("already used");
  return null;
}

export function slug(text: string): string {
  return text.toLowerCase().replace(/[^a-z0-9_]+/g, "_").replace(/^_+|_+$/g, "") || "item";
}

/** A name not in taken: base, base_2, base_3... */
export function freeName(base: string, taken: Iterable<string>): string {
  const set = new Set(taken);
  if (!set.has(base)) return base;
  for (let n = 2; ; n++) if (!set.has(`${base}_${n}`)) return `${base}_${n}`;
}

export function relPath(from: string, to: string): string {
  // relative path from the folder of file `from` to file `to` (both relative to the same root)
  const a = from.split("/").slice(0, -1);
  const b = to.split("/");
  let i = 0;
  while (i < a.length && i < b.length - 1 && a[i] === b[i]) i++;
  return [...Array(a.length - i).fill(".."), ...b.slice(i)].join("/") || ".";
}

export function joinPath(fromFile: string, rel: string): string {
  const parts = fromFile.split("/").slice(0, -1);
  for (const p of rel.split("/")) {
    if (p === "..") parts.pop();
    else if (p !== "." && p !== "") parts.push(p);
  }
  return parts.join("/");
}

/** A probe or command that does not run on its own component but through another one (``via``: a jump host, a
 *  stage server…): the component it runs on, in the accent colour, so it is not taken for the component itself. */
export function ViaTag({ via, host, label, children, title }: {
  via: string; host?: string | null; label?: string | null; children?: ReactNode; title?: string;
}) {
  return (
    <span className="via-tag" title={title ?? tr("Runs on {0}{1}, not on the component itself: {2} reaches it", via, host ? ` (${host})` : "", via)}>
      <span className="via-arrow" aria-hidden="true">↪</span>{children ?? "via"} <strong>{label || via}</strong>{host && <span className="via-host"> {host}</span>}
    </span>
  );
}

/** Where a probe or command goes when it runs through another component: from the sequencer to the component it
 *  runs on, which reaches the target. */
export function ViaRoute({ via, viaHost, target, targetHost }: {
  via: string; viaHost?: string | null; target: string; targetHost?: string | null;
}) {
  return (
    <div className="via-route">
      <div className="via-route-path">
        <span className="via-node muted">{tr("sequencer")}</span>
        <span className="via-link" aria-hidden="true">→</span>
        <span className="via-node via-hop"><strong>{via}</strong>{viaHost && <span className="via-host"> {viaHost}</span>}</span>
        <span className="via-link" aria-hidden="true">→</span>
        <span className="via-node"><strong>{target}</strong>{targetHost && <span className="via-host"> {targetHost}</span>}</span>
      </div>
    </div>
  );
}

/** A line a traced command ran (the sequencer's set -x: "+tsq$ "), in its output just before what it printed. */
const TRACED = /^\++tsq\$ /;
/** A note of the sequencer in a step log ("[tsq <time>] …"). */
const NOTE = /^\[tsq [^\]]*\] /;
/** The notes that say what a step executes: the lab command it runs and on which component, then where it runs
 *  ("run on <host>: …", its next lines indented); they stand out from the other notes. The command itself is shown
 *  there by where it runs only: its traced lines just below show it, line by line (the raw log keeps it whole). */
const NOTE_LAB_COMMAND = /^\[tsq [^\]]*\] lab command /;
const NOTE_EXEC = /^\[tsq [^\]]*\] (run|start \(detached\)) on /;
const NOTE_GOES_ON = /^\[tsq [^\]]*\]   /;

/** A comment line of a traced command, made a no-op (": '# …'") to show where it is; null for another line. */
function commentOf(ran: string): string | null {
  if (!ran.startsWith(": ")) return null;
  let arg = ran.slice(2);
  if (arg.startsWith("'") && arg.endsWith("'")) arg = arg.slice(1, -1).replace(/'\\''/g, "'");   // bash quotes it
  return arg.startsWith("#") ? arg : null;
}

/** The words that color a line of output: red for an error, orange for a warning, green for a success. */
const LINE_BAD = /\bexit status [1-9]|\b(error|errors|err|fail|fails|failed|failure|fatal|exception|traceback|critical|panic|denied|refused)\b/i;
const LINE_WARN = /\b(warn|warning|warnings|deprecated|deprecation)\b/i;
const LINE_OK = /\b(ok|success|succeeded|successful|successfully|done|passed|ready)\b/i;
/** A line where a Python traceback goes on: its frames ("  File ..."), their code, and "During handling..." lines. */
const TRACEBACK_GOES_ON = /^(\s+\S|\s*$|During handling|The above exception)/;

/** The tone of a line of output, from its words: "bad", "warn", "ok" or "". */
export function lineTone(line: string): string {
  return LINE_BAD.test(line) ? "bad" : LINE_WARN.test(line) ? "warn" : LINE_OK.test(line) ? "ok" : "";
}

/** ANSI escape sequences in a command's output: the colors and styles (SGR, "ESC[0;32m") are shown, the other
 *  control sequences (cursor moves, line erasing) are dropped. */
const ANSI = /\x1b\[([0-9;:?]*)([A-Za-z])|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[()][A-Za-z0-9]|\x1b[=>]/g;
const ANSI_TEST = /\x1b/;

/** The style of ANSI-colored text: foreground and background (a class "0".."15", or a CSS color), weight... */
interface AnsiStyle { fg?: string; bg?: string; bold?: boolean; dim?: boolean; italic?: boolean; underline?: boolean; inverse?: boolean }

/** A color of the 256-color palette, as CSS (16 to 255; 0 to 15 are classes, themed). */
function ansi256(n: number): string {
  if (n < 232) {
    const c = n - 16, v = [0, 95, 135, 175, 215, 255];
    return `rgb(${v[Math.floor(c / 36)]},${v[Math.floor(c / 6) % 6]},${v[c % 6]})`;
  }
  const g = 8 + (n - 232) * 10;
  return `rgb(${g},${g},${g})`;
}

/** The style after an SGR sequence's parameters ("0;32", "38;5;208", "1"...). */
function applySgr(style: AnsiStyle, params: string): AnsiStyle {
  const codes = params === "" ? [0] : params.split(/[;:]/).map((p) => (p === "" ? 0 : Number(p)));
  let st = { ...style };
  for (let i = 0; i < codes.length; i++) {
    const c = codes[i];
    if (c === 0) st = {};
    else if (c === 1) st.bold = true;
    else if (c === 2) st.dim = true;
    else if (c === 3) st.italic = true;
    else if (c === 4) st.underline = true;
    else if (c === 7) st.inverse = true;
    else if (c === 22) { st.bold = false; st.dim = false; }
    else if (c === 23) st.italic = false;
    else if (c === 24) st.underline = false;
    else if (c === 27) st.inverse = false;
    else if (c >= 30 && c <= 37) st.fg = String(c - 30);
    else if (c >= 90 && c <= 97) st.fg = String(c - 90 + 8);
    else if (c === 39) st.fg = undefined;
    else if (c >= 40 && c <= 47) st.bg = String(c - 40);
    else if (c >= 100 && c <= 107) st.bg = String(c - 100 + 8);
    else if (c === 49) st.bg = undefined;
    else if (c === 38 || c === 48) {                     // 38;5;n or 38;2;r;g;b
      let color: string | undefined;
      if (codes[i + 1] === 5 && i + 2 < codes.length) {
        const n = codes[i + 2];
        color = n < 16 ? String(n) : ansi256(n);
        i += 2;
      } else if (codes[i + 1] === 2 && i + 4 < codes.length) {
        color = `rgb(${codes[i + 2]},${codes[i + 3]},${codes[i + 4]})`;
        i += 4;
      }
      if (c === 38) st.fg = color; else st.bg = color;
    }
  }
  return st;
}

/** The pieces of a line, each with the ANSI style it has, from the style the line starts with; and the style
 *  it ends with (it goes on to the next line, as in a terminal). */
function ansiPieces(line: string, start: AnsiStyle): { pieces: { text: string; style: AnsiStyle }[]; end: AnsiStyle } {
  const pieces: { text: string; style: AnsiStyle }[] = [];
  let style = start, last = 0;
  for (const m of line.matchAll(ANSI)) {
    if (m.index! > last) pieces.push({ text: line.slice(last, m.index), style });
    if (m[2] === "m") style = applySgr(style, m[1] ?? "");
    last = m.index! + m[0].length;
  }
  if (last < line.length) pieces.push({ text: line.slice(last), style });
  return { pieces, end: style };
}

function AnsiSpan({ text, style }: { text: string; style: AnsiStyle }) {
  let { fg, bg } = style;
  if (style.inverse) [fg, bg] = [bg ?? "bg", fg ?? "fg"];
  const isClass = (c?: string) => c !== undefined && /^(\d+|fg|bg)$/.test(c);
  const css: CSSProperties = {};
  if (fg && !isClass(fg)) css.color = fg;
  if (bg && !isClass(bg)) css.background = bg;
  if (style.bold) css.fontWeight = 700;
  if (style.dim) css.opacity = 0.7;
  if (style.italic) css.fontStyle = "italic";
  if (style.underline) css.textDecoration = "underline";
  const cls = classes(isClass(fg) && `ansi-fg-${fg}`, isClass(bg) && `ansi-bg-${bg}`);
  return cls || Object.keys(css).length ? <span className={cls || undefined} style={css}>{text}</span> : <>{text}</>;
}

/** The output of a command as a console: each line it ran, shown as a prompt, then what that line printed; its
 *  comments where they are. The lines it printed keep their ANSI colors (ESC[0;32m...); a line without any is
 *  colored by its words (error, warning, success), and a Python traceback in red as a whole, down to its
 *  exception line. */
export function ConsoleText({ text }: { text: string }) {
  const lines = text.split("\n");
  if (lines.length && lines[lines.length - 1] === "") lines.pop();
  let traceback = false;
  let exec = false;                       // in the lines of a "run on <host>:" note
  let style: AnsiStyle = {};
  return (
    <>
      {lines.map((raw, i) => {
        const colored = ANSI_TEST.test(raw) || Object.keys(style).length > 0;
        let content: ReactNode = null;
        let line = raw.replace(/\r$/, "");
        if (colored) {
          const { pieces, end } = ansiPieces(line.slice(line.lastIndexOf("\r") + 1), style);   // a \r rewrites the line
          style = end;
          line = pieces.map((p) => p.text).join("");
          content = pieces.map((p, j) => <AnsiSpan key={j} text={p.text} style={p.style} />);
        } else line = line.slice(line.lastIndexOf("\r") + 1);
        if (TRACED.test(line)) {
          traceback = false;
          const ran = line.replace(TRACED, "");
          return commentOf(ran) !== null
            ? <div key={i} className="console-comment">{commentOf(ran)}</div>
            : <div key={i} className="console-cmd"><span className="console-prompt">$ </span>{ran}</div>;
        }
        let tone = colored ? "" : lineTone(line);        // colors given by the command win over its words
        if (/^Traceback \(most recent call last\)/.test(line)) traceback = true;
        else if (traceback) {
          if (!colored) tone = "bad";
          if (!TRACEBACK_GOES_ON.test(line)) traceback = false;      // the exception line ends it
        }
        if (NOTE_LAB_COMMAND.test(line)) {
          exec = false;
          return <div key={i} className="console-note console-labcmd">{line.replace(NOTE, "")}<span className="console-stamp">{line.match(NOTE)![0]}</span></div>;
        }
        if (exec && NOTE_GOES_ON.test(line)) return null;          // the next lines of the command: shown traced
        if (NOTE_EXEC.test(line)) {
          exec = true;
          const said = line.replace(NOTE, "");
          return <div key={i} className="console-note console-exec">{said.includes(": ") ? said.slice(0, said.indexOf(": ")) : said}</div>;
        }
        exec = false;
        return NOTE.test(line)
          ? <div key={i} className={classes("console-note", tone && `tone-${tone}`)}>{content ?? line}</div>
          : <div key={i} className={classes("console-out", tone && `tone-${tone}`)}>{content ?? (line || " ")}</div>;
      })}
    </>
  );
}

/** The output of a command that runs, kept in view: as lines come, the dialog (or page) scrolls with them, unless
 *  the user scrolled away from its end (to read above), then it stays where it is until they come back. */
export function LiveConsole({ text, empty }: { text: string; empty?: ReactNode }) {
  const end = useRef<HTMLDivElement>(null);
  const following = useRef(true);
  useEffect(() => {                          // what the user does: back at its end, or away from it
    const check = () => {
      const r = end.current?.getBoundingClientRect();
      if (r) following.current = r.top <= window.innerHeight + 40;
    };
    window.addEventListener("scroll", check, true);      // any scroll: the page's or the dialog's
    return () => window.removeEventListener("scroll", check, true);
  }, []);
  useLayoutEffect(() => {
    if (following.current) end.current?.scrollIntoView({ block: "end" });
  }, [text]);
  return (
    <pre className="small console">
      {text ? <ConsoleText text={text} /> : empty}
      <div ref={end} />
    </pre>
  );
}

/** A button opening a short list of actions under it (a menu); a click outside, or Escape, closes it. */
export function MenuButton({ label, items, disabled, title, className, caret = true }: {
  label: ReactNode; disabled?: boolean; title?: string;
  className?: string;     // of the button
  caret?: boolean;        // the ▾ after the label
  items: { label: ReactNode; title?: string; onClick: () => void }[];
}) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    const escape = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("mousedown", away);
      document.removeEventListener("keydown", escape);
    };
  }, [open]);
  return (
    <span className="menu-button" ref={box}>
      <button className={className} disabled={disabled} title={title} aria-haspopup="menu" aria-expanded={open}
        onClick={(e) => { e.stopPropagation(); setOpen((o) => !o); }}>
        {label}{caret && <> <span className="menu-caret" aria-hidden="true">▾</span></>}
      </button>
      {open && (
        <div className="menu" role="menu">
          {items.map((item, i) => (
            <button key={i} role="menuitem" title={item.title} onClick={(e) => { e.stopPropagation(); setOpen(false); item.onClick(); }}>{item.label}</button>
          ))}
        </div>
      )}
    </span>
  );
}

/** The click handler of an accordion's bar: a click anywhere on the bar opens or closes it, except on what the bar
 *  holds that does something else (a button, a link, a field, a menu) or while text is being selected. */
export function barToggle(toggle: () => void) {
  return (e: { target: EventTarget; currentTarget: EventTarget }) => {
    const target = e.target as HTMLElement;
    const inner = target.closest("button, a, input, select, textarea, label, summary, [contenteditable], [role=button], [role=combobox], .combo, .no-bar-toggle");
    if (inner && inner !== e.currentTarget && (e.currentTarget as HTMLElement).contains(inner)) return;
    if (window.getSelection()?.toString()) return;
    toggle();
  };
}

/** On a step card: the breakpoint its pipeline writes ('always', 'on_error'; none for 'manual'), struck when an
 *  operator cleared it for the run; in a run not ended (by), also a breakpoint an operator ticked, and the steps still
 *  to come in step mode 'each', so the pauses show before they happen. */
export function BreakpointTag({ mode, cleared, by = "pipeline" }: { mode?: string | null; cleared?: boolean; by?: "pipeline" | "operator" | "each" }) {
  if (mode !== "always" && mode !== "on_error") return null;
  const title = cleared ? tr("Its breakpoint is cleared for this run")
    : by === "operator" ? tr("Breakpoint ticked for this run: the run will pause after this step")
    : by === "each" ? tr("Step mode pause after each step: the run will pause after this step")
    : mode === "always" ? tr("Breakpoint: the run pauses after this step") : tr("Breakpoint on error: the run pauses after this step when it fails");
  return <span className={classes("chip", "breakpoint-tag", mode === "on_error" && "on-error", by !== "pipeline" && by, cleared && "cleared")} title={title}>
    {by === "each" ? tr("⏸ each step") : mode === "always" ? tr("⏸ breakpoint") : tr("⏸ on error")}</span>;
}
