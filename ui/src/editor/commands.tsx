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

// Editors of command definitions (lab components, stage and host overrides), ready checks
// (wait_for) and expected results, used by every form that has commands.
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Choices, Combo, Dialog, Field, helpText, KeyValues, Section, Tags, Text, Toggle, type Choice } from "../fields";
import { CodeEditor } from "../monaco";
import { classes, CommentsNote, freeName, Markdown } from "../util";

export { CommentsNote };
import { ItemLink, OriginLink } from "./links";
import { clone, useSession, viaChoices } from "./state";
import { tr, trx } from "../i18n";

const CMD_PATH = ["component_classes", "_", "commands", "_"];

export const WELL_KNOWN = ["start", "stop", "ready", "install", "version", "deploy", "collect", "kill"];

export function commandKind(spec: any): string {
  if (!spec || typeof spec !== "object") return "run";
  for (const k of ["builtin", "wait_for", "signal", "run", "python", "http"]) if (k in spec) return k;
  return Object.keys(spec).find((k) => !["timeout", "detach", "expect", "env", "via", "comments", "params"].includes(k)) || "run";
}

/** The editable comments of a command or a status probe. */
export function CommentsField({ value, onChange, help }: { value: any; onChange: (v: string) => void; help?: string }) {
  return (
    <Field name="comments" label={tr("Comments")} help={help} wide hint={tr("notes for the people who maintain it (Markdown): never run")}>
      <Text multiline value={typeof value === "string" ? value : ""} onChange={onChange}
        placeholder={tr("Why it is done this way, what to beware of, what was tried…")} />
    </Field>
  );
}

export function pythonSummary(py: any): string {
  if (!py || typeof py !== "object") return "";
  if (py.script) return String(py.script).split("/").pop() || "";
  const first = String(py.code || "").split("\n").find((l) => l.trim() && !l.startsWith("import ")) || "";
  return tr("code: {0}", first.trim().slice(0, 40));
}

/** The `python` action of a step or a command: a script on the target, or inline code edited as Python. */
export function PythonEditor({ value, onChange, help, uri }: {
  value: any; onChange: (v: any) => void; help: (field: string) => string | undefined; uri: string;
}) {
  const v = value && typeof value === "object" ? value : {};
  const inline = "code" in v;
  const set = (k: string, x: any) => {
    const next = { ...v, [k]: x };
    if (x === "" || x === undefined || (Array.isArray(x) && !x.length)) delete next[k];
    onChange(next);
  };
  return (
    <>
      <Field label={tr("Source")} help={help("")}>
        <Choices value={inline ? "code" : "script"} onChange={(k) => {
          if (!k || k === (inline ? "code" : "script")) return;
          const { code, script, ...rest } = v;
          onChange(k === "code" ? { ...rest, code: code ?? "import sys\n\nprint(keys['run']['id'])\nsys.exit(0)\n" }
            : { ...rest, script: script ?? "{{ component.input_dir }}/check.py" });
        }} choices={[
          { value: "script", label: tr("a script file"), description: tr("on the target, usually an input of the component") },
          { value: "code", label: tr("inline code"), description: tr("written here, the keys as `keys`") },
        ]} />
      </Field>
      {inline ? (
        <Field label={tr("Code")} help={help("code")} wide>
          <div className="code-box"><CodeEditor uri={uri} language="python" value={String(v.code ?? "")} onChange={(x) => onChange({ ...v, code: x })} height={200} /></div>
        </Field>
      ) : (
        <>
          <Field label={tr("Script")} help={help("script")} wide><Text keys mono value={v.script} onChange={(x) => set("script", x)} placeholder="{{ component.input_dir }}/check.py" /></Field>
          <Field label={tr("Arguments")} help={help("args")}><Tags keys value={v.args} onChange={(x) => set("args", x)} placeholder="{{ component.output_dir }}" /></Field>
        </>
      )}
      <Field label={tr("Interpreter")} help={help("interpreter")}>
        <Combo mono value={v.interpreter} onChange={(x) => set("interpreter", x)} choices={[
          { value: "python3", description: tr("the default on a component") },
          { value: "{{ component.vars.venv }}/bin/python", description: tr("a virtual environment named by a component variable") },
        ]} />
      </Field>
    </>
  );
}

