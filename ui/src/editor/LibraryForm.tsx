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

// Lab library form (sequencer README, section 7): the roles of a file (abstract: the commands each offers, with
// what each does) and its components (concrete: how they implement commands, status probe, self-test, transport).
import { useState, useEffect } from "react";
import { Choices, Combo, Dialog, Field, helpText, IdText, Section, Tags, Text, Toggle } from "../fields";
import { get, post, put } from "../api";
import { Named } from "../kinds";
import { attempt, classes, freeName, labIdInput, labIdProblem, Markdown, notify } from "../util";
import { CommandEditor, CommandsEditor, CommentsField, CommentsNote, HttpEditor, summary, WELL_KNOWN, type CommandTransfer } from "./commands";
import { ItemLink, ItemLinks, OriginLink, useItemRequest, type CommandRequest } from "./links";
import { clone, componentChoices, labRoleChoices, viaChoices, transportChoices, useSession, type Doc } from "./state";
import { FormSplit } from "./panels";
import { tr, trx } from "../i18n";

const TP = ["component_classes", "_"];
const RP = ["roles", "_"];
type Kind = "role" | "component";
const SECTION: Record<Kind, string> = { role: "roles", component: "component_classes" };

const STARTERS: { id: string; label: string; description: string; body: (base: string) => any }[] = [
  {
    id: "service", label: tr("Linux computer with a service"), description: tr("Reached over SSH; start and stop a systemd service; state from systemctl."),
    body: () => ({
      extends: "linux_system", description: "",
      commands: {
        start: { run: "sudo systemctl start my-service", timeout: "30s" }, stop: { run: "sudo systemctl stop my-service", timeout: "30s" },
        ready: { wait_for: { log: { file: "{{ component.output_dir }}/app.log", regex: "READY" }, timeout: "30s" } },
      },
      status: { probe: { run: "systemctl is-active my-service" }, states: { running: { regex: "^active" }, broken: { regex: "^failed" }, idle: { regex: "^inactive" } } },
    }),
  },
  {
    id: "process", label: tr("Process started by the sequencer"), description: tr("The application runs from the deployed inputs, stopped by a signal: emulated components, simulations."),
    body: () => ({
      extends: "linux_system", description: "",
      commands: {
        start: { run: "cd {{ component.input_dir }} && exec ./app --out {{ component.output_dir }}", detach: true },
        stop: { signal: "TERM", timeout: "10s" },
        ready: { wait_for: { log: { file: "{{ component.output_dir }}/app.log", regex: "READY" }, timeout: "30s" } },
      },
    }),
  },
  {
    id: "monitored", label: tr("Monitored only"), description: tr("Not a Linux system the sequencer drives: a switch, an instrument. Only its state is probed (ping)."),
    body: () => ({
      extends: "component", transport: "local", description: "",
      status: { probe: { run: "ping -c 1 -W 1 {{ component.host }}" }, states: { running: { exit: 0 }, offline: { exit: "nonzero" } } },
    }),
  },
  { id: "derived", label: tr("Variant of an existing class"), description: tr("Extends a class of the library and redefines only what differs."), body: (base) => ({ extends: base, description: "" }) },
];

