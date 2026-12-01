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

// The modifiers of the Extract and Inspect tools (routes /extract/check and /extract/rename,
// testsuit.datatools.processing): the chain of steps (time and vertical offsets, scale, downsampling, low-pass and
// high-pass filters) applied in order, the derived parameters (an expression on parameters, evaluated safely on the
// server: testsuit.misc.safeexpr), and the names as the renaming makes them, on the parameters picked.
import { useEffect, useState } from "react";
import { post } from "../api";
import { classes } from "../util";
import { tr, trx } from "../i18n";

export interface StepParam { key: string; label: string; hint?: string; options?: string[]; default?: string; help?: string; when?: Record<string, string[]> }
export interface StepSpec { type: string; label: string; hint?: string; help?: string; params: StepParam[] }
export type Step = Record<string, string> & { type: string };
export interface Derived { name: string; expression: string }

const valueOf = (step: Step, p: StepParam) => step[p.key] ?? p.default ?? "";
const shown = (step: Step, spec: StepSpec, p: StepParam) =>
  Object.entries(p.when || {}).every(([k, vs]) => vs.includes(valueOf(step, spec.params.find((x) => x.key === k)!)));

/** The value of a debounced request: re-asked `ms` after its inputs last changed. */
export function useChecked<T>(path: string, body: unknown, on: boolean, ms = 350): { data: T | null; error: string | null } {
  const [state, setState] = useState<{ data: T | null; error: string | null }>({ data: null, error: null });
  const key = JSON.stringify(body);
  useEffect(() => {
    if (!on) { setState({ data: null, error: null }); return; }
    let live = true;
    const t = window.setTimeout(() => post<T>(path, body).then((data) => live && setState({ data, error: null }))
      .catch((e) => live && setState({ data: null, error: e.message })), ms);
    return () => { live = false; window.clearTimeout(t); };
  }, [key, on]);
  return state;
}

/** The chain of steps: each a card with its parameters (those its method uses), moved up or down, removed; a new one
 * added at the end. fields: the parameters of the input, offered for a drift parameter. */
export function StepsEditor({ specs, steps, onChange, disabled, fields }: {
  specs: StepSpec[]; steps: Step[]; onChange: (s: Step[]) => void; disabled?: boolean; fields: string[];
}) {
  const set = (i: number, k: string, v: string) => onChange(steps.map((s, j) => (j === i ? { ...s, [k]: v } : s)));
  const [helped, setHelped] = useState<Set<number>>(new Set());     // the steps whose help is open
  const toggleHelp = (i: number) => setHelped((h) => { const n = new Set(h); if (n.has(i)) n.delete(i); else n.add(i); return n; });
  const move = (i: number, d: number) => { const n = [...steps]; [n[i], n[i + d]] = [n[i + d], n[i]]; onChange(n); };
  return (
    <div className="steps">
      {steps.map((step, i) => {
        const spec = specs.find((s) => s.type === step.type);
        if (!spec) return null;
        return (
          <div key={i} className="step-card">
            <div className="step-head">
              <span className="step-num">{i + 1}</span><strong>{spec.label}</strong><span className="muted small">{spec.hint}</span>
              <span style={{ flex: 1 }} />
              {(spec.help || spec.params.some((p) => p.help)) && <button className={classes("small", helped.has(i) && "selected")} aria-pressed={helped.has(i)}
                onClick={() => toggleHelp(i)} title={tr("What this step does and what its parameters mean")}>?</button>}
              <button className="small" disabled={disabled || i === 0} onClick={() => move(i, -1)} title={tr("Earlier in the chain")}>↑</button>
              <button className="small" disabled={disabled || i === steps.length - 1} onClick={() => move(i, 1)} title={tr("Later in the chain")}>↓</button>
              <button className="small" disabled={disabled} onClick={() => onChange(steps.filter((_, j) => j !== i))} title={tr("Remove this step")}>✕</button>
            </div>
            {helped.has(i) && <div className="step-help small">
              {spec.help && <p>{spec.help}</p>}
              <dl>{spec.params.filter((p) => shown(step, spec, p) && p.help).map((p) => <div key={p.key}><dt>{p.label}</dt><dd>{p.help}</dd></div>)}</dl>
            </div>}
            <div className="extract-grid">
              {spec.params.filter((p) => shown(step, spec, p)).map((p) => (
                <label key={p.key} className="small field-col" title={p.help || p.hint}>{p.label}
                  {p.options
                    ? <select value={valueOf(step, p)} disabled={disabled} onChange={(e) => set(i, p.key, e.target.value)}>
                        {p.options.map((o) => <option key={o} value={o}>{o}</option>)}</select>
                    : <input className="mono" value={step[p.key] ?? ""} disabled={disabled} placeholder={p.hint || ""}
                        list={p.key === "param" ? "extract-fields" : undefined} onChange={(e) => set(i, p.key, e.target.value)} />}
                </label>))}
            </div>
          </div>);
      })}
      <datalist id="extract-fields">{fields.slice(0, 2000).map((f) => <option key={f} value={f} />)}</datalist>
      <select className="small" value="" disabled={disabled} onChange={(e) => e.target.value && onChange([...steps, { type: e.target.value }])}>
        <option value="">{tr("+ Add a step…")}</option>
        {specs.map((s) => <option key={s.type} value={s.type}>{s.label}</option>)}
      </select>
    </div>
  );
}