export function summary(spec: any): string {
  if (!spec || typeof spec !== "object") return String(spec ?? "");
  const kind = commandKind(spec);
  if (kind === "run") return `${spec.detach ? "start " : ""}${spec.run ?? ""}${spec.via ? ` (via ${spec.via})` : ""}`;
  if (kind === "python") return tr("python {0}", pythonSummary(spec.python));
  if (kind === "http") return `${httpSummary(spec.http)}${spec.via ? ` (via ${spec.via})` : ""}`;
  if (kind === "builtin") return tr("built-in {0}", spec.builtin);
  if (kind === "signal") return tr("signal {0}{1}", spec.signal, spec.timeout ? `, then KILL after ${spec.timeout}` : "");
  if (kind === "wait_for") {
    const w = spec.wait_for || {};
    const check = Object.keys(w).find((k) => !["timeout", "interval", "component"].includes(k));
    return tr("wait for {0} {1}{2}", check || "?", check ? JSON.stringify(w[check]) : "", w.timeout || spec.timeout ? ` (${w.timeout || spec.timeout})` : "");
  }
  return `${kind}: ${JSON.stringify(spec[kind])}`;
}

export function useCommandHelp() {
  const { schemas } = useSession();
  return (field: string) => helpText(schemas.library, [...CMD_PATH, field]);
}

export function nameChoices(schemas: any, existing: string[]): Choice[] {
  const props = schemas.library?.properties?.component_classes?.additionalProperties?.properties?.commands?.properties || {};
  return WELL_KNOWN.filter((n) => !existing.includes(n)).map((n) => ({ value: n, description: (props[n]?.markdownDescription || "").split("\n\n")[0] }));
}

export function ExpectEditor({ value, onChange }: { value: any; onChange: (v: any) => void }) {
  const help = useCommandHelp();
  const v = value || {};
  const set = (k: string, x: any) => {
    const next = { ...v, [k]: x };
    if (x === "" || x === undefined || (Array.isArray(x) && !x.length)) delete next[k];
    onChange(Object.keys(next).length ? next : undefined);
  };
  const codes = v.exit === undefined ? [] : Array.isArray(v.exit) ? v.exit.map(String) : [String(v.exit)];
  return (
    <div className="inline-fields">
      <Field label={tr("Exit codes")} help={help("expect")}>
        <Tags value={codes} onChange={(l) => set("exit", l.map((c) => (/^\d+$/.test(c) ? Number(c) : c)))}
          choices={[{ value: "0", description: "success" }, { value: "1" }, { value: "any", description: tr("accept every exit code") }]} placeholder={tr("default 0")} />
      </Field>
      <Field name="expect.stdout" label={tr("Output matches")} help={tr("Regular expression the standard output must match (multi-line).")}>
        <Text mono value={v.stdout} onChange={(x) => set("stdout", x)} placeholder={tr("regex, optional")} />
      </Field>
    </div>
  );
}

/** A short line for an HTTP request: its method and URL. */
export function httpSummary(h: any): string {
  if (!h) return "";
  if (typeof h === "string") return tr("GET {0}", h);
  return `${String(h.method || "GET").toUpperCase()} ${h.url || ""}`;
}

/** Parses a JSON value typed in a field; undefined while it is not valid JSON yet. */
function parseJson(text: string): { ok: boolean; value?: any } {
  if (!text.trim()) return { ok: true, value: undefined };
  try {
    return { ok: true, value: JSON.parse(text) };
  } catch {
    return { ok: false };
  }
}

/** A JSON value edited as text, kept as typed until it parses. */
function JsonField({ value, onChange, placeholder }: { value: any; onChange: (v: any) => void; placeholder?: string }) {
  const [draft, setDraft] = useState<string | null>(null);
  const shown = draft ?? (value === undefined ? "" : JSON.stringify(value, null, 1));
  const parsed = parseJson(shown);
  return <Text keys mono multiline value={shown} invalid={!parsed.ok} placeholder={placeholder} onChange={(x) => {
    setDraft(x);
    const p = parseJson(x);
    if (p.ok) onChange(p.value);
  }} onBlur={() => setDraft(null)} />;
}

/** An HTTP request (a REST API call): the `http` of a command, a step, a status probe or a wait_for.
 * withSave: commands and steps keep the answer with the results. */