export function LibraryForm({ doc, api }: { doc: Doc; api: { setData: (d: any) => void; flush?: () => Promise<void> } }) {
  const session = useSession();
  const { ctx } = session;
  const data = doc.data || {};
  const roles: Record<string, any> = data.roles || {};
  const components: Record<string, any> = data.component_classes || {};
  const first: { kind: Kind; name: string } | null = Object.keys(roles).length ? { kind: "role", name: Object.keys(roles)[0] }
    : Object.keys(components).length ? { kind: "component", name: Object.keys(components)[0] } : null;
  const [sel, setSel] = useState<{ kind: Kind; name: string } | null>(first);
  const [creating, setCreating] = useState<Kind | null>(null);
  const [focusCommand, setFocusCommand] = useState<CommandRequest>(null);
  useItemRequest(doc.path, (kind, name, command) => {
    if ((kind === "role" && name in roles) || (kind === "component" && name in components)) {
      setSel({ kind, name });
      setFocusCommand(command);
    }
  });
  const known = (kind: Kind): Record<string, any> => (kind === "role" ? ctx.lab.roles : ctx.lab.library) || {};
  const setItem = (kind: Kind, name: string, value: any) => {
    const draft = clone(data);
    const section = SECTION[kind];
    draft[section] ||= {};
    if (value === undefined) delete draft[section][name];
    else draft[section][name] = value;
    if (!Object.keys(draft[section]).length && Object.keys(draft).length > 1) delete draft[section];
    api.setData(draft);
  };
  // a rename follows everywhere in the session: what extends it in this file, then the other library files
  // and the inventories reading the library (on the server); the helpers' lists are reloaded after
  const rename = async (kind: Kind, from: string, to: string) => {
    const section = SECTION[kind];
    if (!to || to === from || to in (data[section] || {})) return;
    const draft = clone(data);
    draft[section] = Object.fromEntries(Object.entries<any>(draft[section]).map(([k, v]) => [k === from ? to : k, v?.extends === from ? { ...v, extends: to } : v]));
    api.setData(draft);
    setSel({ kind, name: to });
    await api.flush?.();
    const result = await attempt(() => post(`edit/sessions/${session.sid}/rename_references`, { kind, from, to, skip: doc.path }));
    if (result?.changed?.length) notify(tr("'{0}' is now '{1}' in {2} too", from, to, result.changed.join(", ")), "info");
    await session.refreshFiles();
    await session.refreshContext();
  };
  const remove = (kind: Kind, name: string) => {
    const users = known(kind)[name]?.used_by || [];
    if (!window.confirm(tr("Delete {0} {1}?{2}", kind, name, users.length ? ` ${kind === "role" ? "It is the role of" : "It is extended by"} ${users.join(", ")}.` : ""))) return;
    setItem(kind, name, undefined);
    setSel(null);
  };
  // copying or moving a command: to a component of this file (one edit, undone at once), or of another library
  // file of the session (written there, then removed from here for a move)
  const fileOf = (target: string): string | null => {
    if (target in components) return doc.path;
    const source = ctx.lab.library?.[target]?.source;
    return session.files.some((f) => f.path === source && f.kind === "library") ? source : null;
  };
  const commandTransfer = (self: string): CommandTransfer => ({
    self,
    targets: [...new Set([...Object.keys(components), ...Object.keys(ctx.lab.library || {})])].filter((t) => fileOf(t)),
    commandsOf: (target) => {
      const described = ctx.lab.library?.[target];
      const own = Object.keys((target in components ? components[target]?.commands : null) || {});
      const inherited: Record<string, string> = {};
      for (const [c, i] of Object.entries<any>(described?.commands || {})) if (i.from !== target) inherited[c] = i.from;
      return { own: target in components ? own : described?.own_commands || [], inherited };
    },
    run: async (mode, name, target, as) => {
      const spec = clone(components[self]?.commands?.[name]);
      const file = fileOf(target);
      if (spec === undefined || !file) return;
      const draft = clone(data);
      if (mode === "move") {
        delete draft.component_classes[self].commands[name];
        if (!Object.keys(draft.component_classes[self].commands).length) delete draft.component_classes[self].commands;
      }
      if (file === doc.path) {
        const t = ((draft.component_classes ||= {})[target] ||= {});
        t.commands = { ...(t.commands || {}), [as]: spec };
        api.setData(draft);
        if (target !== self) notify(tr("{0} {1} to {2}{3}", mode === "copy" ? "Copied" : "Moved", name, target, as !== name ? ` as ${as}` : ""), "info");
        return;
      }
      await api.flush?.();
      const done = await attempt(async () => {
        const { version } = await get(`edit/sessions/${session.sid}/files/${file}`);
        return put(`edit/sessions/${session.sid}/files/${file}`, { data: spec, at: ["component_classes", target, "commands", as], base: version });
      });
      if (!done) return;
      if (mode === "move") api.setData(draft);
      notify(tr("{0} {1} to {2}{3} ({4})", mode === "copy" ? "Copied" : "Moved", name, target, as !== name ? ` as ${as}` : "", file), "info");
      await session.refreshFiles();
      await session.refreshContext();
    },
  });
  const item = sel ? (sel.kind === "role" ? roles : components)[sel.name] : undefined;
  return (
    <FormSplit label={tr("Roles and classes")} nav={<>
        <div className="nav-title">{tr("Roles")}{" "}<button className="small" onClick={() => setCreating("role")}>{tr("+ Role")}</button></div>
        {Object.entries(roles).map(([name, r]) => {
          const described = ctx.lab.roles?.[name];
          const commands = Object.keys(described?.commands || r?.commands || {});
          return (
            <div key={name} className={classes("nav-item nav-card", sel?.kind === "role" && sel.name === name && "selected")} onClick={() => setSel({ kind: "role", name })}>
              <div className="nav-card-head"><Named kind="role" name={name} className="nav-card-name" />
                {r?.extends && <span className="muted small">{trx("extends {0}", <Named kind="role" name={r.extends} />)}</span>}</div>
              {r?.description && <div className="nav-card-text small">{String(r.description)}</div>}
              <div className="nav-card-meta small muted">
                <span>{commands.length}{" "}{tr("command")}{commands.length === 1 ? "" : "s"}</span>
                {described?.used_by?.length ? <span>{trx("role of {0}", <ItemLinks kind="host" names={described.used_by} />)}</span> : null}
              </div>
            </div>
          );
        })}
        <div className="nav-title">{tr("Classes")}{" "}<button className="small" onClick={() => setCreating("component")}>{tr("+ Class")}</button></div>
        {Object.entries(components).map(([name, c]) => {
          const described = ctx.lab.library?.[name];
          return (
            <div key={name} className={classes("nav-item nav-card", sel?.kind === "component" && sel.name === name && "selected")} onClick={() => setSel({ kind: "component", name })}>
              <div className="nav-card-head"><Named kind="component_class" name={name} className="nav-card-name" />
                {c?.extends && <span className="muted small">{trx("extends {0}", <Named kind={ctx.lab.library?.[c.extends] ? "component_class" : "component"} name={c.extends} />)}</span>}</div>
              {c?.description && <div className="nav-card-text small">{String(c.description)}</div>}
              <div className="nav-card-meta small muted">
                {described?.roles?.length ? <span>{trx("roles {0}", <ItemLinks kind="role" names={described.roles} />)}</span> : <span>{tr("no role: a base")}</span>}
                {described?.used_by?.length ? <span>{trx("extended by {0}", <ItemLinks kind="host" names={described.used_by} />)}</span> : null}
              </div>
            </div>
          );
        })}
        <div className="nav-hint">
          <Markdown text={tr("Roles are abstract: the commands a lab component offers, with what each does. Classes (component classes) are concrete: the roles they support, and how they implement their commands. The lab components of the inventory extend a class (`tsq_extends`) and have its role, or pick one of its roles (`tsq_role`).\n\nEvery role: ") + Object.keys(ctx.lab.roles || {}).map((t) => `\`${t}\``).join(", ") + tr("\n\nEvery class: ") + Object.keys(ctx.lab.library || {}).map((t) => `\`${t}\``).join(", ")} />
        </div>
      </>}>
      <div className="form-main">
        {sel && item !== undefined ? (sel.kind === "role"
          ? <RoleForm key={"r:" + sel.name} name={sel.name} value={item} onChange={(v) => setItem("role", sel.name, v)} onRename={(to) => rename("role", sel.name, to)} onDelete={() => remove("role", sel.name)} />
          : <ComponentForm key={"c:" + sel.name} name={sel.name} value={item} onChange={(v) => setItem("component", sel.name, v)} onRename={(to) => rename("component", sel.name, to)} onDelete={() => remove("component", sel.name)} transfer={commandTransfer(sel.name)} focusCommand={focusCommand} />)
          : <p className="muted">{tr("Pick a role or a class, or add one.")}</p>}
      </div>
      {creating === "component" && <NewComponent taken={[...new Set([...Object.keys(known("component")), ...Object.keys(components)])]} onClose={() => setCreating(null)} onCreate={(name, body) => {
        setItem("component", name, body);
        setSel({ kind: "component", name });
        setCreating(null);
      }} />}
      {creating === "role" && <NewRole taken={[...new Set([...Object.keys(known("role")), ...Object.keys(roles)])]} onClose={() => setCreating(null)} onCreate={(name, body) => {
        setItem("role", name, body);
        setSel({ kind: "role", name });
        setCreating(null);
      }} />}
    </FormSplit>
  );
}