/** The check of the chain by the server: the first wrong step, or advice on the order. */
export function StepsCheck({ steps, modifiers }: { steps: Step[]; modifiers: Record<string, string> }) {
  const check = useChecked<{ warnings: string[] }>("extract/check", { steps, modifiers }, steps.length > 0);
  if (check.error) return <div className="banner error small">{check.error}</div>;
  return <>{check.data?.warnings.map((w) => <div key={w} className="banner warn small">{w}</div>)}</>;
}

export const FUNCTIONS = "abs sqrt exp log log10 log2 sin cos tan arcsin arccos arctan arctan2 sinh cosh tanh hypot degrees radians floor ceil round sign minimum maximum clip where isnan isfinite mean median std min max diff integral";

/** The derived parameters: a name and an expression on the parameters of the input, p("<parameter>"). */
export function DerivedEditor({ derived, onChange, disabled }: { derived: Derived[]; onChange: (d: Derived[]) => void; disabled?: boolean }) {
  const set = (i: number, k: keyof Derived, v: string) => onChange(derived.map((d, j) => (j === i ? { ...d, [k]: v } : d)));
  return (
    <div className="steps">
      {derived.map((d, i) => (
        <div key={i} className="derived-row">
          <input className="mono" style={{ width: 140 }} value={d.name} disabled={disabled} placeholder="name" onChange={(e) => set(i, "name", e.target.value)} />
          <span className="muted">=</span>
          <input className="mono" style={{ flex: 1 }} value={d.expression} disabled={disabled} placeholder={tr("sqrt(p(\"ax\")**2 + p(\"ay\")**2)")}
            onChange={(e) => set(i, "expression", e.target.value)} />
          <button className="small" disabled={disabled} onClick={() => onChange(derived.filter((_, j) => j !== i))} title={tr("Remove")}>✕</button>
        </div>))}
      <div><button className="small" disabled={disabled} onClick={() => onChange([...derived, { name: "", expression: "" }])}>{tr("+ Derived parameter")}</button></div>
      {derived.length > 0 && <p className="muted small">
        {trx("{0} reads a parameter (its name, or {1}), {2} the times (s). Operators, comparisons,{3} and the functions {4}. Computed on the times of the first parameter read (the others interpolated), then through the steps like any parameter. No attribute, import or other Python: refused.", <code>p("name")</code>, <code>source::name</code>, <code>t</code>, <code>&amp; | ~</code>, <span className="mono">{FUNCTIONS}</span>)}</p>}
    </div>
  );
}

/** The names as written, on the parameters picked: the renaming of the modifiers, the names given twice flagged. */
export function RenamePreview({ fields, derived, modifiers, format }: { fields: string[]; derived: Derived[]; modifiers: Record<string, string>; format: string }) {
  const on = !!(modifiers.rename_fields_re_match || "").trim() && (fields.length > 0 || derived.some((d) => d.name));
  const r = useChecked<{ names: { field: string; source: string; name: string }[]; duplicates: string[]; clashing: string[] }>("extract/rename",
    { fields: fields.slice(0, 500), derived, modifiers, format }, on);
  if (!on) return null;
  if (r.error) return <div className="banner error small">{r.error}</div>;
  if (!r.data) return <p className="muted small">{tr("Renaming…")}</p>;
  const clash = new Set(r.data.clashing);
  const several = new Set(r.data.names.map((n) => n.source)).size > 1;
  return (
    <div className="rename-preview">
      <div className="small"><strong>{tr("Names as written")}</strong> <span className="muted">({r.data.names.length}{fields.length > 500 ? " first" : ""})</span>
        {clash.size > 0 && <span className="badge warn" style={{ marginLeft: 6 }}
          title={format === "hdf5" ? tr("the same name twice in the group of a source") : tr("the same column name twice: the CSV prefixes it with its source, a database merges them")}>
          {trx("{0} name{1} given twice", r.data.duplicates.length, r.data.duplicates.length === 1 ? "" : "s")}</span>}</div>
      <table className="small mono"><colgroup><col /><col style={{ width: 22 }} /><col /></colgroup><tbody>
        {r.data.names.slice(0, 200).map((n) => (
          <tr key={n.field} className={classes(clash.has(n.field) && "dup")}>
            <td className="cut-start" title={n.field}><bdi>{several ? n.field.replace(/^=/, "derived::") : (n.field.includes("::") ? n.field.slice(n.field.indexOf("::") + 2) : n.field.replace(/^=/, ""))}</bdi></td>
            <td className="muted">→</td><td>{n.name}</td></tr>))}
      </tbody></table>
      {r.data.names.length > 200 && <p className="muted small">{trx("{0} more.", r.data.names.length - 200)}</p>}
    </div>
  );
}
