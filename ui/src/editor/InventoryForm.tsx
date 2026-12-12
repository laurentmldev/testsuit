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

// Lab inventory form (sequencer README, sections 6 and 13.2): stages, their components, ad hoc components
// and their variables, with the roles, components and stage types of the lab and the tests at hand.
import { useMemo, useState, useEffect } from "react";
import { post } from "../api";
import { Choices, Combo, Dialog, Field, helpText, KeyValues, Section, Tags, Text, useHelp, type Choice, type Inherit } from "../fields";
import { Address, attempt, classes, freeName, labId, labIdInput, labIdProblem, Markdown } from "../util";
import { Named } from "../kinds";
import { CommandsEditor, summary } from "./commands";
import { clone, componentChoices, labTagChoices, roleChoices, stageTypeChoices, transportChoices, useSession, type Doc } from "./state";
import { SelftestEditor, StatusEditor } from "./LibraryForm";
import { ItemLink, ItemLinks, OriginLink, extendsKind, useItemRequest, type CommandRequest } from "./links";
import { IconPicker, LinksEditor } from "./LabPicture";
import { FormSplit } from "./panels";
import { tr, trx } from "../i18n";

type Inv = any;
type Path = (string | number)[];

interface GroupInfo {
  name: string;
  path: Path;            // path of the group in the document
  stage: boolean;
  vars: any;
  hosts: string[];
}

function groups(inv: Inv): GroupInfo[] {
  const out: GroupInfo[] = [];
  const visit = (name: string, g: any, path: Path) => {
    if (!g || typeof g !== "object") return;
    out.push({ name, path, stage: !!g.vars?.tsq_stage_type, vars: g.vars || {}, hosts: Object.keys(g.hosts || {}) });
    for (const [child, sub] of Object.entries(g.children || {})) visit(child, sub, [...path, "children", child]);
  };
  for (const [child, sub] of Object.entries(inv?.all?.children || {})) visit(child, sub, ["all", "children", child]);
  return out;
}

function getAt(data: any, path: Path): any {
  return path.reduce((d, k) => (d == null ? undefined : d[k]), data);
}

function setAt(data: any, path: Path, value: any) {
  let d = data;
  for (const k of path.slice(0, -1)) {
    if (d[k] == null || typeof d[k] !== "object") d[k] = {};
    d = d[k];
  }
  if (value === undefined) delete d[path[path.length - 1]];
  else d[path[path.length - 1]] = value;
}

/** Where a host is defined: every group listing it; its variables live at the first place that has some. */
function hostPlaces(inv: Inv, host: string): Path[] {
  const places: Path[] = [];
  if (inv?.all?.hosts && host in inv.all.hosts) places.push(["all", "hosts", host]);
  for (const g of groups(inv)) if (g.hosts.includes(host)) places.push([...g.path, "hosts", host]);
  return places;
}

function hostVarsPath(inv: Inv, host: string): Path | null {
  const places = hostPlaces(inv, host);
  return places.find((p) => {
    const v = getAt(inv, p);
    return v && typeof v === "object" && Object.keys(v).length;
  }) || places[0] || null;
}

function allHosts(inv: Inv): string[] {
  const set = new Set<string>(Object.keys(inv?.all?.hosts || {}));
  for (const g of groups(inv)) g.hosts.forEach((h) => set.add(h));
  return [...set];
}

function nextName(name: string, taken: string[]): string {
  const m = name.match(/^(.*?)(\d+)$/);
  if (m) {
    for (let n = Number(m[2]) + 1; ; n++) if (!taken.includes(`${m[1]}${n}`)) return `${m[1]}${n}`;
  }
  return freeName(`${name}_2`, taken);
}

type Selection = { kind: "defaults" } | { kind: "group"; name: string } | { kind: "host"; name: string };

export function InventoryForm({ doc, api }: { doc: Doc; api: { setData: (d: any) => void } }) {
  const { ctx } = useSession();
  const inv = doc.data || {};
  const [sel, setSel] = useState<Selection>({ kind: "defaults" });
  const [wizard, setWizard] = useState<null | { kind: "stage" } | { kind: "adhoc" } | { kind: "member"; stage: string }>(null);
  const [focusCommand, setFocusCommand] = useState<CommandRequest>(null);
  const gs = groups(inv);
  useItemRequest(doc.path, (kind, name, command) => {
    if (kind === "host" && allHosts(inv).includes(name)) setSel({ kind: "host", name });
    else if (kind === "stage" && gs.some((g) => g.name === name)) setSel({ kind: "group", name });
    else return;
    setFocusCommand(command);
  });
  const stages = gs.filter((g) => g.stage);
  const plain = gs.filter((g) => !g.stage);
  const staged = new Set(stages.flatMap((s) => s.hosts));
  const adhoc = Object.keys(inv?.all?.hosts || {}).filter((h) => !staged.has(h));
  const update = (fn: (draft: Inv) => void) => {
    const draft = clone(inv);
    fn(draft);
    api.setData(draft);
  };
  const missing = useMemo(() => missingFromLab(ctx, inv), [ctx, inv]);
  return (
    <FormSplit label={tr("Stages and components")} nav={<>
        <div className={classes("nav-item", sel.kind === "defaults" && "selected")} onClick={() => setSel({ kind: "defaults" })}>{tr("Defaults (all.vars)")}</div>
        <div className="nav-title">{tr("Stages")}{" "}<button className="small" onClick={() => setWizard({ kind: "stage" })}>{tr("+ Stage")}</button></div>
        {stages.map((s) => (
          <div key={s.name}>
            <div className={classes("nav-item", sel.kind === "group" && sel.name === s.name && "selected")} onClick={() => setSel({ kind: "group", name: s.name })}>
              <strong>{s.name}</strong> {s.vars.tsq_stage_type && <Named kind="stage_type" name={s.vars.tsq_stage_type} className="muted small" />}
            </div>
            {s.hosts.map((h) => (
              <div key={h} className={classes("nav-item sub", sel.kind === "host" && sel.name === h && "selected")} onClick={() => setSel({ kind: "host", name: h })}>
                <span title={h}>{hostLabel(inv, h)}</span> {hostRole(ctx, inv, h) ? <Named kind="role" name={hostRole(ctx, inv, h)} className="muted small" /> : <span className="muted small">{tr("no role")}</span>}
              </div>
            ))}
            <div className="nav-item sub add" onClick={() => setWizard({ kind: "member", stage: s.name })}>{tr("+ component")}</div>
          </div>
        ))}
        <div className="nav-title">{tr("Ad hoc components")}{" "}<button className="small" onClick={() => setWizard({ kind: "adhoc" })}>{tr("+ Component")}</button></div>
        {adhoc.map((h) => (
          <div key={h} className={classes("nav-item", sel.kind === "host" && sel.name === h && "selected")} onClick={() => setSel({ kind: "host", name: h })}>
            <span title={h}>{hostLabel(inv, h)}</span> {hostRole(ctx, inv, h) ? <Named kind="role" name={hostRole(ctx, inv, h)} className="muted small" /> : <span className="muted small">{tr("no role")}</span>}
          </div>
        ))}
        {plain.length > 0 && <div className="nav-title">{tr("Other groups")}</div>}
        {plain.map((g) => (
          <div key={g.name} className={classes("nav-item", sel.kind === "group" && sel.name === g.name && "selected")} onClick={() => setSel({ kind: "group", name: g.name })}>{g.name}</div>
        ))}
        {missing.length > 0 && (
          <div className="nav-hint">
            <strong>{tr("The datapack setups ask for, not in this lab")}</strong>
            <Markdown text={missing.map((m) => `- ${m}`).join("\n")} />
          </div>
        )}
      </>}>
      <div className="form-main">
        {sel.kind === "defaults" && <DefaultsForm inv={inv} update={update} />}
        {sel.kind === "group" && gs.find((g) => g.name === sel.name) && (
          <GroupForm inv={inv} group={gs.find((g) => g.name === sel.name)!} update={update} onSelect={setSel} focusCommand={focusCommand}
            onAdd={() => setWizard({ kind: "member", stage: sel.name })} />
        )}
        {sel.kind === "host" && allHosts(inv).includes(sel.name) && <HostForm inv={inv} name={sel.name} update={update} focusCommand={focusCommand} onRenamed={(n) => setSel({ kind: "host", name: n })} onDeleted={() => setSel({ kind: "defaults" })} />}
      </div>
      {wizard?.kind === "stage" && <NewStage inv={inv} onClose={() => setWizard(null)} onCreate={(draft, name) => {
        api.setData(draft);
        setSel({ kind: "group", name });
        setWizard(null);
      }} />}
      {(wizard?.kind === "adhoc" || wizard?.kind === "member") && (
        <NewHost inv={inv} stage={wizard.kind === "member" ? wizard.stage : null} onClose={() => setWizard(null)} onCreate={(draft, name) => {
          api.setData(draft);
          setSel({ kind: "host", name });
          setWizard(null);
        }} />
      )}
    </FormSplit>
  );
}