function NewRole({ taken, onClose, onCreate }: { taken: string[]; onClose: () => void; onCreate: (name: string, body: any) => void }) {
  const { ctx } = useSession();
  const [base, setBase] = useState("linux_system");
  const [name, setName] = useState(freeName("my_role", taken));
  return (
    <Dialog title={tr("New lab role")} onClose={onClose} footer={<button className="primary" disabled={!name || taken.includes(name)} onClick={() => onCreate(name, { extends: base, description: "", commands: {} })}>{tr("Create")}</button>}>
      <Field name="extends" label={tr("Extends")} help={tr("Its commands are offered too: `linux_system` (deploy, collect, kill) for anything reachable over SSH, `component` (no command) otherwise, or another role.")}>
        <Combo value={base} onChange={setBase} choices={labRoleChoices(ctx)} strict />
      </Field>
      <Field label={tr("Name")} help={tr("What components with this role are for (`tsq_role: pilot`): datapacks bind their logical components by role.")} error={labIdProblem(name, taken)}>
        <Text value={name} onChange={(v) => setName(labIdInput(v))} />
      </Field>
    </Dialog>
  );
}

function NewComponent({ taken, onClose, onCreate }: { taken: string[]; onClose: () => void; onCreate: (name: string, body: any) => void }) {
  const { ctx } = useSession();
  const [starter, setStarter] = useState("service");
  const [base, setBase] = useState("linux_system");
  const [name, setName] = useState(freeName("my_component", taken));
  const s = STARTERS.find((x) => x.id === starter)!;
  return (
    <Dialog title={tr("New component class")} onClose={onClose} footer={<button className="primary" disabled={!name || taken.includes(name)} onClick={() => onCreate(name, s.body(base))}>{tr("Create")}</button>}>
      <Field label={tr("Start from")}><Choices value={starter} onChange={(v) => v && setStarter(v)} choices={STARTERS.map((x) => ({ value: x.id, label: x.label, description: x.description }))} /></Field>
      {starter === "derived" && <Field label={tr("Class to extend")}><Combo value={base} onChange={setBase} choices={componentChoices(ctx)} strict /></Field>}
      <Field label={tr("Name")} help={tr("The kind of hardware or software (`rpi5`, `arduino_unoq`): inventory hosts extend it (`tsq_extends`).")} error={labIdProblem(name, taken)}>
        <Text value={name} onChange={(v) => setName(labIdInput(v))} />
      </Field>
    </Dialog>
  );
}

function useNameEdit(name: string, taken: string[], onRename: (to: string) => void) {
  const [newName, setNewName] = useState(name);
  useEffect(() => setNewName(name), [name]);         // another one picked, or created
  const invalid = newName !== name && !!labIdProblem(newName, taken);
  return (
    <input className={classes("inline-name", invalid && "invalid")} value={newName} onChange={(e) => setNewName(labIdInput(e.target.value))}
      onBlur={() => (newName === name || labIdProblem(newName, taken) ? setNewName(name) : onRename(newName))} key={name} />
  );
}