export function HttpEditor({ value, onChange, help, withSave }: {
  value: any; onChange: (v: any) => void; help: (field: string) => string | undefined; withSave?: boolean;
}) {
  const v = typeof value === "string" ? { url: value } : value && typeof value === "object" ? value : {};
  const set = (k: string, x: any) => {
    const next = { ...v, [k]: x };
    if (x === "" || x === undefined || x === null || (typeof x === "object" && !Array.isArray(x) && !Object.keys(x).length)) delete next[k];
    onChange(next);
  };
  const expect = v.expect || {};
  const setExpect = (k: string, x: any) => {
    const next = { ...expect, [k]: x };
    if (x === "" || x === undefined || (Array.isArray(x) && !x.length)) delete next[k];
    set("expect", Object.keys(next).length ? next : undefined);
  };
  const bodyKind = "json" in v ? "json" : "body" in v ? "body" : "body_file" in v ? "body_file" : "none";
  const statuses: string[] = (Array.isArray(expect.status) ? expect.status : expect.status !== undefined ? [expect.status] : []).map(String);
  return (
    <>
      <Field label={tr("Method")} help={help("method")}>
        <Combo value={v.method} onChange={(x) => set("method", x ? x.toUpperCase() : undefined)} placeholder="GET"
          choices={["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"].map((m) => ({ value: m }))} />
      </Field>
      <Field label="URL" help={help("url")}>
        <Text keys mono grow="wrap" value={v.url} onChange={(x) => set("url", x)} placeholder="{{ component.vars.api }}/status" />
      </Field>
      <Field label={tr("Headers")} help={help("headers")}><KeyValues keys value={v.headers} onChange={(x) => set("headers", x)} /></Field>
      <Field label={tr("Query parameters")} help={help("params")}><KeyValues keys value={v.params} onChange={(x) => set("params", x)} /></Field>
      <Field label={tr("Body")} help={help("json")}>
        <Choices value={bodyKind} onChange={(k) => {
          if (!k || k === bodyKind) return;
          const { json: _j, body: _b, body_file: _f, ...rest } = v;
          onChange(k === "json" ? { ...rest, json: {} } : k === "body" ? { ...rest, body: "" } : k === "body_file" ? { ...rest, body_file: "" } : rest);
        }} choices={[{ value: "none", label: "none" }, { value: "json", label: "JSON" }, { value: "body", label: tr("raw text") }, { value: "body_file", label: tr("file path") }]} />
      </Field>
      {bodyKind === "json" && <Field label={tr("JSON body")} help={help("json")} wide><JsonField value={v.json} onChange={(x) => onChange({ ...v, json: x ?? {} })} placeholder='{"mode": "run"}' /></Field>}
      {bodyKind === "body" && <Field label={tr("Raw body")} help={help("body")} wide><Text keys mono multiline value={v.body} onChange={(x) => onChange({ ...v, body: x })} /></Field>}
      {bodyKind === "body_file" && <Field label={tr("File to send")} help={help("body_file")} wide><Text keys mono value={v.body_file} onChange={(x) => onChange({ ...v, body_file: x })} placeholder="{{ component.input_dir }}/payload.bin" /></Field>}
      <Field label={tr("Extract (jq)")} help={help("extract")}>
        <Text keys mono grow="lines" value={v.extract} onChange={(x) => set("extract", x)} placeholder=".jobs[0].state" />
      </Field>
      <Section title={tr("Expected answer")} help={help("expect")}>
        <div className="inline-fields">
          <Field label={tr("Status")} help={help("expect")}>
            <Tags value={statuses} onChange={(l) => setExpect("status", l.length === 1 ? Number(l[0]) : l.map(Number).filter((n) => !Number.isNaN(n)))} placeholder={tr("below 400")} />
          </Field>
          <Field name="expect.regex" label={tr("Body matches")} help={tr("A regular expression the body (or the extracted part) must match.")}><Text mono value={expect.regex} onChange={(x) => setExpect("regex", x)} /></Field>
        </div>
        <Field name="expect.json" label={tr("JSON contains")} help={tr("Values the JSON answer (or the extracted part) must contain; other fields are ignored.")} wide>
          <JsonField value={expect.json} onChange={(x) => setExpect("json", x)} placeholder='{"state": "started"}' />
        </Field>
      </Section>
      <div className="inline-fields">
        <Field label={tr("Request timeout")} help={help("timeout")}><Text keys value={v.timeout} onChange={(x) => set("timeout", x)} placeholder="30s" /></Field>
        <Field label="TLS" help={help("verify")}><Toggle value={v.verify === false} onChange={(x) => set("verify", x ? false : undefined)} label={tr("accept a self-signed certificate")} /></Field>
        {withSave && <Field label={tr("Save the answer as")} help={help("save")}><Text mono value={v.save} onChange={(x) => set("save", x)} placeholder="answer.json" /></Field>}
      </div>
    </>
  );
}

const WAIT_KINDS: Choice[] = [
  { value: "state", description: tr("the monitored state of the component") },
  { value: "log", description: tr("a line in a log file on the component") },
  { value: "tcp", description: tr("a TCP port accepting connections") },
  { value: "http", description: tr("an HTTP answer") },
  { value: "file", description: tr("a file that exists on the component") },
  { value: "cmd", description: tr("a command exiting with 0") },
];