/** The role of a host: its tsq_role, else the one the lab resolved (the role of its component). */
function hostRole(ctx: any, inv: Inv, host: string): string {
  return hostVars(inv, host).tsq_role || ctx.lab.components?.[host]?.role || "";
}

/** What lists show for a host: its label (tsq_label) when it has one, else its id. */
function hostLabel(inv: Inv, host: string): string {
  return hostVars(inv, host).tsq_label || host;
}

function hostVars(inv: Inv, host: string): any {
  const p = hostVarsPath(inv, host);
  return (p && getAt(inv, p)) || {};
}

/** Stage types and roles the workspaces' setups ask for that this inventory does not have. */
function missingFromLab(ctx: any, inv: Inv): string[] {
  const gs = groups(inv);
  const stageTypes = new Map<string, string[]>();
  for (const s of gs.filter((g) => g.stage)) stageTypes.set(s.vars.tsq_stage_type, [...(stageTypes.get(s.vars.tsq_stage_type) || []), s.name]);
  const roleIn = (stage: GroupInfo) => stage.hosts.map((h) => hostRole(ctx, inv, h));
  const staged = new Set(gs.filter((g) => g.stage).flatMap((s) => s.hosts));
  const adhocRoles = Object.keys(inv?.all?.hosts || {}).filter((h) => !staged.has(h)).map((h) => hostRole(ctx, inv, h));
  const out = new Set<string>();
  for (const setup of ctx.workspace?.setups || [])
    for (const [cfg, c] of Object.entries<any>(setup.configurations || {})) {
      for (const [, type] of Object.entries<any>(c.stages || {})) if (type && !stageTypes.has(type)) out.add(tr("a stage of type `{0}` (datapack setup {1}, {2})", type, setup.id, cfg));
      for (const [id, comp] of Object.entries<any>(c.components || {})) {
        if (!comp.role) continue;
        if (comp.stage) {
          const type = c.stages?.[comp.stage];
          for (const name of stageTypes.get(type) || []) {
            const stage = gs.find((g) => g.name === name)!;
            if (!roleIn(stage).includes(comp.role)) out.add(tr("role `{0}` in stage {1} (slot {2} of datapack setup {3}, {4})", comp.role, name, id, setup.id, cfg));
          }
        } else if (!adhocRoles.includes(comp.role)) out.add(tr("an ad hoc component with role `{0}` (slot {1} of datapack setup {2}, {3})", comp.role, id, setup.id, cfg));
      }
    }
  return [...out];
}

function useInvHelp() {
  const { schemas } = useSession();
  return (path: Path) => helpText(schemas.inventory, path);
}

const VAR_KEYS = ["ansible_host", "ansible_user", "ansible_port", "ansible_ssh_private_key_file", "tsq_role", "tsq_lock",
  "tsq_label", "tsq_serial", "tsq_icon", "tsq_links", "tsq_description", "tsq_tags", "tsq_transport", "tsq_remote_root", "tsq_shell", "tsq_ssh_host_key", "tsq_ssh_jump", "tsq_extends", "tsq_commands", "tsq_status", "tsq_selftest", "tsq_collect", "tsq_stage_type",
  "tsq_library", "tsq_hosts"];

function knownVars(schemas: any, path: Path, exclude: string[] = []): Choice[] {
  const node = path.reduce((n: any, k) => n?.properties?.[k] ?? n?.additionalProperties, schemas.inventory);
  return Object.entries<any>(node?.properties || {}).filter(([k]) => !exclude.includes(k)).map(([k, v]) => ({ value: k, description: v.markdownDescription }));
}

/** The lab's host names (all.vars.tsq_hosts), as {name: address}. */
function hostNames(inv: Inv): Record<string, string> {
  const table = inv?.all?.vars?.tsq_hosts;
  return table && typeof table === "object" && !Array.isArray(table) ? table : {};
}

/** The address a host gives (its own, its first stage's, the lab's, else its name), before the host names apply. */
function addressOf(inv: Inv, host: string): string {
  const stage = groups(inv).find((g) => g.stage && g.hosts.includes(host));
  return String(hostVars(inv, host).ansible_host ?? stage?.vars?.ansible_host ?? inv?.all?.vars?.ansible_host ?? host);
}

/** The table of the lab's host names: a name, and the address (IP or DNS name) it stands for. */
function HostNames({ value, onChange, usedBy }: {
  value: any; onChange: (v: Record<string, string> | undefined) => void; usedBy: (name: string) => string[];
}) {
  const table: Record<string, any> = value && typeof value === "object" && !Array.isArray(value) ? value : {};
  const [name, setName] = useState("");
  const [address, setAddress] = useState("");
  const put = (entries: [string, any][]) => onChange(entries.length ? Object.fromEntries(entries) : undefined);
  const taken = name.trim() in table;
  const add = () => {
    if (!name.trim() || !address.trim() || taken) return;
    put([...Object.entries(table), [name.trim(), address.trim()]]);
    setName("");
    setAddress("");
  };
  return (
    <table className="grid compact host-names">
      <thead><tr><th>{tr("Name")}</th><th>{tr("Address")}</th><th>{tr("Used by")}</th><th /></tr></thead>
      <tbody>
        {Object.entries(table).map(([k, v]) => {
          const users = usedBy(k);
          return (
            <tr key={k}>
              <td><input className="mono" defaultValue={k} onBlur={(e) => {
                const to = e.target.value.trim();
                if (!to || to === k || to in table) return void (e.target.value = k);
                put(Object.entries(table).map(([n, a]) => [n === k ? to : n, a]));
              }} title={users.length ? tr("Renaming it leaves {0} with the old name as address", users.join(", ")) : undefined} /></td>
              <td><input className={classes("mono", !String(v ?? "").trim() && "invalid")} value={v == null ? "" : String(v)} placeholder={tr("10.0.1.20 or a DNS name")}
                onChange={(e) => put(Object.entries(table).map(([n, a]) => [n, n === k ? e.target.value.trim() : a]))} /></td>
              <td className="small">{users.length ? <ItemLinks kind="host" names={users} /> : <span className="muted">{tr("no component")}</span>}</td>
              <td><button type="button" className="icon" title={users.length ? tr("Remove ({0} keep it as address: it is then looked up by DNS)", users.join(", ")) : tr("Remove")}
                onClick={() => put(Object.entries(table).filter(([n]) => n !== k))}>×</button></td>
            </tr>
          );
        })}
        <tr>
          <td><input className={classes("mono", taken && "invalid")} value={name} onChange={(e) => setName(e.target.value)} placeholder={tr("new name…")} title={taken ? tr("This name is already in the table") : undefined} /></td>
          <td><input className="mono" value={address} onChange={(e) => setAddress(e.target.value)} placeholder={tr("its address")} onKeyDown={(e) => e.key === "Enter" && add()} /></td>
          <td /><td><button type="button" className="small" disabled={!name.trim() || !address.trim() || taken} onClick={add}>{tr("add")}</button></td>
        </tr>
      </tbody>
    </table>
  );
}

