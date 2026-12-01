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

// The calls to the database while a "List" request runs: the page gives the request a trace id, the server keeps
// the calls its code makes to the database (their secrets hidden) under it, and the page reads them every moment.
import { useEffect, useRef, useState } from "react";
import { get } from "../api";
import { tr } from "../i18n";
import { classes } from "../util";

export interface DbLine { t: number; text: string }

/** useDbLog(route): {lines, track}: track(fn) runs fn(trace) (the request, with the trace in its body) and reads the
 *  calls of the server meanwhile; route is where the server has them ("extract" or "tools"). The lines stay shown
 *  after the request, until the next one. */
export function useDbLog(route: string) {
  const [lines, setLines] = useState<DbLine[]>([]);
  const [status, setStatus] = useState<"ok" | "failed" | null>(null);    // how the last request ended
  const alive = useRef(true);
  useEffect(() => () => { alive.current = false; }, []);
  async function track<T>(fn: (trace: string) => Promise<T>): Promise<T> {
    const trace = Math.random().toString(36).slice(2, 10) + Date.now().toString(36);
    let next = 0, stop = false;
    setLines([]); setStatus(null);
    const poll = async () => {
      try {
        const r = await get<{ lines: DbLine[]; next: number }>(`${route}/dblog/${trace}?since=${next}`);
        next = r.next;
        if (r.lines.length && alive.current) setLines((l) => [...l, ...r.lines]);
      } catch { /* the log is a courtesy: the request tells its own failure */ }
    };
    const timer = (async () => { while (!stop) { await poll(); await new Promise((ok) => setTimeout(ok, 300)); } })();
    try { const r = await fn(trace); if (alive.current) setStatus("ok"); return r; }
    catch (e) { if (alive.current) setStatus("failed"); throw e; }
    finally { stop = true; await timer; await poll(); }
  }
  const reset = () => { setLines([]); setStatus(null); };
  return { lines, status, track, reset };
}

/** The small log area: one line per call, the last one in view; a spinner while the request runs. */
export function DbLog({ lines, busy, status, big, title }: { lines: DbLine[]; busy: boolean; status?: "ok" | "failed" | null; big?: boolean; title?: string }) {
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { const e = end.current; if (e) e.scrollTop = e.scrollHeight; }, [lines.length, busy]);
  if (!lines.length && !busy) return null;
  return (
    <div className="db-log" aria-label={title ?? tr("Calls to the database")}>
      <div className="db-log-head small muted">{busy && <span className="spinner" aria-hidden="true" />}{title ?? (busy ? tr("Calling the database…") : tr("Calls to the database"))}
        {!busy && status && <span className={classes("badge", status === "ok" ? "ok" : "bad")} style={{ marginLeft: 4 }}>{status === "ok" ? tr("ok") : tr("failed")}</span>}</div>
      <div className={classes("db-log-lines mono small", big && "big")} ref={end} role="log">
        {lines.map((l, i) => <div key={i}><span className="muted">{new Date(l.t * 1000).toLocaleTimeString([], { hour12: false })}</span> {l.text}</div>)}
        {busy && !lines.length && <div className="muted">…</div>}
      </div>
    </div>
  );
}