export function WaitForEditor({ value, onChange, withSlot, slots }: {
  value: any; onChange: (v: any) => void; withSlot?: boolean; slots?: Choice[];
}) {
  const { ctx, schemas } = useSession();
  const v = value || {};
  const kinds = [...WAIT_KINDS, ...(ctx.ready_checks || []).map((r: string) => ({ value: r, description: tr("plugin ready check") }))];
  const kind = Object.keys(v).find((k) => !["timeout", "interval", "component"].includes(k)) || "";
  const waitHelp = (k: string) => helpText(schemas.library, [...CMD_PATH, "wait_for", k]);
  const setKind = (k: string | null) => {
    const next: any = { ...v };
    if (kind) delete next[kind];
    if (k) next[k] = k === "state" ? "running" : k === "log" ? { file: "{{ component.output_dir }}/app.log", regex: "READY" } : k === "http" ? { url: "http://{{ component.host }}:8080/health" } : k === "tcp" ? "{{ component.host }}:8080" : "";
    onChange(next);
  };
  const set = (k: string, x: any) => {
    const next = { ...v, [k]: x };
    if (x === "" || x === undefined) delete next[k];
    onChange(next);
  };
  const val = v[kind];
  return (
    <div className="sub-form">
      <Field label={tr("Wait for")} help={helpText(schemas.library, [...CMD_PATH, "wait_for"])}>
        <Choices value={kind} onChange={setKind} choices={kinds} />
      </Field>
      {kind === "state" && (
        <Field label={tr("State")} help={waitHelp("state")}>
          <Tags value={Array.isArray(val) ? val : val ? [val] : []} onChange={(l) => set("state", l.length === 1 ? l[0] : l)}
            choices={["running", "idle", "configured", "broken", "offline", "unknown"].map((s) => ({ value: s }))} />
        </Field>
      )}
      {kind === "log" && (
        <>
          <Field name="log.file" label={tr("Log file")} help={tr("Path of the log file on the component (templates allowed).")}><Text keys mono value={val?.file} onChange={(x) => set("log", { ...val, file: x })} /></Field>
          <Field name="log.regex" label={tr("Line matching")} help={tr("Regular expression (grep -E) a line must match.")}><Text keys mono value={val?.regex} onChange={(x) => set("log", { ...val, regex: x })} /></Field>
        </>
      )}
      {kind === "http" && (
        <HttpEditor value={val} onChange={(x) => set("http", x)} help={(f) => helpText(schemas.library, [...CMD_PATH, "wait_for", "http", ...(f ? [f] : [])]) || waitHelp("http")} />
      )}
      {(kind === "tcp" || kind === "file" || kind === "cmd") && (
        <Field label={kind === "tcp" ? "host:port" : kind === "file" ? tr("Path") : tr("Command")} help={waitHelp(kind)}>
          <Text mono value={typeof val === "object" ? JSON.stringify(val) : val} onChange={(x) => set(kind, x)} />
        </Field>
      )}
      {kind && !WAIT_KINDS.some((k) => k.value === kind) && (
        <Field label={tr("Value")} help={tr("Given to the plugin ready check as is.")}><Text mono value={typeof val === "object" ? JSON.stringify(val) : val} onChange={(x) => set(kind, x)} /></Field>
      )}
      <div className="inline-fields">
        <Field name="timeout" label={tr("Timeout")} help={tr("Then the step is `error` (default 60 s).")}><Text keys value={v.timeout} onChange={(x) => set("timeout", x)} placeholder="60s" /></Field>
        <Field name="interval" label={tr("Interval")} help={tr("Time between checks (default 0.5 s).")}><Text value={v.interval} onChange={(x) => set("interval", x)} placeholder="0.5s" /></Field>
      </div>
      {withSlot && (
        <Field name="slot" label={tr("Slot checked")} help={tr("The slot the check is about, when the step has no slot.")}>
          <Combo value={v.slot} onChange={(x) => set("slot", x)} choices={slots || []} />
        </Field>
      )}
    </div>
  );
}

const KINDS: Choice[] = [
  { value: "run", label: tr("shell command"), description: tr("Run a command on the component (or start it, detached).") },
  { value: "python", label: tr("Python script"), description: tr("A script or inline code, with the run's keys; an exception is an error.") },
  { value: "http", label: tr("REST API"), description: tr("An HTTP request: URL, method, headers, body, the expected answer.") },
  { value: "wait_for", label: tr("wait for"), description: tr("Wait until a check passes: state, log line, port, URL…") },
  { value: "signal", label: "signal", description: tr("Signal the processes the run started (TERM, then KILL).") },
  { value: "builtin", label: "built-in", description: tr("deploy, collect or kill, as linux_system does them.") },
];

/** The default values a command implementation gives the parameters its role declares (`params:`), each a
 * template rendered at run time; empty: the one it inherits, or none (every step then gives it). */