function DefaultsForm({ inv, update }: { inv: Inv; update: (fn: (d: Inv) => void) => void }) {
  const { ctx, schemas } = useSession();
  const help = useInvHelp();
  const vars = inv?.all?.vars || {};
  const set = (k: string, v: any) => update((d) => setAt(d, ["all", "vars", k], v === "" ? undefined : v));
  return (
    <div>
      <h3>{tr("Defaults of every component")}</h3>
      <p className="muted">{trx("Variables under {0}: a stage or a host can redefine each of them.", <code>all.vars</code>)}</p>
      <Field label={tr("Lab description")} help={help(["all", "vars", "tsq_description"])} field="tsq_description">
        <Text multiline value={vars.tsq_description} onChange={(v) => set("tsq_description", v)} placeholder={tr("What this lab is (its own: stages and components have theirs)")} />
      </Field>
      <Field label={tr("Transport")} help={help(["all", "vars", "tsq_transport"])} field="tsq_transport">
        <Choices value={vars.tsq_transport} onChange={(v) => set("tsq_transport", v ?? undefined)} choices={transportChoices(ctx)} inherit={{ value: "ssh", from: "default" }} />
      </Field>
      <Field label={tr("Remote root")} help={help(["all", "vars", "tsq_remote_root"])} field="tsq_remote_root"><Text mono value={vars.tsq_remote_root} onChange={(v) => set("tsq_remote_root", v)} placeholder="/opt/testrun" /></Field>
      <Field label={tr("Shell")} help={help(["all", "vars", "tsq_shell"])} field="tsq_shell"><Text mono value={vars.tsq_shell} onChange={(v) => set("tsq_shell", v)} placeholder={tr("default: sh, bash, bash -l…")} /></Field>
      <Field label={tr("SSH user")} help={help(["all", "vars", "ansible_user"])} field="ansible_user"><Text value={vars.ansible_user} onChange={(v) => set("ansible_user", v)} /></Field>
      <Field label={tr("SSH key")} help={help(["all", "vars", "ansible_ssh_private_key_file"])} field="ansible_ssh_private_key_file"><Text mono value={vars.ansible_ssh_private_key_file} onChange={(v) => set("ansible_ssh_private_key_file", v)} /></Field>
      <Field label={tr("Library folders")} help={help(["all", "vars", "tsq_library"])} field="tsq_library">
        <Text mono value={(Array.isArray(vars.tsq_library) ? vars.tsq_library : vars.tsq_library ? [vars.tsq_library] : []).join(", ")}
          onChange={(v) => set("tsq_library", v ? v.split(/\s*,\s*/).filter(Boolean) : undefined)} placeholder={tr("roles/, classes/")} />
      </Field>
      <Field label={tr("Host names")} help={help(["all", "vars", "tsq_hosts"])} field="tsq_hosts" wide
        hint={tr("names a component's Address field can use: the sequencer translates them itself")}>
        <HostNames value={vars.tsq_hosts} onChange={(v) => set("tsq_hosts", v)} usedBy={(n) => allHosts(inv).filter((h) => addressOf(inv, h) === n)} />
      </Field>
      <Field label={tr("Other variables")} help={tr("Any other variable is kept, and reachable in templates as `{{ component.vars.<name> }}`. A name like `custom_grp.keyA` is a key of a group of variables, written nested in the YAML and read as `{{ component.vars.custom_grp.keyA }}`.")} wide>
        <KeyValues nested value={vars} onChange={(v) => update((d) => setAt(d, ["all", "vars"], v))} known={knownVars(schemas, ["all", "vars"], ["tsq_hosts"])}
          exclude={["tsq_transport", "tsq_remote_root", "tsq_shell", "ansible_user", "ansible_ssh_private_key_file", "tsq_library", "tsq_description", "tsq_hosts", "tsq_serial"]} />
      </Field>
    </div>
  );
}

/** A lab role: the commands it offers, with what each does and the role listing it. */
function RoleCard({ name }: { name?: string | null }) {
  const { ctx } = useSession();
  const r = name ? ctx.lab.roles?.[name] : null;
  if (!r) return null;
  return (
    <div className="type-card">
      <div><strong>{trx("role {0}", <span className="role-name">{name}</span>)}</strong> <span className="muted small">{r.chain.join(" → ")}</span></div>
      {r.description && <Markdown text={r.description} />}
      <table className="grid compact">
        <tbody>
          {Object.entries<any>(r.commands).map(([c, info]) => (
            <tr key={c}><td><code>{c}</code></td><td className="small">{info.description}</td><td className="muted small">{info.from && info.from !== name ? <OriginLink name={info.from} command={c} /> : info.from}</td></tr>
          ))}
        </tbody>
      </table>
      {!Object.keys(r.commands).length && <div className="small muted">{tr("no command: only monitored")}</div>}
    </div>
  );
}

/** A lab component of the library (or a host): what it implements, its status probe and self-test. */
function ComponentCard({ name }: { name?: string | null }) {
  const { ctx } = useSession();
  const c = name ? ctx.lab.library?.[name] : null;
  if (!c) return null;
  return (
    <div className="type-card">
      <div><strong>{trx("class {0}", name)}</strong> <span className="muted small">{c.chain.join(" → ")}</span></div>
      {c.description && <Markdown text={c.description} />}
      <table className="grid compact">
        <tbody>
          {Object.entries<any>(c.commands).map(([cmd, info]) => (
            <tr key={cmd}><td><code>{cmd}</code></td><td className="mono small">{summary(info.spec)}</td><td className="muted small">{info.from && info.from !== name ? <OriginLink name={info.from} command={c} /> : info.from}</td></tr>
          ))}
        </tbody>
      </table>
      <div className="small">{trx("state: {0}", c.status ? tr("{0} (from {1})", c.status.spec.builtin ? `built-in ${c.status.spec.builtin}` : `probe ${summary(c.status.spec.probe || {})}${c.status.spec.via ? ` via ${c.status.spec.via}` : ""}`, c.status.from) : tr("unknown (no status probe)"))}</div>
      <div className="small">{trx("self-test: {0}", c.selftest.map((x: any) => x.spec.id).join(", ") || "none")}</div>
    </div>
  );
}