function RoleForm({ name, value, onChange, onRename, onDelete }: { name: string; value: any; onChange: (v: any) => void; onRename: (to: string) => void; onDelete: () => void }) {
  const { ctx, schemas } = useSession();
  const help = (path: string[]) => helpText(schemas.library, [...RP, ...path]);
  const r = value || {};
  const set = (k: string, v: any) => {
    const next = { ...r, [k]: v };
    if (v === undefined || v === "") delete next[k];
    onChange(next);
  };
  const own: Record<string, any> = Array.isArray(r.commands) ? Object.fromEntries(r.commands.map((c: string) => [c, ""])) : r.commands || {};
  const setCommands = (c: Record<string, any>) => set("commands", Object.keys(c).length ? c : undefined);
  const parent = r.extends ? ctx.lab.roles?.[r.extends] : null;
  const inherited: Record<string, any> = parent?.commands || {};
  const [adding, setAdding] = useState("");
  const add = (n: string) => {
    const c = n.trim();
    if (!c || c in own) return;
    setCommands({ ...own, [c]: "" });
    setAdding("");
  };
  const described = ctx.lab.roles?.[name];
  const nameInput = useNameEdit(name, Object.keys(ctx.lab.roles || {}), onRename);
  return (
    <div>
      <div className="form-title">
        <h3>{trx("Role {0}", nameInput)}</h3>
        <button className="small danger" onClick={onDelete}>{tr("Delete")}</button>
      </div>
      <Field label={tr("Extends")} help={help(["extends"])} hint={r.extends ? <>{trx("edit {0}", <ItemLink kind="role" name={r.extends} />)}</> : null}>
        <Combo value={r.extends} onChange={(v) => set("extends", v)} choices={labRoleChoices(ctx, (n) => n !== name)} strict />
      </Field>
      <RelatedItems groups={[
        [tr("extended by the roles"), "role", Object.keys(ctx.lab.roles || {}).filter((n) => ctx.lab.roles[n]?.extends === name)],
        [tr("implemented by the classes"), "component", described?.implemented_by || []],
      ]} />
      <Field label={tr("Description")} help={help(["description"])}><Text multiline value={r.description} onChange={(v) => set("description", v)} placeholder={tr("What components with this role are for")} /></Field>
      <Section title={tr("Commands offered")} help={help(["commands"])}>
        <table className="grid compact commands">
          <tbody>
            {Object.entries<any>(inherited).filter(([c]) => !(c in own)).map(([c, info]) => (
              <tr key={c} className="inherited"><td><code>{c}</code></td><td className="small">{info.description}<ParamList params={info.params} /></td><td className="muted small">{trx("from {0}", info.from)}</td><td /></tr>
            ))}
            {Object.entries(own).map(([c, value]) => (
              <tr key={c}>
                <td><code>{c}</code></td>
                <td>
                  <input value={commandText(value)} placeholder={tr("what it does")} onChange={(e) => setCommands({ ...own, [c]: roleCommand(e.target.value, commandParams(value)) })} />
                  <RoleParams value={commandParams(value)} inherited={inherited[c]?.params || {}} onChange={(p) => setCommands({ ...own, [c]: roleCommand(commandText(value), p) })} />
                </td>
                <td className="muted small">{c in inherited ? tr("also in {0}", inherited[c].from) : tr("listed here")}</td>
                <td><button className="icon" onClick={() => {
                  const next = { ...own };
                  delete next[c];
                  setCommands(next);
                }}>×</button></td>
              </tr>
            ))}
          </tbody>
        </table>
        <div className="add-row">
          <Combo value={adding} onChange={setAdding} choices={WELL_KNOWN.filter((n) => !(n in own) && !(n in inherited)).map((n) => ({ value: n }))} placeholder={tr("add a command: start, stop, ready…")} onPick={add} />
          {adding && <button className="small" onClick={() => add(adding)}>{tr("Add")}</button>}
        </div>
        <p className="muted small">{trx("A role lists commands only: the classes implement them, and every lab component with this role must implement them all. A command can take parameters: a pipeline step sets them ({0}), the classes give their default values, and the command reads them as {1}.", <code>with:</code>, <code>{"{{ params.<name> }}"}</code>)}</p>
      </Section>
      <RoleInputs value={r.inputs} onChange={(v) => set("inputs", v.length ? v : undefined)} inherited={(parent?.inputs || []) as any[]} help={help(["inputs"])} />
      <RoleInputs outputs value={r.outputs} onChange={(v) => set("outputs", v.length ? v : undefined)} inherited={(parent?.outputs || []) as any[]} help={help(["outputs"])} />
      {described?.implemented_by?.length > 0 && <div className="hint-box small">{trx("Supported by the classes {0}", described.implemented_by.map((c: string) => <code key={c}>{c}</code>))}</div>}
      {described?.used_by?.length > 0 && <div className="hint-box small">{trx("Role of {0}", <ItemLinks kind="host" names={described.used_by} />)}</div>}
    </div>
  );
}

/** What a role command does: its text, or the description of its mapping form ({description, params}). */
function commandText(value: any): string {
  return value && typeof value === "object" ? value.description || "" : value || "";
}

/** The parameters a role command declares (name -> what it is for). */
function commandParams(value: any): Record<string, string> {
  return value && typeof value === "object" && value.params && typeof value.params === "object" ? value.params : {};
}

/** A role command as written: its text alone, or {description, params} when it declares parameters. */
function roleCommand(text: string, params: Record<string, string>): any {
  if (!Object.keys(params).length) return text;
  return text ? { description: text, params } : { params };
}

/** The parameters of an inherited command, read only. */
function ParamList({ params }: { params?: Record<string, string> }) {
  const names = Object.keys(params || {});
  if (!names.length) return null;
  return <div className="muted small">{trx("params: {0}", names.map((n) => <code key={n} title={params?.[n] || ""}>{n}</code>))}</div>;
}