function ParamDefaults({ declared, value, inherited, onChange }: {
  declared: Record<string, string>; value: any; inherited?: Record<string, any>; onChange: (v: any) => void;
}) {
  const own: Record<string, any> = value && typeof value === "object" ? value : {};
  const names = [...new Set([...Object.keys(declared), ...Object.keys(own)])];
  if (!names.length) return null;
  const set = (n: string, x: string) => {
    const next = { ...own, [n]: x };
    if (x === "" || x === undefined) delete next[n];
    onChange(Object.keys(next).length ? next : undefined);
  };
  return (
    <Field label={tr("Parameter defaults")} wide
      help={tr("The default value of each parameter the role declares for this command.\n\n- A pipeline step sets them with `with:`.\n- The command reads them as `{{ params.<name> }}`.\n- Templates, rendered at run time with the step's keys.\n- Empty: no default, every step that runs it gives the value.")}>
      <table className="grid compact">
        <tbody>
          {names.map((n) => (
            <tr key={n}>
              <td><code>{trx("params.{0}", n)}</code></td>
              <td><Text keys mono value={own[n] === undefined ? "" : String(own[n])} onChange={(x) => set(n, x)}
                placeholder={inherited?.[n] !== undefined ? tr("inherited: {0}", inherited[n]) : tr("no default: each step gives it")} /></td>
              <td className={classes("small", n in declared ? "muted" : "error-text")}>{n in declared ? declared[n] : tr("not declared by the role")}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </Field>
  );
}

export function CommandEditor({ name, spec, onChange, noVia, params, inheritedDefaults }: {
  name: string; spec: any; onChange: (v: any) => void; noVia?: boolean;
  /** the parameters its role declares (name -> what it is for), and the defaults it inherits */
  params?: Record<string, string>; inheritedDefaults?: Record<string, any>;
}) {
  const help = useCommandHelp();
  const { ctx, schemas } = useSession();
  const kinds = [...KINDS, ...(ctx.step_types || []).map((s: string) => ({ value: s, label: s, description: tr("plugin step type") }))];
  const kind = commandKind(spec);
  const s = spec && typeof spec === "object" ? spec : {};
  const set = (k: string, x: any) => {
    const next = { ...s, [k]: x };
    if (x === "" || x === undefined || x === false) delete next[k];
    onChange(next);
  };
  const setKind = (k: string | null) => {
    if (!k || k === kind) return;
    const keep: any = {};
    if (s.timeout) keep.timeout = s.timeout;
    if (s.comments) keep.comments = s.comments;
    onChange({
      ...keep,
      ...(k === "run" ? { run: "" } : k === "python" ? { python: { script: "{{ component.input_dir }}/check.py" } } : k === "wait_for" ? { wait_for: { log: { file: "{{ component.output_dir }}/app.log", regex: "READY" }, timeout: "30s" } }
        : k === "http" ? { http: { url: "http://{{ component.host }}:8080/api/status" } }
        : k === "signal" ? { signal: "TERM", timeout: "10s" } : k === "builtin" ? { builtin: WELL_KNOWN.includes(name) && ["deploy", "collect", "kill"].includes(name) ? name : "deploy" } : { [k]: {} }),
    });
  };
  return (
    <div className="sub-form">
      <Field label={tr("Does")} help={help("run")?.split("\n\n")[0]}>
        <Choices value={kind} onChange={setKind} choices={kinds} />
      </Field>
      {kind === "run" && (
        <>
          <Field label={tr("Command")} help={help("run")} wide>
            <Text keys mono multiline shell value={s.run} onChange={(x) => set("run", x)} placeholder="sudo systemctl start my-app" />
          </Field>
          <div className="inline-fields">
            <Field label={tr("Detach")} help={help("detach")}><Toggle value={s.detach} onChange={(x) => set("detach", x)} label={tr("start and go on")} /></Field>
            <Field label={tr("Timeout")} help={help("timeout")}><Text keys value={s.timeout} onChange={(x) => set("timeout", x)} placeholder="none" /></Field>
          </div>
          {!noVia && (
            <Field label={tr("Run it through")} help={help("via")}
              hint={s.via ? <>{trx("runs on {0}; use {1} for this component, {2} for {3}", <code>{s.via}</code>, <code>{"{{ component.host }}"}</code>, <code>{"{{ via.host }}"}</code>, <code>{s.via}</code>)}</> : tr("empty: on the component itself")}>
              <Combo value={s.via} onChange={(x) => set("via", x)} choices={viaChoices(ctx)} placeholder="stage_server" mono />
            </Field>
          )}
          <ExpectEditor value={s.expect} onChange={(x) => set("expect", x)} />
        </>
      )}
      {kind === "python" && (
        <>
          <PythonEditor value={s.python} onChange={(x) => set("python", x)} uri={`inmemory:///command/${name}.py`}
            help={(f) => helpText(schemas.library, [...CMD_PATH, "python", ...(f ? [f] : [])])} />
          <div className="inline-fields">
            <Field label={tr("Detach")} help={help("detach")}><Toggle value={s.detach} onChange={(x) => set("detach", x)} label={tr("start and go on")} /></Field>
            <Field label={tr("Timeout")} help={help("timeout")}><Text keys value={s.timeout} onChange={(x) => set("timeout", x)} placeholder="none" /></Field>
          </div>
          <ExpectEditor value={s.expect} onChange={(x) => set("expect", x)} />
        </>
      )}
      {kind === "wait_for" && <WaitForEditor value={s.wait_for} onChange={(x) => set("wait_for", x)} />}
      {kind === "http" && (
        <>
          <HttpEditor value={s.http} onChange={(x) => set("http", x)} withSave help={(f) => helpText(schemas.library, [...CMD_PATH, "http", ...(f ? [f] : [])])} />
          {s.timeout !== undefined && s.timeout !== "" && (
            // a REST API call has one timeout in the form, the request's; one the command has too (written in
            // YAML) only applies when the request has none: shown so that it does not go unseen
            <p className="hint small">
              {trx("This command also has {0}, which applies only when the request timeout is empty.", <code>{trx("timeout: {0}", String(s.timeout))}</code>)}{" "}
              <button className="link" onClick={() => {
                const { timeout: t, ...rest } = s;
                const http = typeof s.http === "string" ? { url: s.http } : { ...(s.http || {}) };
                if (http.timeout === undefined || http.timeout === "") http.timeout = t;
                onChange({ ...rest, http });
              }}>{s.http?.timeout ? tr("Remove it") : tr("Make it the request timeout")}</button>
            </p>
          )}
          {!noVia && (
            <Field label={tr("Send it from")} help={help("via")} hint={s.via ? <>{trx("sent from {0} with curl", <code>{s.via}</code>)}</> : tr("empty: from the sequencer host")}>
              <Combo value={s.via} onChange={(x) => set("via", x)} choices={viaChoices(ctx)} placeholder="stage_server" mono />
            </Field>
          )}
        </>
      )}
      {kind === "signal" && (
        <div className="inline-fields">
          <Field label={tr("Signal")} help={help("signal")}><Combo value={s.signal} onChange={(x) => set("signal", x)} choices={["TERM", "INT", "HUP", "USR1", "KILL"].map((v) => ({ value: v }))} /></Field>
          <Field name="timeout" label={tr("Then KILL after")} help={tr("Grace period before KILL (default 10 s).")}><Text keys value={s.timeout} onChange={(x) => set("timeout", x)} placeholder="10s" /></Field>
        </div>
      )}
      {kind === "builtin" && (
        <Field label={tr("Built-in")} help={help("builtin")}>
          <Choices value={s.builtin} onChange={(x) => x && set("builtin", x)} choices={[
            { value: "deploy", description: tr("push the inputs to <remote_root>/<component>/input") },
            { value: "collect", description: tr("pull <remote_root>/<component>/output into the results") },
            { value: "kill", description: tr("kill every process tree the run started") },
          ]} />
        </Field>
      )}
      {!["run", "python", "http", "wait_for", "signal", "builtin"].includes(kind) && (
        <Field label={tr("Options")} help={tr("Given to the plugin step type (YAML / JSON).")}><Text mono multiline value={JSON.stringify(s[kind] ?? {})} onChange={(x) => {
          try {
            set(kind, JSON.parse(x));
          } catch {
            /* typing */
          }
        }} /></Field>
      )}
      <ParamDefaults declared={params || {}} value={s.params} inherited={inheritedDefaults} onChange={(x) => set("params", x)} />
      <CommentsField value={s.comments} onChange={(x) => set("comments", x)} help={help("comments")} />
    </div>
  );
}

/** Where a command can be copied or moved: the lab components that can be edited in the session (this one
 * included, to duplicate a command under another name), and what each already has. */
export interface CommandTransfer {
  self: string;
  targets: string[];
  /** the commands a target defines itself, and those it inherits (with the component each comes from) */
  commandsOf: (target: string) => { own: string[]; inherited: Record<string, string> };
  /** copies (or moves) the command `name` of this component to `target`, as `as` (replacing one of that name) */
  run: (mode: "copy" | "move", name: string, target: string, as: string) => void | Promise<void>;
}

function TransferDialog({ mode, name, transfer, onClose, onDone }: {
  mode: "copy" | "move"; name: string; transfer: CommandTransfer; onClose: () => void; onDone: (target: string, as: string) => void;
}) {
  const targets = transfer.targets.filter((t) => mode === "copy" || t !== transfer.self);
  const [target, setTarget] = useState(mode === "copy" && targets.length === 1 ? targets[0] : "");
  const has = target ? transfer.commandsOf(target) : { own: [], inherited: {} };
  const self = target === transfer.self;
  const [as, setAs] = useState<string | null>(null);
  // the name proposed: the same one when the target does not define it, else a free one
  const proposed = !target ? name : self || has.own.includes(name) ? freeName(name, self ? [...has.own, name] : has.own) : name;
  const newName = (as ?? proposed).trim();
  const replaces = !!target && has.own.includes(newName);
  const overrides = target && !replaces ? has.inherited[newName] : undefined;
  const [busy, setBusy] = useState(false);
  const invalid = !target || !targets.includes(target) || !newName || (self && newName === name) || !/^[A-Za-z0-9_.-]+$/.test(newName);
  const go = async () => {
    setBusy(true);
    try {
      await transfer.run(mode, name, target, newName);
      onDone(target, newName);
    } finally {
      setBusy(false);
    }
  };
  const verb = mode === "copy" ? tr("Copy") : tr("Move");
  return (
    <Dialog title={tr("{0} the command {1}", verb, name)} onClose={onClose} footer={<>
      <button onClick={onClose}>{tr("Cancel")}</button>
      <button className={replaces ? "danger" : "primary"} disabled={invalid || busy} onClick={go}>
        {replaces ? tr("Replace {0} in {1}", newName, self ? "this component" : target) : tr("{0} to {1}", verb, self ? "this component" : target || "…")}
      </button>
    </>}>
      <Field name="target" label={tr("To the component")} help={mode === "copy" ? tr("Another lab component, or this one to duplicate the command under another name.") : tr("Another lab component: the command leaves this one.")}>
        <Combo strict value={target} onChange={(v) => { setTarget(v); setAs(null); }} autoFocus
          choices={targets.map((t) => ({ value: t, description: t === transfer.self ? tr("this component (a duplicate, under another name)") : undefined }))} />
      </Field>
      <Field name="name" label={tr("As the command")} help={tr("Its name in the target component.")}
        hint={!target ? null : self && newName === name ? <span className="error-text">{trx("another name than {0}, in the same component", name)}</span>
          : replaces ? <><span className="warning-text">{trx("{0} already has {1}: it is replaced", self ? tr("this component") : target, newName)}</span>
            {" · "}<button type="button" className="link" onClick={() => setAs(freeName(newName, self ? [...has.own, name] : has.own))}>{tr("keep both")}</button></>
          : overrides ? <>{trx("overrides the {0} inherited from {1}", newName, overrides)}</>
          : newName !== name ? (has.own.includes(name)
            ? <>{trx("{0} already has {1}: renamed{2}", self ? tr("this component") : target, name, !self && <>{" · "}<button type="button" className="link" onClick={() => setAs(name)}>{tr("replace it instead")}</button></>)}</>
            : null) : null}>
        <Text mono value={as ?? proposed} onChange={(v) => setAs(v)} />
      </Field>
    </Dialog>
  );
}

/** Commands by name: inherited ones (read-only, can be overridden) and own ones (editable). With required (the
 * commands a role lists, with what each does), those implemented nowhere are shown as missing. With transfer,
 * an own command can be copied or moved to another component (or copied to this one under another name). */
export function CommandsEditor({ value, onChange, inherited, required, title, help, transfer, ownOnly, empty, focus }: {
  value: Record<string, any> | null | undefined; onChange: (v: Record<string, any>) => void;
  inherited?: Record<string, { spec: any; from: string }>; required?: Record<string, { description?: string; from?: string; params?: Record<string, string> }>;
  title?: string; help?: string; transfer?: CommandTransfer;
  /** only the own commands: the inherited ones are shown (and overridden) elsewhere */
  ownOnly?: boolean; empty?: ReactNode;
  /** a command to open and scroll to (asked by a link, as the Run page's "Edit the command" of a failed step) */
  focus?: { name: string } | null;
}) {
  const { schemas } = useSession();
  const own = value || {};
  const [openName, setOpenName] = useState<string | null>(null);
  const [moving, setMoving] = useState<{ mode: "copy" | "move"; name: string } | null>(null);
  const [adding, setAdding] = useState("");
  const table = useRef<HTMLTableElement>(null);
  useEffect(() => {
    if (!focus) return;
    setOpenName(focus.name);
    // once open, its row is brought into view (the form may be long: a host's resolved commands come first)
    requestAnimationFrame(() => table.current?.querySelector(`tr[data-command="${CSS.escape(focus.name)}"]`)
      ?.scrollIntoView({ block: "start", behavior: "smooth" }));
  }, [focus]);
  // a command added from elsewhere (an Override button of the resolved commands) opens for editing
  const ownKeys = Object.keys(own);
  const known = useRef<string[] | null>(null);
  useEffect(() => {
    const added = known.current ? ownKeys.filter((k) => !known.current!.includes(k)) : [];
    if (added.length === 1) setOpenName(added[0]);
    known.current = ownKeys;
  }, [ownKeys.join("\n")]);
  const names = ownOnly ? ownKeys
    : [...new Set([...Object.keys(required || {}), ...Object.keys(inherited || {}), ...ownKeys])];
  const set = (name: string, spec: any) => onChange({ ...own, [name]: spec });
  const remove = (name: string) => {
    const next = clone(own);
    delete next[name];
    onChange(next);
  };
  const add = (name: string) => {
    const n = name.trim();
    if (!n) return;
    set(n, inherited?.[n] ? clone(inherited[n].spec) : n === "stop" ? { signal: "TERM", timeout: "10s" } : n === "ready" ? { wait_for: { log: { file: "{{ component.output_dir }}/app.log", regex: "READY" }, timeout: "30s" } } : { run: "" });
    setOpenName(n);
    setAdding("");
  };
  const wellKnown = nameChoices(schemas, Object.keys(own));
  return (
    <Section title={title || tr("Commands")} help={help}>
      {names.length === 0 && empty && <p className="muted small">{empty}</p>}
      <table className="grid compact commands" ref={table}>
        <tbody>
          {names.map((name) => {
            const mine = name in own;
            const from = inherited?.[name];
            const role = required?.[name];
            if (!mine && !from)
              return (
                <tr key={name} data-command={name} className="missing" title={role?.description}>
                  <td><code>{name}</code></td>
                  <td className="error-text small">{trx("not implemented{0}", role?.description ? `: ${role.description}` : "")}</td>
                  <td className="muted small">{role?.from ? <>{trx("listed by role {0}", <ItemLink kind="role" name={role.from} />)}</> : ""}</td>
                  <td><button className="small" onClick={() => add(name)}>{tr("Implement")}</button></td>
                </tr>
              );
            return [
              <tr key={name} data-command={name} className={classes("clickable", !mine && "inherited", openName === name && "selected open")} onClick={() => setOpenName(openName === name ? null : name)}
                  title={openName === name ? tr("Click to close its details") : mine ? tr("Click to edit it") : tr("Click to see it")}>
                <td><span className="disclosure" aria-hidden="true">{openName === name ? "▾" : "▸"}</span><code>{name}</code>
                  {String((mine ? own[name] : from?.spec)?.comments ?? "").trim() && <span className="comments-mark" title={String((mine ? own[name] : from?.spec).comments)}>💬</span>}</td>
                <td className="mono small">{summary(mine ? own[name] : from?.spec)}</td>
                <td className="muted small command-origin">{mine
                  ? (from ? <>{trx("overrides {0}", <OriginLink name={from.from} command={name} />)}</> : role?.from ? <>{trx("for role {0}", <ItemLink kind="role" name={role.from} />)}</> : tr("defined here"))
                  : <>{trx("from {0}", <OriginLink name={from!.from} command={name} />)}</>}
                  {required && !role && <span className="warning-text">{" "}{tr("· not in the role")}</span>}</td>
                <td>
                  {mine ? <span className="row-actions">
                    {transfer && <>
                      <button className="small" title={tr("Copy it to another component, or to this one under another name")} onClick={(e) => {
                        e.stopPropagation();
                        setMoving({ mode: "copy", name });
                      }}>{tr("Copy")}</button>
                      <button className="small" title={tr("Move it to another component")} disabled={transfer.targets.every((t) => t === transfer.self)} onClick={(e) => {
                        e.stopPropagation();
                        setMoving({ mode: "move", name });
                      }}>{tr("Move")}</button>
                    </>}
                    <button className="small" onClick={(e) => {
                      e.stopPropagation();
                      remove(name);
                    }}>{from ? tr("Use the inherited one") : tr("Remove")}</button>
                  </span>
                    : <button className="small" onClick={(e) => {
                      e.stopPropagation();
                      add(name);
                    }}>{tr("Override")}</button>}
                </td>
              </tr>,
              openName === name && mine && (
                <tr key={name + ":edit"} className="editing"><td colSpan={4}>
                  <CommandEditor name={name} spec={own[name]} onChange={(s) => set(name, s)} params={role?.params} inheritedDefaults={from?.spec?.params} />
                </td></tr>
              ),
              openName === name && !mine && from && (
                <tr key={name + ":view"} className="editing"><td colSpan={4}><CommentsNote text={from.spec?.comments} /><pre className="mono small">{JSON.stringify({ ...from.spec, comments: undefined }, null, 1)}</pre><Markdown text={wellKnown.find((w) => w.value === name)?.description} /></td></tr>
              ),
            ];
          })}
        </tbody>
      </table>
      <div className="add-row">
        <Combo value={adding} onChange={setAdding} choices={wellKnown} placeholder={tr("add a command: start, stop, ready…")} onPick={add} />
        {adding && <button className="small" onClick={() => add(adding)}>{tr("Add")}</button>}
      </div>
      {moving && transfer && <TransferDialog mode={moving.mode} name={moving.name} transfer={transfer} onClose={() => setMoving(null)}
        onDone={(target, as) => {
          if (target === transfer.self) setOpenName(as);
          else if (moving.mode === "move" && openName === moving.name) setOpenName(null);
          setMoving(null);
        }} />}
    </Section>
  );
}