/** A host as the lab resolves it: each command of its role with the implementation used and where it comes from,
 * the commands of its role it does not implement, and those it implements that its role does not list. */
function HostCard({ name, own, onOverride }: {
  name: string;
  /** its own commands (tsq_commands, as edited): those are overridden already */
  own?: Record<string, any>;
  /** override a command here, starting from the implementation the lab uses (none: a missing one) */
  onOverride?: (command: string, spec: any) => void;
}) {
  const { ctx } = useSession();
  const h = ctx.lab.components?.[name];
  if (!h) return <p className="muted small">{tr("Saved hosts are resolved here.")}</p>;
  if (h.error) return <div className="error-text">{h.error}</div>;
  const role = ctx.lab.roles?.[h.role]?.commands || {};
  return (
    <div className="type-card">
      <div><span className="muted small">{h.chain.join(" → ")}</span></div>
      {h.missing?.length > 0 && <div className="error-text">{trx("Does not implement {0}, listed by its role {1}: the lab does not load.{2}", h.missing.map((c: string) => <code key={c}>{c}</code>), <Named kind="role" name={h.role} />, onOverride && h.missing.filter((c: string) => !(own && c in own)).map((c: string) =>
          <button key={c} className="small" onClick={() => onOverride(c, undefined)}>{trx("Implement {0}", c)}</button>))}</div>}
      {h.extra?.length > 0 && <div className="warning-text">{trx("Implements {0}, which its role does not list: datapacks cannot use them.", h.extra.map((c: string) => <code key={c}>{c}</code>))}</div>}
      <table className="grid compact">
        <tbody>
          {Object.entries<any>(h.commands).map(([c, info]) => (
            <tr key={c} title={role[c]?.description}><td><code>{c}</code></td><td className="mono small">{summary(info.spec)}</td><td className="muted small">{info.from && info.from !== name ? <OriginLink name={info.from} command={c} /> : info.from}</td>
              {onOverride && <td>{own && c in own
                ? <span className="muted small">{tr("overridden here")}</span>
                : <button className="small" title={tr("Give this component its own implementation, starting from this one")} onClick={() => onOverride(c, info.spec)}>{tr("Override")}</button>}</td>}
            </tr>
          ))}
        </tbody>
      </table>
      <div className="small">{trx("state: {0}", h.status ? (h.status.builtin ? tr("built-in {0}", h.status.builtin) : tr("probe {0}{1}", summary(h.status.probe || {}), h.status.via ? ` via ${h.status.via}` : "")) : tr("unknown (no status probe)"))}</div>
      <div className="small">{trx("self-test: {0}", h.selftest?.join(", ") || "none")}</div>
    </div>
  );
}

function GroupForm({ inv, group, update, onSelect, onAdd, focusCommand }: {
  inv: Inv; group: GroupInfo; update: (fn: (d: Inv) => void) => void; onSelect: (s: Selection) => void; onAdd: () => void;
  focusCommand?: CommandRequest;
}) {
  const { ctx, schemas } = useSession();
  const help = useInvHelp();
  const varsPath = [...group.path, "vars"];
  const set = (k: string, v: any) => update((d) => setAt(d, [...varsPath, k], v === "" ? undefined : v));
  const otherHosts = allHosts(inv).filter((h) => !group.hosts.includes(h));
  const rename = (to: string) => {
    if (!to || to === group.name) return;
    update((d) => {
      const parent = getAt(d, group.path.slice(0, -1));
      const entries = Object.entries(parent);
      for (const k of Object.keys(parent)) delete parent[k];
      for (const [k, v] of entries) parent[k === group.name ? to : k] = v;
    });
    onSelect({ kind: "group", name: to });
  };
  const remove = () => {
    if (!window.confirm(tr("Delete {0} {1}? Its components stay only if another group or all.hosts lists them.", group.stage ? "stage" : "group", group.name))) return;
    update((d) => setAt(d, group.path, undefined));
    onSelect({ kind: "defaults" });
  };
  const hostsPath = [...group.path, "hosts"];
  return (
    <div>
      <div className="form-title">
        <h3>{group.stage ? tr("Stage") : tr("Group")} <InlineName value={group.name} onChange={rename} /></h3>
        <button className="small danger" onClick={remove}>{tr("Delete")}</button>
      </div>
      {group.stage && (
        <Field label={tr("Stage type")} help={help(["all", "children", "_", "vars", "tsq_stage_type"])} field="tsq_stage_type">
          <Combo value={group.vars.tsq_stage_type} onChange={(v) => set("tsq_stage_type", v ? labIdInput(v) : v)} choices={stageTypeChoices(ctx)} />
        </Field>
      )}
      <Field label={tr("Description")} help={help(["all", "children", "_", "vars", "tsq_description"])} field="tsq_description">
        <Text multiline value={getAt(inv, varsPath)?.tsq_description} onChange={(v) => set("tsq_description", v)} placeholder={tr("What this {0} is (its own: its components have theirs)", group.stage ? "stage" : "group")} />
      </Field>
      {group.stage && (
        <Field label={tr("Tags")} help={help(["all", "children", "_", "vars", "tsq_tags"])} field="tsq_tags" hint={<>{trx("its id {0} is always a tag", <code>{group.name}</code>)}</>}>
          <Tags value={getAt(inv, varsPath)?.tsq_tags} onChange={(v) => set("tsq_tags", v.length ? v : undefined)} choices={labTagChoices(ctx, "stages")} placeholder={tr("+ tag")} />
        </Field>
      )}
      <Section title={tr("Components ({0})", group.hosts.length)} help={helpText(schemas.inventory, ["all", "children", "_", "hosts"])}
        actions={<button className="small" onClick={onAdd}>{tr("+ New component")}</button>}>
        <table className="grid compact">
          <thead><tr><th>{tr("Component")}</th><th>{tr("Role")}</th><th>{tr("Extends")}</th><th>{tr("Address")}</th><th>{tr("Lock")}</th><th /></tr></thead>
          <tbody>
            {group.hosts.map((h) => {
              const v = hostVars(inv, h);
              const shared = hostPlaces(inv, h).length > 1;
              return (
                <tr key={h} className="clickable" onClick={() => onSelect({ kind: "host", name: h })}>
                  <td><strong title={h}>{v.tsq_label || h}</strong>{v.tsq_label && <span className="muted small"> {h}</span>}{shared && <span className="badge info" title={tr("listed in several groups: a shared component")}>{tr("shared")}</span>}</td>
                  <td>{(v.tsq_role || ctx.lab.components?.[h]?.role) ? <ItemLink kind="role" name={v.tsq_role || ctx.lab.components[h].role} /> : <span className="error-text">{tr("no role")}</span>}{v.tsq_role && !ctx.lab.roles?.[v.tsq_role] && <span className="error-text small">{" "}{tr("not a lab role")}</span>}{ctx.lab.components?.[h]?.missing?.length > 0 && <span className="error-text small">{" "}{trx("missing {0}", ctx.lab.components[h].missing.join(", "))}</span>}</td>
                  <td><ExtendsLink name={v.tsq_extends || ctx.lab.components?.[h]?.extends || "linux_system"} /></td>
                  <td><Address host={hostNames(inv)[addressOf(inv, h)] ?? addressOf(inv, h)} alias={addressOf(inv, h) in hostNames(inv) ? addressOf(inv, h) : ""} /></td><td>{v.tsq_lock || "exclusive"}</td>
                  <td><button className="small" onClick={(e) => {
                    e.stopPropagation();
                    update((d) => setAt(d, [...hostsPath, h], undefined));
                  }} title={tr("Take it out of this group (it stays where else it is listed)")}>{tr("Remove")}</button></td>
                </tr>
              );
            })}
          </tbody>
        </table>
        {otherHosts.length > 0 && (
          <div className="add-row">
            <Combo value="" onChange={() => {}} placeholder={tr("add an existing component (shared with its other groups)…")}
              choices={otherHosts.map((h) => ({ value: h, description: [hostVars(inv, h).tsq_label, hostRole(ctx, inv, h)].filter(Boolean).join(" · ") }))}
              onPick={(h) => update((d) => setAt(d, [...hostsPath, h], {}))} />
          </div>
        )}
      </Section>
      <CommandsEditor title={tr("Command overrides for the whole stage (tsq_commands)")} help={help(["all", "vars", "tsq_commands"])}
        value={group.vars.tsq_commands} onChange={(v) => set("tsq_commands", Object.keys(v).length ? v : undefined)} focus={focusCommand} />
      <Section title={tr("Stage variables")} help={tr("Variables of every component of the group (host variables win, key by key for a group of variables like `custom_grp.keyA`).")}>
        <KeyValues nested value={group.vars} onChange={(v) => update((d) => setAt(d, varsPath, v))} known={knownVars(schemas, ["all", "children", "_", "vars"], ["tsq_stage_type", "tsq_commands"])}
          exclude={["tsq_stage_type", "tsq_commands", "tsq_description", "tsq_tags", "tsq_serial"]} />
      </Section>
    </div>
  );
}