/** The parameters a role declares for a command, each with what it is for (no value: the classes give the defaults). */
function RoleParams({ value, inherited, onChange }: { value: Record<string, string>; inherited: Record<string, string>; onChange: (v: Record<string, string>) => void }) {
  const [adding, setAdding] = useState("");
  const valid = /^[A-Za-z_][A-Za-z0-9_]*$/.test(adding.trim());
  const add = () => {
    const n = adding.trim();
    if (!valid || n in value || n in inherited) return;
    onChange({ ...value, [n]: "" });
    setAdding("");
  };
  return (
    <div className="role-params small">
      {Object.keys(inherited).filter((n) => !(n in value)).map((n) => (
        <div key={n} className="inherited"><code>{trx("params.{0}", n)}</code> <span className="muted">{trx("{0} (inherited)", inherited[n] || "")}</span></div>
      ))}
      {Object.entries(value).map(([n, text]) => (
        <div key={n} className="param-row">
          <code>{trx("params.{0}", n)}</code>
          <input value={text || ""} placeholder={tr("what it is for")} onChange={(e) => onChange({ ...value, [n]: e.target.value })} />
          <button className="icon" title={tr("Remove this parameter")} onClick={() => {
            const next = { ...value };
            delete next[n];
            onChange(next);
          }}>×</button>
        </div>
      ))}
      <div className="param-row">
        <input value={adding} placeholder={tr("add a parameter (product, flags…)")} onChange={(e) => setAdding(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") add(); }} />
        {adding && <button className="small" disabled={!valid} title={valid ? "" : tr("letters, digits and _")} onClick={add}>{tr("Add")}</button>}
      </div>
    </div>
  );
}

/** The inputs a role expects: datapack component types bound to the role get them by default. With `outputs`: the
 *  outputs it foresees (names or patterns), proposed to exploit steps, the mandatory ones checked after a collect. */
function RoleInputs({ value, onChange, inherited, help, outputs }: { value?: any[]; onChange: (v: any[]) => void; inherited: any[]; help?: string; outputs?: boolean }) {
  const own: any[] = Array.isArray(value) ? value : [];
  const [open, setOpen] = useState<number | null>(null);
  const set = (i: number, k: string, v: any) => onChange(own.map((x, j) => {
    if (j !== i) return x;
    const next = { ...x, [k]: v };
    if (v === undefined || v === "" || v === false || (k === "type" && v === "file")) delete next[k];
    if (k === "type" && v === "folder" && next.name && !String(next.name).endsWith("/")) next.name = `${next.name}/`;
    if (k === "type" && v !== "folder" && String(next.name || "").endsWith("/")) next.name = String(next.name).replace(/\/+$/, "");
    return next;
  }));
  const kind = (x: any) => x.type || (String(x.name || "").endsWith("/") ? "folder" : "file");
  const shadowed = new Set(own.map((x) => String(x.name || "").replace(/\/+$/, "")));
  return (
    <Section title={outputs ? tr("Expected outputs") : tr("Expected inputs")} help={help}
      actions={<button className="small" onClick={() => { onChange([...own, { name: "" }]); setOpen(own.length); }}>{outputs ? tr("+ Output") : tr("+ Input")}</button>}>
      <table className="grid compact role-inputs">
        <thead><tr><th>{outputs ? tr("Name or pattern in the output folder") : tr("Name in the input folder")}</th><th>{tr("Type")}</th><th /><th>{outputs ? tr("What it holds") : tr("How to make it")}</th><th /></tr></thead>
        <tbody>
          {inherited.filter((x) => !shadowed.has(String(x.name).replace(/\/+$/, ""))).map((x) => (
            <tr key={"i:" + x.name} className="inherited">
              <td><code>{x.name}</code></td><td>{x.type}</td><td className="small">{x.optional ? "optional" : outputs ? tr("checked at collect") : "required"}</td>
              <td className="small"><Markdown text={x.description || ""} /></td><td className="muted small">{trx("from {0}", x.from)}</td>
            </tr>
          ))}
          {own.map((x, i) => (
            <tr key={i}>
              <td><input className="mono" value={x.name || ""} placeholder={outputs ? (kind(x) === "folder" ? "logs/" : tr("run_*.csv")) : kind(x) === "folder" ? "app/" : "config.yml"} onChange={(e) => set(i, "name", e.target.value)} /></td>
              <td><select value={kind(x)} onChange={(e) => set(i, "type", e.target.value)}><option value="file">{tr("file")}</option><option value="folder">{tr("folder")}</option></select></td>
              <td><Toggle value={x.optional} onChange={(v) => set(i, "optional", v)} label="optional" /></td>
              <td className="small">
                {open === i
                  ? <Text multiline value={x.description} onChange={(v) => set(i, "description", v)} placeholder={outputs ? tr("What it holds (Markdown): its format, its fields, when it is written…") : tr("What it is and how to make it (Markdown): the tool or command that produces it, where to find it…")} />
                  : <div className="clickable" title={tr("Edit")} onClick={() => setOpen(i)}>{x.description ? <Markdown text={x.description} /> : <span className="muted">{outputs ? tr("+ what it holds") : tr("+ how to make it")}</span>}</div>}
                {open === i && <button className="small" onClick={() => setOpen(null)}>{tr("Done")}</button>}
              </td>
              <td><button className="icon" title={outputs ? tr("Remove this output") : tr("Remove this input")} onClick={() => onChange(own.filter((_, j) => j !== i))}>×</button></td>
            </tr>
          ))}
        </tbody>
      </table>
      {!own.length && !inherited.length && <p className="muted small">{outputs
        ? tr("None yet. Files, folders or patterns (run_*.csv) a component of this role writes in its output folder: the exploit steps propose them as data, and a collect fails when a mandatory one is missing (optional: only proposed).")
        : tr("None yet. A component of this role expects these files or folders in its input folder; the datapack component types bound to this role get the required ones by default.")}</p>}
    </Section>
  );
}

function ComponentForm({ name, value, onChange, onRename, onDelete, transfer, focusCommand }: {
  name: string; value: any; onChange: (v: any) => void; onRename: (to: string) => void; onDelete: () => void; transfer?: CommandTransfer;
  focusCommand?: CommandRequest;
}) {
  const { ctx, schemas } = useSession();
  const help = (path: string[]) => helpText(schemas.library, [...TP, ...path]);
  const t = value || {};
  const set = (k: string, v: any) => {
    const next = { ...t, [k]: v };
    if (v === undefined || v === "" || (typeof v === "object" && v && !Array.isArray(v) && !Object.keys(v).length) || (Array.isArray(v) && !v.length)) delete next[k];
    onChange(next);
  };
  // what the parent chain gives (resolved by the server for the library as it is)
  const parent = t.extends ? ctx.lab.library?.[t.extends] : null;
  const inherited: Record<string, any> = parent ? Object.fromEntries(Object.entries<any>(parent.commands).map(([c, i]) => [c, { spec: i.spec, from: i.from }])) : {};
  const described = ctx.lab.library?.[name];
  const nameInput = useNameEdit(name, Object.keys(ctx.lab.library || {}), onRename);
  // the roles it supports (its own list, else its parent's): their commands are required
  const roles: string[] = t.roles ?? parent?.roles ?? [];
  const required: Record<string, { description?: string; from?: string; params?: Record<string, string> }> = {};
  for (const r of roles) for (const [c, i] of Object.entries<any>(ctx.lab.roles?.[r]?.commands || {})) required[c] = { description: i.description, from: i.from || r, params: { ...(required[c]?.params || {}), ...(i.params || {}) } };
  return (
    <div>
      <div className="form-title">
        <h3>{trx("Class {0}", nameInput)}</h3>
        <button className="small danger" onClick={onDelete}>{tr("Delete")}</button>
      </div>
      <Field label={tr("Extends")} help={help(["extends"])} hint={t.extends ? <>{trx("edit {0}", <ItemLink kind="component" name={t.extends} />)}</> : null}>
        <Combo value={t.extends} onChange={(v) => set("extends", v)} choices={componentChoices(ctx, { filter: (n) => n !== name })} strict />
      </Field>
      <Field label={tr("Roles it supports")} help={help(["roles"])}
        hint={<>{roles.length > 0 && <>{trx("edit {0}", <ItemLinks kind="role" names={roles} />)}</>}{(() => {
          const note = t.roles === undefined && parent?.roles?.length ? tr("inherited from {0}", t.extends) : !roles.length ? tr("none: a base, whose hosts give their role (tsq_role)") : roles.length > 1 ? tr("its hosts pick one (tsq_role)") : null;
          return note && <>{roles.length > 0 && " · "}{note}</>;
        })()}</>}>
        <Tags kind="role" value={t.roles} onChange={(v) => set("roles", v.length ? v : undefined)} choices={labRoleChoices(ctx)} placeholder={tr("add a role it supports")} />
      </Field>
      {Object.entries<any>(described?.role_missing || {}).filter(([, m]) => m.length).map(([r, m]) => (
        <div key={r} className="error-text">{trx("Does not implement {0}, listed by its role {1}: the lab does not load.", m.map((c: string) => <code key={c}>{c}</code>), <Named kind="role" name={r} />)}</div>
      ))}
      <RelatedItems groups={[
        [tr("extended by the classes"), "component", Object.keys(ctx.lab.library || {}).filter((n) => ctx.lab.library[n]?.extends === name)],
      ]} />
      {parent && <div className="hint-box small">{tr("Inherits from")}{" "}{parent.chain.map((c: string, i: number) => <span key={c}>{i > 0 && " → "}<ItemLink kind="component" name={c} /></span>)}: {Object.keys(parent.commands).map((c) => <code key={c}>{c}</code>)}{parent.status && <>{trx(", status from {0}", parent.status.from)}</>}{parent.selftest.length > 0 && <>{trx(", self-test {0}", parent.selftest.map((c: any) => c.spec.id).join(", "))}</>}</div>}
      <Field label={tr("Description")} help={help(["description"])}><Text multiline value={t.description} onChange={(v) => set("description", v)} placeholder={tr("What kind of lab component this class is")} /></Field>
      <Field label={tr("Transport")} help={help(["transport"])}>
        <Choices value={t.transport} onChange={(v) => set("transport", v ?? undefined)} choices={transportChoices(ctx)} 
          inherit={parent?.transport ? { value: parent.transport, from: tr("inherited from {0}", t.extends) } : { value: "ssh", from: "default" }} />
      </Field>
      <CommandsEditor title={tr("Command implementations")} value={t.commands} onChange={(v) => set("commands", v)} inherited={inherited} required={roles.length ? required : undefined} help={help(["commands"])} transfer={transfer} focus={focusCommand} />
      <StatusEditor value={t.status} onChange={(v) => set("status", v)} inherited={parent?.status} />
      <SelftestEditor value={t.selftest} onChange={(v) => set("selftest", v)} inherited={parent?.selftest || []} />
      <Section title={tr("Collect")} help={help(["collect"])} collapsed={!t.collect}>
        <Field name="collect.include" label={tr("Only")} help={tr("Glob patterns of the output files to keep (relative to the output folder).")}><Tags value={t.collect?.include} onChange={(v) => set("collect", { ...t.collect, include: v.length ? v : undefined })} placeholder="*.csv" /></Field>
        <Field name="collect.exclude" label={tr("Except")} help={tr("Glob patterns of the output files to drop.")}><Tags value={t.collect?.exclude} onChange={(v) => set("collect", { ...t.collect, exclude: v.length ? v : undefined })} placeholder="*.tmp" /></Field>
        <Field name="collect.check_inputs" label={tr("Check inputs")} help={tr("Also read the input folder back at each collect, and compare it with the inputs the run deployed.\n\n- A file changed, added or removed on the component makes the run non-conform.\n- Its collected version is kept in data/<slot>/input_modified.\n- Turn it off for very large inputs.")}>
          <Toggle value={t.collect?.check_inputs !== false} label={t.collect?.check_inputs === false ? tr("off") : tr("on (default)")}
            onChange={(v) => { const { check_inputs: _drop, ...rest } = t.collect || {}; const next = v ? rest : { ...rest, check_inputs: false }; set("collect", Object.keys(next).length ? next : undefined); }} />
        </Field>
      </Section>
      {described?.used_by?.length > 0 && <div className="hint-box small">{trx("Extended by {0}: the inventory shows, for each host, the commands of its role it does not implement.", <ItemLinks kind="host" names={described.used_by} />)}</div>}
    </div>
  );
}

const STATES = ["running", "idle", "configured", "broken", "offline", "unknown"];

/** The kind of one check of a status probe: `run` (a shell command, or `{run: ...}`), `http`, or a plugin probe. */
function checkKind(c: any): string {
  if (c === undefined || c === null || typeof c !== "object") return "run";
  if ("run" in c) return "run";
  if ("http" in c) return "http";
  return Object.keys(c).find((k) => k !== "timeout" && k !== "comments") || "run";
}

/** The checks of a status probe, as a list: its commands and requests (`run: [...]`), or its one command or request. */
function probeChecks(probe: any): any[] {
  if (!probe) return [""];
  if (Array.isArray(probe.run)) return probe.run.length ? probe.run : [""];
  if ("http" in probe) return [{ http: probe.http }];
  if ("run" in probe) return [probe.run ?? ""];
  const plugin = Object.keys(probe).find((k) => k !== "timeout");
  return plugin ? [{ [plugin]: probe[plugin] }] : [""];
}

/** A status probe in a few words: its command, its request, or its checks. */
function probeSummary(probe: any): string {
  return probeChecks(probe).map((c) => (typeof c === "string" ? c : checkKind(c) === "run" ? c.run : summary(c))).join("; ");
}

export function StatusEditor({ value, onChange, inherited }: { value: any; onChange: (v: any) => void; inherited?: any }) {
  const { schemas, ctx } = useSession();
  const help = (p: string[]) => helpText(schemas.library, [...TP, "status", ...p]);
  const s = value || null;
  const states: Record<string, any> = s?.states || {};
  const set = (k: string, v: any) => {
    const next = { ...(s || {}), [k]: v };
    if (v === undefined || v === "") delete next[k];
    onChange(next);
  };
  // one check, or several (run: [...]) that all run, each a shell command or an HTTP request (or a plugin probe)
  const checks = probeChecks(s?.probe);
  const setChecks = (list: any[]) => {
    const { run: _r, http: _h, ...rest } = s.probe || {};
    const one = list.length === 1 ? list[0] : undefined;
    if (one !== undefined && typeof one === "string") set("probe", { ...rest, run: one });
    else if (one !== undefined && checkKind(one) === "http" && !("timeout" in one)) set("probe", { ...rest, http: one.http });
    else set("probe", { ...rest, run: list });
  };
  const setCheck = (i: number, v: any) => setChecks(checks.map((x, j) => (j === i ? v : x)));
  return (
    <Section title={tr("State monitoring (status)")} help={help([])} collapsed={!s}>
      {!s && (
        <p>
          {inherited ? <>{trx("Inherited from {0}: {1}.", <OriginLink name={inherited.from} />, inherited.spec.builtin ? tr("built-in {0}", inherited.spec.builtin) : probeSummary(inherited.spec.probe))}{" "}</> : tr("No probe: the state stays unknown. ")}
          <button className="small" onClick={() => onChange({ probe: { run: "" }, states: { running: { regex: "^active" }, idle: { regex: "^inactive" } } })}>{tr("Define a probe")}</button>
        </p>
      )}
      {!s && inherited && <CommentsNote text={inherited.spec?.comments} />}
      {s && (
        <>
          <Field label={checks.length > 1 ? tr("Probe checks") : tr("Probe")} help={help(["probe"])} wide
            hint={checks.length > 1 ? tr("each check runs and is OK when it exits with 0 (a request: when its answer is the expected one); the rules match their outputs, one after the other, and the exit rules the first non-zero status (a request: its HTTP status)")
              : tr("a shell command (over several lines if long), or an HTTP request (a REST API call: the states match its answer); add checks to probe several items of any kind, each with its own result")}>
            {checks.map((c, i) => {
              const kind = checkKind(c);
              return (
                <div key={i} className="probe-check-row">
                  <div className="inline-fields probe-check">
                    {checks.length > 1 && <span className="muted small">{i + 1}.</span>}
                    {kind === "run" || kind === "http" ? (
                      <select value={kind} title={tr("What this check does")} onChange={(e) => setCheck(i, e.target.value === "http" ? { http: { url: "http://{{ component.host }}:8080/health" } } : "")}>
                        <option value="run">{tr("shell command")}</option>
                        <option value="http">{tr("HTTP request")}</option>
                      </select>
                    ) : <span className="muted small">{trx("probe {0}", <code>{kind}</code>)}</span>}
                    {kind === "run" && <Text keys mono multiline value={typeof c === "string" ? c : c.run} onChange={(v) => setCheck(i, typeof c === "string" ? v : { ...c, run: v })} placeholder={i ? "ping -c 1 -W 1 {{ component.host }}" : "systemctl is-active my-service"} />}
                    {kind === "http" && <span className="muted small probe-check-what">{c.http?.url ? `${String(c.http.method || "GET").toUpperCase()} ${c.http.url}` : ""}</span>}
                    {kind !== "run" && kind !== "http" && <code className="small probe-check-what">{JSON.stringify(c[kind])}</code>}
                    {checks.length > 1 && <button className="icon" title={tr("Remove this check")} onClick={() => setChecks(checks.filter((_, j) => j !== i))}>×</button>}
                  </div>
                  {kind === "http" && (
                    <div className="sub-form"><HttpEditor value={c.http} onChange={(v) => setCheck(i, { ...c, http: v })} help={(f) => help(["probe", "http", ...(f ? [f] : [])])} /></div>
                  )}
                  {checks.length > 1 && kind === "run" && (
                    <div className="inline-fields probe-check-timeout"><span className="muted small">{tr("timeout")}</span>
                      <Text value={typeof c === "string" ? undefined : c.timeout} placeholder={s.probe?.timeout || "15s"} onChange={(v) => {
                        const { timeout: _t, ...o } = typeof c === "string" ? { run: c } : c;
                        setCheck(i, v ? { ...o, timeout: v } : Object.keys(o).length === 1 ? o.run : o);
                      }} /></div>
                  )}
                </div>
              );
            })}
            <div className="add-row">
              <button className="small" onClick={() => setChecks([...checks, ""])}>{tr("+ Add a shell check")}</button>
              <button className="small" onClick={() => setChecks([...checks, { http: { url: "http://{{ component.host }}:8080/health" } }])}>{tr("+ Add an HTTP check")}</button>
            </div>
          </Field>
          <Field label={tr("Timeout")} help={help(["probe", "timeout"])}>
            <Text value={s.probe?.timeout} onChange={(v) => { const { timeout: _t, ...p } = s.probe || {}; set("probe", v ? { ...p, timeout: v } : p); }} placeholder={checks.length > 1 ? tr("each check: 15s (a request: 5s)") : checkKind(checks[0]) === "http" ? "5s" : "15s"} />
          </Field>
          <Field label={tr("Run it through")} help={help(["via"])}
            hint={s.via ? <>{trx("runs on {0}; use {1} for the component probed, {2} for {3}", <code>{s.via}</code>, <code>{"{{ component.host }}"}</code>, <code>{"{{ via.host }}"}</code>, <code>{s.via}</code>)}</> : tr("empty: on the component itself")}>
            <Combo value={s.via} onChange={(v) => set("via", v)} choices={viaChoices(ctx)} placeholder="stage_server" mono />
          </Field>
          <Field label={tr("Every")} help={help(["interval"])}><Text value={s.interval} onChange={(v) => set("interval", v)} placeholder="30s" /></Field>
          <Field label={tr("States")} help={help(["states"])} wide>
            <table className="grid compact">
              <thead><tr><th>{tr("State")}</th><th>{tr("when the output matches")}</th><th>{tr("or the exit status is")}</th><th /></tr></thead>
              <tbody>
                {Object.entries(states).map(([state, rule]) => (
                  <tr key={state}>
                    <td><code>{state}</code></td>
                    <td><input className="mono" value={rule?.regex ?? ""} onChange={(e) => set("states", { ...states, [state]: { ...rule, regex: e.target.value || undefined } })} /></td>
                    <td><input value={rule?.exit ?? ""} placeholder={tr("0 or nonzero")} onChange={(e) => set("states", { ...states, [state]: { ...rule, exit: e.target.value === "" ? undefined : /^\d+$/.test(e.target.value) ? Number(e.target.value) : e.target.value } })} /></td>
                    <td><button className="icon" onClick={() => {
                      const next = { ...states };
                      delete next[state];
                      set("states", next);
                    }}>×</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="add-row">
              {STATES.filter((x) => !(x in states)).map((x) => <button key={x} className="small" onClick={() => set("states", { ...states, [x]: { regex: "" } })}>+ {x}</button>)}
            </div>
            <p className="muted small">{tr("The first matching rule wins, in this order.")}</p>
          </Field>
          <CommentsField value={s.comments} onChange={(v) => set("comments", v)} help={help(["comments"])} />
          <button className="small" onClick={() => onChange(undefined)}>{trx("Remove the probe{0}", inherited ? tr(" (use the inherited one)") : "")}</button>
        </>
      )}
    </Section>
  );
}

export function SelftestEditor({ value, onChange, inherited }: { value: any[] | undefined; onChange: (v: any[]) => void; inherited: any[] }) {
  const { schemas } = useSession();
  const list = value || [];
  const [open, setOpen] = useState<number | null>(null);
  const set = (i: number, v: any) => onChange(list.map((c, j) => (j === i ? v : c)));
  return (
    <Section title={tr("Self-test checks")} help={helpText(schemas.library, [...TP, "selftest"])}>
      {inherited.length > 0 && <p className="small muted">{trx("Inherited: {0} (a check with the same id replaces one).", inherited.map((c, i) => <span key={c.spec.id}>{i > 0 && ", "}<code title={summary(c.spec)}>{c.spec.id}</code>{c.from && <>{" "}{trx("from {0}", <OriginLink name={c.from} />)}</>}</span>))}</p>}
      <table className="grid compact">
        <tbody>
          {list.map((c, i) => [
            <tr key={i} className="clickable" onClick={() => setOpen(open === i ? null : i)}>
              <td><code>{c.id}</code></td><td className="mono small">{c.builtin ? tr("built-in {0}", c.builtin) : c.run}</td><td>{c.timeout}</td>
              <td><button className="icon" onClick={(e) => {
                e.stopPropagation();
                onChange(list.filter((_, j) => j !== i));
              }}>×</button></td>
            </tr>,
            open === i && (
              <tr key={i + "e"} className="editing"><td colSpan={4}>
                <Field label={tr("Id")}><IdText value={c.id} taken={list.map((x) => x.id)} onChange={(v) => set(i, { ...c, id: v })} /></Field>
                <CommandEditor name={c.id} spec={c} noVia onChange={(v) => set(i, { id: c.id, ...v })} />
              </td></tr>
            ),
          ])}
        </tbody>
      </table>
      <button className="small" onClick={() => {
        onChange([...list, { id: freeName("check", list.map((c) => c.id)), run: "", timeout: "20s" }]);
        setOpen(list.length);
      }}>{tr("+ Check")}</button>
    </Section>
  );
}

/** What else points at the item being edited, each name opening its editor. */
function RelatedItems({ groups }: { groups: [string, "role" | "component" | "host", string[]][] }) {
  const shown = groups.filter(([, , names]) => names.length);
  if (!shown.length) return null;
  return (
    <div className="hint-box small related">
      {shown.map(([label, kind, names]) => <div key={label}>{label[0].toUpperCase() + label.slice(1)}: <ItemLinks kind={kind} names={names} /></div>)}
    </div>
  );
}