function InlineName({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const [v, setV] = useState(value);
  useEffect(() => setV(value), [value]);
  // an empty or taken name shows red and is not applied
  const done = () => (labIdProblem(v) ? setV(value) : onChange(v));
  return <input className={classes("inline-name", labIdProblem(v) && "invalid")} value={v} onChange={(e) => setV(labIdInput(e.target.value))} onBlur={done} onKeyDown={(e) => e.key === "Enter" && done()} key={value} />;
}

function HostForm({ inv, name, update, onRenamed, onDeleted, focusCommand }: {
  inv: Inv; name: string; update: (fn: (d: Inv) => void) => void; onRenamed: (n: string) => void; onDeleted: () => void;
  focusCommand?: CommandRequest;
}) {
  const { ctx, schemas } = useSession();
  const help = useInvHelp();
  const setHelp = useHelp();
  const path = hostVarsPath(inv, name)!;
  const vars = getAt(inv, path) || {};
  const stagesOf = groups(inv).filter((g) => g.stage && g.hosts.includes(name));
  const effective = (k: string) => vars[k] ?? stagesOf[0]?.vars?.[k] ?? inv?.all?.vars?.[k];
  // what a variable is when the host does not set it, and where that comes from
  const inheritOf = (k: string, fallback: Inherit): Inherit => stagesOf[0]?.vars?.[k] != null
    ? { value: String(stagesOf[0].vars[k]), from: tr("inherited from stage {0}", stagesOf[0].name) }
    : inv?.all?.vars?.[k] != null ? { value: String(inv.all.vars[k]), from: tr("inherited from the lab defaults") } : fallback;
  const [reach, setReach] = useState<any>(null);
  // its address: the one it gives, a name of the lab's host names standing for its address
  const names = hostNames(inv);
  const given = String(effective("ansible_host") ?? name);
  const address = names[given] ?? given;
  const set = (k: string, v: any) => update((d) => {
    const current = getAt(d, path);
    if (current == null || typeof current !== "object") setAt(d, path, {});
    setAt(d, [...path, k], v === "" ? undefined : v);
  });
  const rename = (to: string) => {
    if (!to || to === name) return;
    if (allHosts(inv).includes(to)) return alert(tr("{0} already exists", to));
    update((d) => {
      for (const p of hostPlaces(d, name)) {
        const parent = getAt(d, p.slice(0, -1));
        const entries = Object.entries(parent);
        for (const k of Object.keys(parent)) delete parent[k];
        for (const [k, v] of entries) parent[k === name ? to : k] = v;
      }
    });
    onRenamed(to);
  };
  const remove = () => {
    if (!window.confirm(tr("Delete component {0} from the inventory (from every group)?", name))) return;
    update((d) => hostPlaces(d, name).forEach((p) => setAt(d, p, undefined)));
    onDeleted();
  };
  // tsq_ssh_jump: the host its SSH login goes through (a stage group's value does not apply to that host itself)
  const jump = effective("tsq_ssh_jump") && effective("tsq_ssh_jump") !== name ? String(effective("tsq_ssh_jump")) : "";
  const check = async () => {
    setReach({ detail: "checking…" });
    const transport = effective("tsq_transport") || "ssh";
    if (jump && transport !== "local") {      // the sequencer only reaches the jump host itself
      const jv = hostVars(inv, jump), js = groups(inv).find((g) => g.stage && g.hosts.includes(jump));
      const jgiven = String(jv.ansible_host ?? js?.vars?.ansible_host ?? inv?.all?.vars?.ansible_host ?? jump);
      const r = await attempt(() => post("edit/reachability", { host: names[jgiven] ?? jgiven, port: jv.ansible_port ?? js?.vars?.ansible_port ?? inv?.all?.vars?.ansible_port ?? 22, transport }));
      setReach(r ? { ...r, detail: tr("through {0}: {1} (whether it reaches this component is not checked)", jump, r.detail) } : null);
      return;
    }
    const r = await attempt(() => post("edit/reachability", { host: address, port: effective("ansible_port") || 22, transport }));
    setReach(r || null);
  };
  const ext = effective("tsq_extends") || "";
  const host = ctx.lab.components?.[name];
  const supported: string[] = host?.role_choices ?? (ext ? ctx.lab.library?.[ext]?.roles : null) ?? [];
  const role = effective("tsq_role") || (supported.length === 1 ? supported[0] : "") || host?.role || "";
  // what the component it extends gives (a library component, or another host)
  const base = ext ? (ctx.lab.library?.[ext] || ctx.lab.components?.[ext]) : ctx.lab.library?.linux_system;
  const baseName = ext || "linux_system";
  const extendedBy = Object.keys(ctx.lab.components || {}).filter((h) => ctx.lab.components[h]?.extends === name);
  const inherited = Object.fromEntries(Object.entries<any>(base?.commands || {}).map(([k, v]) => [k, { spec: v.spec, from: v.from }]));
  const required = Object.fromEntries(Object.entries<any>(ctx.lab.roles?.[role]?.commands || {}).map(([k, v]) => [k, { description: v.description, from: v.from, params: v.params }]));
  return (
    <div>
      <div className="form-title">
        <h3>{trx("Component {0}", <InlineName value={name} onChange={rename} />)}</h3>
        <span className="muted">{stagesOf.length ? tr("in stage {0}", stagesOf.map((s) => s.name).join(", ")) : tr("ad hoc")}</span>
        <button className="small danger" onClick={remove}>{tr("Delete")}</button>
      </div>
      <Field label={tr("Label")} help={help(["all", "hosts", "_", "tsq_label"])} field="tsq_label"><Text value={vars.tsq_label} onChange={(v) => set("tsq_label", v)} placeholder={name} /></Field>
      <Field label={tr("Serial number")} help={help(["all", "hosts", "_", "tsq_serial"])} field="tsq_serial" hint={tr("optional: shown on the Infra tab and in run reports")}>
        <Text value={vars.tsq_serial == null ? undefined : String(vars.tsq_serial)} onChange={(v) => set("tsq_serial", v)} placeholder={tr("none")} /></Field>
      <Field label={tr("Description")} help={help(["all", "hosts", "_", "tsq_description"])} field="tsq_description"><Text multiline value={vars.tsq_description} onChange={(v) => set("tsq_description", v)} placeholder={tr("What this component is (its own: the stage's and the lab's are not inherited)")} /></Field>
      <Field label={tr("Picture")} help={help(["all", "hosts", "_", "tsq_icon"])} field="tsq_icon" hint={tr("how the Lab diagram draws it")}>
        <IconPicker host={name} value={vars.tsq_icon} inherited={vars.tsq_icon == null ? effective("tsq_icon") : undefined} onChange={(v) => set("tsq_icon", v)} />
      </Field>
      <Field label={tr("Wired to")} help={help(["all", "hosts", "_", "tsq_links"])} field="tsq_links"
        hint={tr("links drawn on the Lab diagram; those its commands and probe give (via, keys naming another component) are drawn without it")}>
        <LinksEditor value={vars.tsq_links} onChange={(v) => set("tsq_links", v)}
          hosts={allHosts(inv).filter((h) => h !== name).map((h) => ({ value: h, description: [hostVars(inv, h).tsq_label, hostRole(ctx, inv, h)].filter(Boolean).join(" · ") }))} />
      </Field>
      <Field label={tr("Tags")} help={help(["all", "hosts", "_", "tsq_tags"])} field="tsq_tags" hint={<>{trx("its id {0} is always a tag", <code>{name}</code>)}</>}>
        <Tags value={vars.tsq_tags} onChange={(v) => set("tsq_tags", v.length ? v : undefined)} choices={labTagChoices(ctx, "components")} placeholder={tr("+ tag")} />
      </Field>
      <Field label={tr("Address")} help={help(["all", "hosts", "_", "ansible_host"])} field="ansible_host"
        hint={<>{given in names && <span className="muted">{trx("{0} is {1} (the lab's host names){2}", <code>{given}</code>, <code>{address}</code>, reach && " · ")}</span>}
          {reach && <span className={reach.ok ? "ok-text" : reach.ok === false ? "error-text" : "muted"}>{reach.detail}</span>}</>}>
        <div className="with-button">
          <Combo mono value={vars.ansible_host} onChange={(v) => set("ansible_host", v)} placeholder={effective("ansible_host") || name}
            choices={Object.entries(names).map(([n, a]) => ({ value: n, description: String(a) }))} />
          <button className="small" onClick={check} title={tr("Whether the host answers on its SSH port (or is local)")}>{tr("Check reachability")}</button>
        </div>
      </Field>
      <Field label={tr("Extends")} help={help(["all", "hosts", "_", "tsq_extends"])} field="tsq_extends" hint={<>{tr("edit")}{" "}<ExtendsLink name={baseName} />{extendedBy.length > 0 && <>{" "}{trx("· extended by {0}", <ItemLinks kind="host" names={extendedBy} />)}</>}</>}>
        <Combo value={vars.tsq_extends} onChange={(v) => set("tsq_extends", v)} choices={componentChoices(ctx, { hosts: true, filter: (n) => n !== name })} strict
          placeholder={ext ? tr("{0} (inherited)", ext) : tr("linux_system (default)")}
          onPick={(v) => setHelp({ title: v, text: ctx.lab.library?.[v]?.description, extra: <ComponentCard name={v} /> })} />
      </Field>
      <Field label={tr("Role")} help={help(["all", "hosts", "_", "tsq_role"])} field="tsq_role"
        hint={<>{role && <>{trx("edit {0} ·", <ItemLink kind="role" name={role} />)}{" "}</>}{supported.length === 1 ? tr("the role of its class: no tsq_role needed") : supported.length > 1 ? tr("its class supports {0}: pick one", supported.join(", ")) : tr("its class lists no role: give one")}</>}>
        <Combo value={vars.tsq_role} onChange={(v) => set("tsq_role", v)} choices={supported.length ? roleChoices(ctx).filter((r) => supported.includes(r.value)) : roleChoices(ctx)} strict
          placeholder={role ? `${role} (${supported.length === 1 ? "from its class" : "inherited"})` : undefined}
          onPick={(v) => setHelp({ title: v, text: ctx.lab.roles?.[v]?.description, extra: <RoleCard name={v} /> })} />
      </Field>
      <Field label={tr("Lock")} help={help(["all", "hosts", "_", "tsq_lock"])} field="tsq_lock">
        <Choices value={vars.tsq_lock} onChange={(v) => set("tsq_lock", v ?? undefined)} inherit={inheritOf("tsq_lock", { value: "exclusive", from: "default" })} choices={[
          { value: "exclusive", description: tr("one datapack at a time (the default)") },
          { value: "shared", description: tr("several datapacks at once: a passive switch") },
          { value: "none", description: tr("never locked: the sequencer host") },
        ]} />
      </Field>
      <Field label={tr("Transport")} help={help(["all", "hosts", "_", "tsq_transport"])} field="tsq_transport">
        <Choices value={vars.tsq_transport} onChange={(v) => set("tsq_transport", v ?? undefined)} choices={transportChoices(ctx)}
          inherit={inheritOf("tsq_transport", base?.transport ? { value: base.transport, from: tr("inherited from {0}", ext || "linux_system") } : { value: "ssh", from: "default" })} />
      </Field>
      <Field label={tr("Remote root")} help={help(["all", "hosts", "_", "tsq_remote_root"])} field="tsq_remote_root">
        <Text mono value={vars.tsq_remote_root} onChange={(v) => set("tsq_remote_root", v)} placeholder={effective("tsq_remote_root") || tr("home folder")} />
      </Field>
      <Field label={tr("Shell")} help={help(["all", "hosts", "_", "tsq_shell"])} field="tsq_shell">
        <Text mono value={vars.tsq_shell} onChange={(v) => set("tsq_shell", v)} placeholder={effective("tsq_shell") ? tr("{0} (inherited)", effective("tsq_shell")) : tr("default: sh, bash, bash -l…")} />
      </Field>
      {(effective("tsq_transport") || base?.transport || "ssh") === "ssh" && (
        <Field label={tr("SSH host key")} help={help(["all", "hosts", "_", "tsq_ssh_host_key"])} field="tsq_ssh_host_key"
          hint={<>{trx("one per line, or file:<path> of a public key file; on the server: {0} ({1} on Dropbear), or {2} where it is known", <code>cat /etc/ssh/ssh_host_ed25519_key.pub</code>, <code>dropbearkey -y -f /etc/dropbear/dropbear_rsa_host_key</code>, <code>{trx("ssh-keygen -F {0}", effective("ansible_host") || name)}</code>)}</>}>
          <HostKeys value={vars.tsq_ssh_host_key} onChange={(v) => set("tsq_ssh_host_key", v)}
            inherited={vars.tsq_ssh_host_key == null ? effective("tsq_ssh_host_key") : undefined} />
        </Field>
      )}
      {(effective("tsq_transport") || base?.transport || "ssh") === "ssh" && (
        <Field label={tr("SSH jump host")} help={help(["all", "hosts", "_", "tsq_ssh_jump"])} field="tsq_ssh_jump"
          hint={jump ? trx("through {0}, like {1}: built-in commands (deploy, collect…) and custom SSH commands; not HTTP commands", <ItemLinks kind="host" names={[jump]} />, <code>ssh -J</code>)
            : tr("for built-in commands (deploy, collect…) and custom SSH commands to a component behind a stage server or a bastion")}>
          <Combo value={vars.tsq_ssh_jump} onChange={(v) => set("tsq_ssh_jump", v)} strict
            placeholder={vars.tsq_ssh_jump == null && jump ? tr("{0} (inherited)", jump) : tr("none: reached directly")}
            choices={allHosts(inv).filter((h) => h !== name).map((h) => ({ value: h, description: [hostVars(inv, h).tsq_label, hostRole(ctx, inv, h)].filter(Boolean).join(" · ") }))} />
        </Field>
      )}
      <Section title={tr("Its commands, as the lab resolves them")} collapsed={false}>
        <HostCard name={name} own={vars.tsq_commands || {}} onOverride={(c, spec) => set("tsq_commands", {
          ...(vars.tsq_commands || {}),
          [c]: spec != null ? clone(spec) : inherited[c] ? clone(inherited[c].spec) : c === "stop" ? { signal: "TERM", timeout: "10s" } : { run: "" },
        })} />
      </Section>
      <CommandsEditor title={tr("Its own command implementations (tsq_commands)")} help={help(["all", "vars", "tsq_commands"])}
        value={vars.tsq_commands} onChange={(v) => set("tsq_commands", Object.keys(v).length ? v : undefined)}
        inherited={inherited} required={role ? required : undefined} ownOnly focus={focusCommand}
        empty={tr("None: it uses the commands above. Override one there to give it its own implementation.")} />
      <div data-field="tsq_status"><StatusEditor value={vars.tsq_status} onChange={(v) => set("tsq_status", v)} inherited={base?.status ? { spec: base.status.spec ?? base.status, from: base.status.from ?? baseName } : undefined} /></div>
      <div data-field="tsq_selftest"><SelftestEditor value={vars.tsq_selftest} onChange={(v) => set("tsq_selftest", v.length ? v : undefined)} inherited={(base?.selftest || []).map((c: any) => (typeof c === "string" ? { spec: { id: c }, from: baseName } : c))} /></div>
      <Section title={tr("Other variables")} help={tr("Any variable: `ansible_user`, `ansible_port`, or your own, reachable as `{{ component.vars.<name> }}` in commands. A name like `custom_grp.keyA` is a key of a group of variables, written nested in the YAML and read as `{{ component.vars.custom_grp.keyA }}`.")}>
        <KeyValues nested value={vars} onChange={(v) => update((d) => setAt(d, path, v))} known={knownVars(schemas, ["all", "hosts", "_"])}
          exclude={["tsq_label", "tsq_serial", "tsq_description", "tsq_icon", "tsq_links", "tsq_tags", "ansible_host", "tsq_role", "tsq_extends", "tsq_lock", "tsq_transport", "tsq_remote_root", "tsq_shell", "tsq_ssh_host_key", "tsq_ssh_jump", "tsq_commands", "tsq_status", "tsq_selftest"]} />
      </Section>
    </div>
  );
}

/** Why an entry of tsq_ssh_host_key is not a public key or a SHA256 fingerprint ("" when it is), as the lab
 * loader checks it. */
export function hostKeyProblem(entry: string): string {
  const e = entry.trim();
  if (e.startsWith("SHA256:")) return /^SHA256:[A-Za-z0-9+/]{43}=?$/.test(e) ? "" : tr("not a SHA256 fingerprint, as ssh-keygen -lf prints it");
  if (e.startsWith("file:")) return /^(\/|~\/)/.test(e.slice(5).trim()) ? "" : tr("file: needs an absolute path, such as file:/run/secrets/host_key.pub");
  const parts = e.split(/\s+/);
  if (parts.length === 1 && /^(\/|~|\.\/)/.test(e)) return tr("a file path: write file:{0} for a public key file, or paste the key text (on Dropbear, dropbearkey -y -f <host key file> prints it)", e);
  const keyType = /^(ssh-|ecdsa-|sk-)[a-z0-9@.-]+$/;
  if (parts.length >= 3 && keyType.test(parts[1])) return tr("starts with a host name, as in known_hosts: keep from {0} on", parts[1]);
  if (parts.length < 2 || !keyType.test(parts[0])) return tr("neither a public key (ssh-ed25519 AAAA…) nor a SHA256: fingerprint");
  if (!/^[A-Za-z0-9+/]+={0,2}$/.test(parts[1])) return tr("the key data is not base64");
  return "";
}

/** The host keys (tsq_ssh_host_key) of a component: one per line, a string for one, a list for several. Saved
 * when the field loses focus, so new lines can be typed. */
function HostKeys({ value, onChange, inherited }: { value: any; onChange: (v: string | string[] | undefined) => void; inherited?: any }) {
  const text = (v: any) => (Array.isArray(v) ? v.join("\n") : v ?? "");
  const [draft, setDraft] = useState(text(value));
  useEffect(() => setDraft(text(value)), [JSON.stringify(value)]);
  const lines = draft.split("\n").map((l: string) => l.trim()).filter(Boolean);
  const problems = lines.map(hostKeyProblem).map((p: string, i: number) => (p ? tr("line {0}: {1}", i + 1, p) : "")).filter(Boolean);
  const commit = () => onChange(lines.length === 0 ? undefined : lines.length === 1 ? lines[0] : lines);
  return (
    <>
      <Text mono multiline value={draft} onChange={setDraft} onBlur={commit}
        placeholder={inherited ? tr("{0} (inherited)", text(inherited)) : tr("not pinned: the sequencer's known_hosts is checked")} />
      {problems.map((p: string) => <div key={p} className="error-text">{p}</div>)}
    </>
  );
}

function NewStage({ inv, onClose, onCreate }: { inv: Inv; onClose: () => void; onCreate: (draft: Inv, name: string) => void }) {
  const { ctx } = useSession();
  const stages = groups(inv).filter((g) => g.stage);
  const taken = groups(inv).map((g) => g.name);
  const [copyFrom, setCopyFrom] = useState<string>(stages[0]?.name || "");
  const source = stages.find((s) => s.name === copyFrom);
  const [name, setName] = useState(source ? nextName(source.name, taken) : freeName("stage_1", taken));
  const [type, setType] = useState(source?.vars.tsq_stage_type || stageTypeChoices(ctx)[0]?.value || "");
  const hosts = allHosts(inv);
  const plan = (source?.hosts || []).map((h) => {
    const v = hostVars(inv, h);
    const shared = v.tsq_lock === "shared" || hostPlaces(inv, h).length > 1;
    return { from: h, to: shared ? h : nextName(h, hosts), shared, role: v.tsq_role, extends: v.tsq_extends };
  });
  const [names, setNames] = useState<Record<string, string>>({});
  const create = () => {
    const draft = clone(inv);
    draft.all ||= {};
    draft.all.children ||= {};
    const group: any = { vars: { ...(source ? clone(source.vars) : {}), tsq_stage_type: type }, hosts: {} };
    for (const p of plan) {
      const to = names[p.from] || p.to;
      if (p.shared) group.hosts[to] = {};
      else {
        const v = clone(hostVars(inv, p.from));
        delete v.ansible_host;
        group.hosts[to] = v;
      }
    }
    draft.all.children[name] = group;
    onCreate(draft, name);
  };
  return (
    <Dialog title={tr("New stage")} onClose={onClose} footer={<button className="primary" disabled={!name || taken.includes(name) || !type} onClick={create}>{tr("Create the stage")}</button>}>
      <Field label={tr("Copy the components of")} help={tr("A new stage is usually a second copy of an existing one: same roles and components, other hosts. Shared components (lock `shared`, or already in several stages) are shared again, the others are copied under a new name, without their address.")}>
        <Choices value={copyFrom} onChange={(v) => {
          setCopyFrom(v || "");
          const s = stages.find((x) => x.name === v);
          if (s) {
            setName(nextName(s.name, taken));
            setType(s.vars.tsq_stage_type);
          }
        }} allowNone={tr("nothing (empty stage)")} choices={stages.map((s) => ({ value: s.name, description: `${s.vars.tsq_stage_type}: ${s.hosts.join(", ")}` }))} />
      </Field>
      <Field label={tr("Name")} error={labIdProblem(name, taken)}><Text value={name} onChange={(v) => setName(labIdInput(v))} /></Field>
      <Field name="tsq_stage_type" label={tr("Stage type")} help={tr("What datapacks ask for (`stages: {train: {type: ...}}`).")}><Combo value={type} onChange={(v) => setType(labIdInput(v))} choices={stageTypeChoices(ctx)} /></Field>
      {plan.length > 0 && (
        <table className="grid compact">
          <thead><tr><th>{tr("From")}</th><th>{tr("Role")}</th><th>{tr("Extends")}</th><th>{tr("New component")}</th></tr></thead>
          <tbody>
            {plan.map((p) => (
              <tr key={p.from}><td>{p.from}</td><td>{p.role && <Named kind="role" name={p.role} />}</td><td>{p.extends}</td>
                <td>{p.shared ? <span>{p.to} <span className="badge info">{tr("shared")}</span></span> : <input value={names[p.from] ?? p.to} className={classes(labIdProblem(names[p.from] ?? p.to) && "invalid")} onChange={(e) => setNames({ ...names, [p.from]: labIdInput(e.target.value) })} />}</td></tr>
            ))}
          </tbody>
        </table>
      )}
      {plan.length > 0 && <p className="muted small">{tr("Give each new component its address afterwards (Address field), then check its reachability.")}</p>}
    </Dialog>
  );
}

function NewHost({ inv, stage, onClose, onCreate }: { inv: Inv; stage: string | null; onClose: () => void; onCreate: (draft: Inv, name: string) => void }) {
  const { ctx } = useSession();
  const group = stage ? groups(inv).find((g) => g.name === stage) : null;
  const stageType = group?.vars.tsq_stage_type;
  const present = (group?.hosts || []).map((h) => hostRole(ctx, inv, h));
  // the roles the stages of this type (or the ad hoc components) already have first, then every other lab role
  const usual = roleChoices(ctx, stageType ? { stageType } : { adhoc: true }).filter((r) => ctx.lab.roles?.[r.value]);
  const roles = [...usual, ...roleChoices(ctx).filter((r) => !usual.some((u) => u.value === r.value))].filter((r) => !present.includes(r.value));
  const [role, setRoleState] = useState(usual.find((r) => !present.includes(r.value))?.value || "");
  // the component the other hosts with that role extend, as a start
  const usualExtends = (r: string) => Object.values<any>(ctx.lab.components || {}).find((c) => c.role === r)?.extends
    || ctx.lab.roles?.[r]?.implemented_by?.[0] || "";
  const [ext, setExt] = useState(usualExtends(role));
  const setRole = (r: string) => {
    setRoleState(r);
    setExt(usualExtends(r));
  };
  const [name, setName] = useState("");               // the user names the component (its inventory host name)
  const [host, setHost] = useState("");
  const [transport, setTransport] = useState<string | null>(null);
  const taken = allHosts(inv);
  // the transport the new host gets when it sets none: its stage's, the lab's, its component's, or ssh
  const extTransport = (ctx.lab.library?.[ext || "linux_system"] || ctx.lab.components?.[ext])?.transport;
  const newHostTransport: Inherit = group?.vars.tsq_transport != null ? { value: String(group.vars.tsq_transport), from: tr("inherited from stage {0}", group.name) }
    : inv?.all?.vars?.tsq_transport != null ? { value: String(inv.all.vars.tsq_transport), from: tr("inherited from the lab defaults") }
    : extTransport ? { value: extTransport, from: tr("inherited from {0}", ext || "linux_system") } : { value: "ssh", from: "default" };
  const create = () => {
    const draft = clone(inv);
    const vars: any = {};
    if (host) vars.ansible_host = host;
    if (ext && ext !== "linux_system") vars.tsq_extends = ext;
    const supported: string[] = ctx.lab.library?.[ext]?.roles ?? ctx.lab.components?.[ext]?.role_choices ?? [];
    if (role && !(supported.length === 1 && supported[0] === role)) vars.tsq_role = role;   // else its component's
    if (transport) vars.tsq_transport = transport;
    if (group) setAt(draft, [...group.path, "hosts", name], vars);
    else setAt(draft, ["all", "hosts", name], vars);
    onCreate(draft, name);
  };
  return (
    <Dialog title={stage ? tr("New component in stage {0}", stage) : tr("New ad hoc component")} onClose={onClose}
      footer={<button className="primary" disabled={!name || taken.includes(name)} onClick={create}>{tr("Create the component")}</button>}>
      <Field label={tr("Role")} help={(stage ? tr("A lab role: the roles the {0} stages already have come first. Unique in the stage.", stageType) : tr("A lab role. Ad hoc components are bound by role alone: `sequencer` for the analysis on the sequencer host, a simulation…")) + tr(" It gives the commands the component must implement.")}>
        <Combo value={role} onChange={setRole} choices={roles} strict />
        <RoleCard name={role} />
      </Field>
      <Field name="tsq_extends" label={tr("Extends")} help={tr("The component class it is (from the lab library, or another component of the inventory): it implements the commands of the role, and gives the status probe and the self-test. When it supports only this role, the component needs no tsq_role.")}>
        <Combo value={ext} onChange={setExt} choices={componentChoices(ctx, { hosts: true })} strict placeholder={tr("linux_system (default)")} />
        <ComponentCard name={ext} />
      </Field>
      <Field label={tr("Id")} help={tr("The component's id in the lab (its inventory host name): what runs, logs and `tsq components` show. Letters, digits, `_`, `-` and `.`.")}
        error={name ? labIdProblem(name, taken) : null}>
        <Text value={name} onChange={(v) => setName(labIdInput(v))} placeholder={tr("for example {0}", freeName(labId(role || "component"), taken))} />
      </Field>
      <Field name="ansible_host" label={tr("Address")} help={tr("IP address or host name (leave empty for localhost with the local transport).")}><Text mono value={host} onChange={setHost} /></Field>
      <Field label={tr("Transport")}><Choices value={transport} onChange={setTransport} choices={transportChoices(ctx)} inherit={newHostTransport} /></Field>
    </Dialog>
  );
}

export { VAR_KEYS };

/** What an inventory component extends (a library component, or another inventory component), as a link. */
function ExtendsLink({ name }: { name: string }) {
  const session = useSession();
  return <ItemLink kind={extendsKind(session, name)} name={name} />;
}
