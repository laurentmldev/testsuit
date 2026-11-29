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

// Setup form (sequencer README, sections 5 and 8): where the inputs come from, the slot classes with their
// inputs, and the configurations: stage slots and slots, bound by role to lab components (a lab role: their commands).
import { Fragment, useEffect, useState } from "react";
import { post } from "../api";
import { Choices, Combo, Dialog, Field, HelpIcon, helpText, IdText, KeysProvider, KeyValues, Section, Tags, Text, Toggle, type Choice } from "../fields";
import { attempt, classes, freeName, idInput, idProblem, Markdown, relPath, slug } from "../util";
import { Named } from "../kinds";
import { DictionaryDialog } from "./DictionaryDialog";
import { clone, labRoleChoices, roleChoices, slotTagChoices, stageSlotTagChoices, stageTypeChoices, useSession, useTestKeys, type Doc } from "./state";
import { FormSplit } from "./panels";
import { tr, trx } from "../i18n";

/** The inputs a lab role expects (its parents' included), each {name, type, optional, description, from}. */
function expectedInputs(ctx: any, role?: string): any[] {
  return (role && ctx.lab.roles?.[role]?.inputs) || [];
}

/** The inputs a new configuration of a slot class for that role starts with: the ones the role requires. */
function defaultInputs(ctx: any, role?: string): any[] {
  return expectedInputs(ctx, role).filter((x) => !x.optional).map((x) => ({ source: "", target: x.name, ...(x.type === "folder" ? { method: "copy" } : {}) }));
}

/** A new slot class for a role: bound to it, its standard configuration with the inputs it requires. */
function newType(ctx: any, role?: string): any {
  return { ...(role ? { role } : {}), configurations: { standard: { inputs: defaultInputs(ctx, role) } } };
}

type Sel = { kind: "general" } | { kind: "data" } | { kind: "type"; name: string } | { kind: "config"; name: string };

export function SetupForm({ doc, api }: { doc: Doc; api: { setData: (d: any) => void } }) {
  const data = doc.data || {};
  const [sel, setSel] = useState<Sel>({ kind: Object.keys(data.configurations || {}).length ? "config" : "general", name: Object.keys(data.configurations || {})[0] } as Sel);
  const [wizard, setWizard] = useState<string | null>(null);
  const update = (fn: (d: any) => void) => {
    const draft = clone(data);
    fn(draft);
    api.setData(draft);
  };
  const types: Record<string, any> = data.slot_classes || {};
  const configs: Record<string, any> = data.configurations || {};
  // the keys a setup sees are those of a test definition using it (its dictionaries, the setup's own)
  const session = useSession();
  const testdef = (session.ctx.workspace?.testdefs || []).find((t: any) => t.setup_file === doc.path)?.path;
  const keyItems = useTestKeys(session.sid, testdef, session.ctx, JSON.stringify(data.dictionaries || []));
  return (
    <KeysProvider keys={keyItems}>
    <FormSplit label={tr("Configurations and classes")} nav={<>
        <div className={classes("nav-item", sel.kind === "general" && "selected")} onClick={() => setSel({ kind: "general" })}>{tr("General")}</div>
        <div className={classes("nav-item", sel.kind === "data" && "selected")} onClick={() => setSel({ kind: "data" })}>{trx("Data repositories ({0})", (data.datarepositories || []).length)}</div>
        <div className="nav-title">{tr("Configurations")}{" "}<button className="small" onClick={() => {
          const name = freeName("configuration", Object.keys(configs));
          update((d) => {
            d.configurations ||= {};
            d.configurations[name] = { stage_slots: {}, slots: {} };
          });
          setSel({ kind: "config", name });
        }}>+</button></div>
        {Object.keys(configs).map((c) => (
          <div key={c} className={classes("nav-item", sel.kind === "config" && sel.name === c && "selected")} onClick={() => setSel({ kind: "config", name: c })}>
            <strong>{c}</strong> <span className="muted small">{trx("{0} slots", Object.keys(configs[c]?.slots || {}).length)}</span>
          </div>
        ))}
        <div className="nav-title">{tr("Slot classes")}{" "}<button className="small" onClick={() => setWizard("type")}>+</button></div>
        {Object.keys(types).map((t) => (
          <div key={t} className={classes("nav-item", sel.kind === "type" && sel.name === t && "selected")} onClick={() => setSel({ kind: "type", name: t })}>
            <strong><Named kind="slot_class" name={t} /></strong> <span className="muted small">{Object.keys(types[t]?.configurations || {}).join(", ")}</span>
          </div>
        ))}
      </>}>
      <div className="form-main">
        {sel.kind === "general" && <General doc={doc} data={data} update={update} />}
        {sel.kind === "data" && <DataRepos doc={doc} data={data} update={update} />}
        {sel.kind === "type" && types[sel.name] !== undefined && (
          <SlotClassForm doc={doc} name={sel.name} value={types[sel.name]} update={update} onRenamed={(n) => setSel({ kind: "type", name: n })} onDeleted={() => setSel({ kind: "general" })} />
        )}
        {sel.kind === "config" && configs[sel.name] !== undefined && (
          <Configuration name={sel.name} data={data} update={update} onAddFromLab={(mode) => setWizard(`lab:${mode}:${sel.name}`)}
            onOpenType={(t) => setSel({ kind: "type", name: t })} onRenamed={(n) => setSel({ kind: "config", name: n })} onDeleted={() => setSel({ kind: "general" })} />
        )}
      </div>
      {wizard === "type" && <NewSlotClass data={data} onClose={() => setWizard(null)} onCreate={(name, body) => {
        update((d) => {
          d.slot_classes ||= {};
          d.slot_classes[name] = body;
        });
        setSel({ kind: "type", name });
        setWizard(null);
      }} />}
      {wizard?.startsWith("lab:") && <FromLab data={data} initial={wizard.split(":")[1]} config={wizard.split(":").slice(2).join(":")} onClose={() => setWizard(null)} onApply={(draft) => {
        api.setData(draft);
        setWizard(null);
      }} />}
    </FormSplit>
    </KeysProvider>
  );
}

function useSetupHelp() {
  const { schemas } = useSession();
  return (path: (string | number)[]) => helpText(schemas.setup, path);
}

function General({ doc, data, update }: { doc: Doc; data: any; update: (fn: (d: any) => void) => void }) {
  const { files } = useSession();
  const help = useSetupHelp();
  const dictionaries = files.filter((f) => f.kind === "dictionary").map((f) => ({ value: relPath(doc.path, f.path), description: f.path }));
  const [dictionary, setDictionary] = useState<string | null>(null);
  return (
    <div>
      {dictionary && <DictionaryDialog fromFile={doc.path} entry={dictionary} onClose={() => setDictionary(null)} />}
      <h3>{tr("Setup")}</h3>
      <Field label={tr("Id")} help={help(["id"])}><IdText value={data.id} onChange={(v) => update((d) => (d.id = v))} /></Field>
      <Field label={tr("Name")} help={help(["name"])}><Text value={data.name} onChange={(v) => update((d) => (d.name = v || undefined))} /></Field>
      <Field label={tr("Key files")} help={help(["dictionaries"])} wide
        hint={<>{trx("Templates allowed: {0} picks a file per configuration (what a platform changes, such as addresses).", <code>{"platforms/{{ testdef.setup_config }}.yml"}</code>)}</>}>
        <Tags value={data.dictionaries} onChange={(v) => update((d) => (d.dictionaries = v.length ? v : undefined))}
          onOpen={setDictionary} openTitle={tr("View or edit this key file")}
          choices={[...dictionaries, { value: tr("platforms/{{ testdef.setup_config }}.yml"), description: tr("one file per setup configuration") }]} />
      </Field>
    </div>
  );
}

/** Where the datasets come from and where they go, resolved with the keys of a test definition using
 * this setup: refreshed a moment after each change (the form saves its file first). */
function useResolvedDatasets(sid: string, setup: string, data: any, testdef: string | null) {
  const [resolved, setResolved] = useState<any>(null);
  const signature = JSON.stringify(data.datarepositories || []) + JSON.stringify(data.dictionaries || []);
  useEffect(() => {
    const timer = setTimeout(() => {
      post(`edit/sessions/${sid}/datasets`, { setup, testdef }).then(setResolved).catch((e) => setResolved({ error: e.message, datasets: [], testdefs: [] }));
    }, 1500);
    return () => clearTimeout(timer);
  }, [sid, setup, signature, testdef]);
  return resolved;
}

function DataRepos({ doc, data, update }: { doc: Doc; data: any; update: (fn: (d: any) => void) => void }) {
  const { sid, ctx } = useSession();
  const help = useSetupHelp();
  const [testdef, setTestdef] = useState<string | null>(null);
  const resolved = useResolvedDatasets(sid, doc.path, data, testdef);
  const repos: any[] = data.datarepositories || [];
  const importers: Choice[] = (ctx.importers || []).map((i: string) => ({ value: i, description: i === "git" ? tr("a git repository: version is a tag or commit") : tr("plugin importer") }));
  const at = (i: number, j: number, k: number) => (resolved?.datasets || []).find((d: any) => d.at?.[0] === i && d.at?.[1] === j && d.at?.[2] === k);
  const repoPath = (i: number) => (resolved?.datasets || []).find((d: any) => d.at?.[0] === i)?.repository_path;
  return (
    <div>
      <h3>{tr("Data repositories")}</h3>
      <Markdown text={help(["datarepositories"])} />
      <div className="data-legend small">
        <span>{trx("{0}: where the datasets are downloaded", <strong>{tr("Repository")}</strong>)}</span>
        <span>{trx("{0}: a connector (importer) and the base path it reads", <strong>{tr("Data source")}</strong>)}</span>
        <span>{trx("{0}: a version of that source, downloaded to {1}", <strong>{tr("Dataset")}</strong>, <code>{"<repository>/<dataset id>/<version>"}</code>)}</span>
      </div>
      <p className="small muted">
        {resolved?.testdef ? <>{trx("Paths resolved with the keys of {0}{1}.", resolved.testdefs.length > 1 ? (
            <select value={resolved.testdef} onChange={(e) => setTestdef(e.target.value)}>
              {resolved.testdefs.map((t: string) => <option key={t} value={t}>{t}</option>)}
            </select>
          ) : <code>{resolved.testdef}</code>, resolved.setup_config && <>{" "}{trx("(configuration {0})", resolved.setup_config)}</>)}</>
          : resolved?.error ? <>{trx("Paths not resolved: {0}", resolved.error)}</> : resolved === null ? tr("Resolving the paths…") : null}
      </p>
      {repos.map((repo, i) => (
        <Section key={i} title={<>{tr("Repository")}{" "}{repo.id || i + 1} {repoPath(i) && <span className="muted small mono">→ {repoPath(i)}</span>}</>}
          actions={<button className="small danger" onClick={() => update((d) => d.datarepositories.splice(i, 1))}>{tr("Remove")}</button>}>
          <div className="inline-fields">
            <Field label={tr("Id")}><IdText value={repo.id} onChange={(v) => update((d) => (d.datarepositories[i].id = v))} /></Field>
            <Field label={tr("Download folder")} help={help(["datarepositories", 0, "path"]) || tr("Where the datasets of this repository are downloaded (relative to the setup file).")}>
              <Text keys mono value={repo.path} onChange={(v) => update((d) => (d.datarepositories[i].path = v))} />
            </Field>
            <Field label={tr("Purge unused after (days)")} help={help(["datarepositories", 0, "purge_after_days"]) || tr("Days after which a downloaded dataset that no datapack used is deleted (downloaded again when needed). 90 by default, 0 keeps them all.")}>
              <input type="number" min={0} placeholder="90" value={repo.purge_after_days ?? ""}
                onChange={(e) => update((d) => {
                  const v = e.target.value === "" ? NaN : Math.max(0, Math.floor(Number(e.target.value)));
                  if (Number.isNaN(v)) delete d.datarepositories[i].purge_after_days;
                  else d.datarepositories[i].purge_after_days = v;
                })} />
            </Field>
          </div>
          {repoPath(i) && <div className="resolved small">{trx("resolved: {0}", <code>{repoPath(i)}</code>)}</div>}
          {(repo.datasources || []).map((src: any, j: number) => {
            const first = (src.datasets || []).map((_: any, k: number) => at(i, j, k)).find(Boolean);
            return (
              <div key={j} className="sub-form datasource">
                <div className="sub-form-head">
                  <strong>{trx("Data source {0}", src.id || j + 1)}</strong>
                  {src.importer && <span className="badge">{src.importer}</span>}
                  <span className="muted small">{trx("{0} dataset(s)", (src.datasets || []).length)}</span>
                  <span className="spacer" />
                  <button className="small danger" onClick={() => {
                    if (!window.confirm(tr("Remove data source {0}?", src.id || j + 1))) return;
                    update((d) => d.datarepositories[i].datasources.splice(j, 1));
                  }}>{tr("Remove data source")}</button>
                </div>
                <div className="inline-fields">
                  <Field label={tr("Source id")}><IdText value={src.id} onChange={(v) => update((d) => (d.datarepositories[i].datasources[j].id = v))} /></Field>
                  <Field label={tr("Connector (importer)")} help={help(["datarepositories", 0, "datasources", 0, "importer"])}><Combo value={src.importer} onChange={(v) => update((d) => (d.datarepositories[i].datasources[j].importer = v))} choices={importers} /></Field>
                </div>
                <Field label={tr("Name")}><Text value={src.name} onChange={(v) => update((d) => (d.datarepositories[i].datasources[j].name = v || undefined))} /></Field>
                <Field label={tr("Base path")} help={help(["datarepositories", 0, "datasources", 0, "source"]) || tr("What the connector reads: a git URL, a server, a folder…")}>
                  <Text keys mono value={src.source} onChange={(v) => update((d) => (d.datarepositories[i].datasources[j].source = v))} />
                </Field>
                {first?.source && first.source !== src.source && <div className="resolved small">{trx("resolved: {0}", <code>{first.source}</code>)}</div>}
                {first?.versions_error && <div className="resolved small muted">{trx("versions not listed: {0}", first.versions_error)}</div>}
                <Field label={tr("Datasets")} wide help={tr("Each dataset is a version of the source (a git tag, a release…), downloaded to its own folder; it gives the keys `<id>.path` and `<id>.version` to the templates.")}>
                  <table className="grid compact datasets">
                    <thead><tr><th>{tr("Id")}</th><th>{tr("Version (completes the base path)")}</th><th /></tr></thead>
                    <tbody>
                      {(src.datasets || []).map((ds: any, k: number) => {
                        const r = at(i, j, k);
                        return (
                          <Fragment key={k}>
                            <tr>
                              <td><IdText value={ds.id} placeholder="id" onChange={(v) => update((d) => (d.datarepositories[i].datasources[j].datasets[k].id = v))} /></td>
                              <td className="version-cell">
                                <Combo keys mono value={ds.version || ""} placeholder={tr("version, e.g. {{ sw_version }}")}
                                  choices={(first?.versions || []).map((v: string) => ({ value: v, description: v === r?.version ? "current" : undefined }))}
                                  onChange={(v) => update((d) => (d.datarepositories[i].datasources[j].datasets[k].version = v))} />
                              </td>
                              <td><button className="icon" onClick={() => update((d) => d.datarepositories[i].datasources[j].datasets.splice(k, 1))}>×</button></td>
                            </tr>
                            <tr className="dataset-resolved">
                              <td colSpan={3} className="small">
                                {r ? (
                                  <dl>
                                    <dt>{tr("version")}</dt><dd><code>{r.version ?? "?"}</code>{r.key && <span className="muted">{" "}{trx("from key {0} in {1}", r.key, r.defined_in)}</span>}</dd>
                                    <dt>{tr("read from")}</dt><dd><code>{r.source}</code> <span className="muted">{trx("at {0}", r.version)}</span></dd>
                                    {r.local_path && <><dt>{tr("stored in")}</dt><dd><code>{r.local_path}</code> {r.imported ? <span className="badge ok">{tr("downloaded")}</span> : <span className="badge">{tr("not downloaded yet")}</span>}</dd></>}
                                  </dl>
                                ) : <span className="muted">{resolved ? tr("not resolved") : "resolving…"}</span>}
                              </td>
                            </tr>
                          </Fragment>
                        );
                      })}
                    </tbody>
                  </table>
                  <button className="small" onClick={() => update((d) => ((d.datarepositories[i].datasources[j].datasets ||= []).push({ id: "dataset", version: "" })))}>{tr("+ Dataset")}</button>
                </Field>
              </div>
            );
          })}
          <button className="small" onClick={() => update((d) => ((d.datarepositories[i].datasources ||= []).push({ id: "source", importer: "git", source: "", datasets: [] })))}>{tr("+ Data source")}</button>
        </Section>
      ))}
      <button className="small" onClick={() => update((d) => ((d.datarepositories ||= []).push({ id: "repository", path: "{{ setup.path }}/../.work/datarepo", datasources: [] })))}>{tr("+ Data repository")}</button>
    </div>
  );
}

function sourceChoices(session: ReturnType<typeof useSession>, doc: Doc, data: any): Choice[] {
  const out: Choice[] = session.files.filter((f) => f.kind === "template").map((f) => ({ value: relPath(doc.path, f.path), description: tr("template file {0}", f.path) }));
  for (const repo of data.datarepositories || [])
    for (const src of repo.datasources || [])
      for (const ds of src.datasets || []) if (ds.id) out.push({ value: `{{ ${ds.id}.path }}/`, description: tr("the folder of dataset {0} (version {1})", ds.id, ds.version) });
  out.push({ value: "{{ testdef.path }}/", description: tr("the folder of the test definition being built") });
  return out;
}

function SlotClassForm({ doc, name, value, update, onRenamed, onDeleted }: {
  doc: Doc; name: string; value: any; update: (fn: (d: any) => void) => void; onRenamed: (n: string) => void; onDeleted: () => void;
}) {
  const session = useSession();
  const help = useSetupHelp();
  const t = value || {};
  const set = (k: string, v: any) => update((d) => {
    if (v === undefined || v === "") delete d.slot_classes[name][k];
    else d.slot_classes[name][k] = v;
  });
  const usedBy = Object.entries<any>((doc.data?.configurations) || {}).flatMap(([c, cfg]) => Object.entries<any>(cfg?.slots || {}).filter(([, comp]) => comp?.slot_class === name).map(([id]) => `${id} (${c})`));
  const [newName, setNewName] = useState(name);
  useEffect(() => setNewName(name), [name]);         // another item picked, or created
  const configs: Record<string, any> = t.configurations || {};
  const sources = sourceChoices(session, doc, doc.data || {});
  const expected = expectedInputs(session.ctx, t.role);
  return (
    <div>
      <div className="form-title">
        <h3>{tr("Slot class")}{" "}<input className={classes("inline-name", newName !== name && idProblem(newName, Object.keys(doc.data.slot_classes || {})) && "invalid")} key={name} value={newName} onChange={(e) => setNewName(idInput(e.target.value))} onBlur={() => {
          if (newName === name || idProblem(newName, Object.keys(doc.data.slot_classes || {}))) return setNewName(name);
          update((d) => {
            d.slot_classes = Object.fromEntries(Object.entries(d.slot_classes).map(([k, v]) => [k === name ? newName : k, v]));
            for (const cfg of Object.values<any>(d.configurations || {})) for (const comp of Object.values<any>(cfg?.slots || {})) if (comp?.slot_class === name) comp.slot_class = newName;
          });
          onRenamed(newName);
        }} /></h3>
        <span className="muted small">{usedBy.length ? tr("used by {0}", usedBy.join(", ")) : tr("not used yet")}</span>
        <button className="small danger" onClick={() => {
          if (!window.confirm(tr("Delete slot class {0}?", name))) return;
          update((d) => delete d.slot_classes[name]);
          onDeleted();
        }}>{tr("Delete")}</button>
      </div>
      <Field label={tr("Description")} help={help(["slot_classes", "_", "description"])}><Text value={t.description} onChange={(v) => set("description", v)} /></Field>
      <Field label={tr("Lab role")} help={help(["slot_classes", "_", "role"])}
        hint={t.role ? (expected.length ? tr("expects {0}", expected.map((x) => x.name + (x.optional ? " (optional)" : "")).join(", ")) : tr("its role expects no input")) : tr("the lab role of its slots: the inputs it expects are proposed below")}>
        <Combo value={t.role} strict choices={labRoleChoices(session.ctx)} placeholder={tr("pilot, telemetry…")} onChange={(v) => update((d) => {
          const type = d.slot_classes[name];
          if (!v) delete type.role;
          else type.role = v;
          // configurations without any input yet start with what the role requires
          for (const c of Object.values<any>(type.configurations || {})) if (c && !(c.inputs || []).length) c.inputs = defaultInputs(session.ctx, v);
        })} />
      </Field>
      <Section title={tr("Inputs, by configuration")} help={help(["slot_classes", "_", "configurations"])}
        actions={<button className="small" onClick={() => set("configurations", { ...configs, [freeName("standard", Object.keys(configs))]: { inputs: defaultInputs(session.ctx, t.role) } })}>{tr("+ Configuration")}</button>}>
        {Object.entries(configs).map(([cfg, c]) => (
          <div key={cfg} className="sub-form">
            <div className="form-title">
              <strong>{cfg}</strong>
              {Object.keys(configs).length > 1 && <button className="small" onClick={() => {
                const next = { ...configs };
                delete next[cfg];
                set("configurations", next);
              }}>{tr("Remove")}</button>}
            </div>
            <Inputs doc={doc} type={name} value={c?.inputs || []} sources={sources} expected={expected} role={t.role} onChange={(inputs) => set("configurations", { ...configs, [cfg]: { ...c, inputs } })} />
          </div>
        ))}
      </Section>
      <p className="muted small">{tr("The commands of a slot come from its lab role, implemented by the lab component it is bound to: see the configurations.")}</p>
    </div>
  );
}

const METHODS: Choice[] = [
  { value: "template", description: tr("rendered with the datapack keys (Jinja2)") },
  { value: "copy", description: tr("copied as is (software, data files)") },
  { value: "generate", description: tr("produced by a generator from the source and the keys") },
];

const METHOD_HELP = tr("How the input file (or folder) is produced from its source:\n\n- **template** (default): rendered with Jinja2 and the datapack keys.\n- **copy**: copied as is (software, data files).\n- **generate**: produced by a **generator** you provide; there is no built-in one.\n\n**A generator can be a script**, given as a path relative to the **setup folder** (the folder of the setup file), so it is versioned with the setup:\n\n```yaml\n- source: templates/profile.yml\n  target: profile.bin\n  method: generate\n  generator: scripts/compile_profile.py\n  options: {step_mps: \"{{ train.pilot_profile.step_mps }}\"}\n```\n\nIt is run with 3 arguments: the source path, the target path and a JSON file of keys. `.py` runs with the sequencer's own Python, `.sh` with bash, anything else is executed directly. The JSON holds every resolved key, plus `options` (rendered) and `slot` (its id, `input_dir`, and the slots it needs). The script must write the target and exit with 0; its output, stderr included, is in the generation log.\n\n**A generator can also be a registered function**, from a plugin: `register_generator(\"name\", fn)` in its `testsuit.plugins` entry point, then `generator: name` (the registered ones are proposed in the list). The function gets `(source, target, keys, options, slot)`; the keys it reads are recorded in `datapack.yml`, which a script's are not (it gets them all).\n\nA script is the simplest; a registered function suits a generator shared by several setups, or keys that must be traced.");

function Inputs({ doc, type, value, sources, onChange, expected = [], role }: { doc: Doc; type: string; value: any[]; sources: Choice[]; onChange: (v: any[]) => void; expected?: any[]; role?: string }) {
  const { ctx } = useSession();
  const norm = (x: string) => String(x || "").replace(/\/+$/, "");
  const expectedFor = (target: string) => expected.find((x) => norm(x.name) === norm(target));
  const missing = expected.filter((x) => !value.some((inp) => norm(inp.target) === norm(x.name)));
  const [preview, setPreview] = useState<string | null>(null);
  const set = (i: number, k: string, v: any) => onChange(value.map((inp, j) => {
    if (j !== i) return inp;
    const next = { ...inp, [k]: v };
    if (v === undefined || v === "" || v === false || (k === "method" && v === "template")) delete next[k];
    return next;
  }));
  return (
    <>
      <table className="grid compact inputs">
        <thead><tr><th>{tr("Source")}</th><th>{tr("Target in the input folder")}</th><th>{trx("Method {0}", <HelpIcon title={tr("Input method")} text={METHOD_HELP} />)}</th><th /></tr></thead>
        <tbody>
          {value.map((inp, i) => (
            <tr key={i}>
              <td><Combo keys mono value={inp.source} onChange={(v) => set(i, "source", v)} choices={sources} placeholder="templates/config.yml" onPick={(v) => {
                if (!inp.target) set(i, "target", v.endsWith("/") ? "app/" : v.split("/").pop());
              }} /></td>
              <td><input className="mono" value={inp.target || ""} placeholder={tr("config.yml or app/")} onChange={(e) => set(i, "target", e.target.value)} />
                {expectedFor(inp.target) && <div className="muted small">{tr("expected by")}{" "}{role}{expectedFor(inp.target).optional ? " (optional)" : ""}
                  {expectedFor(inp.target).description && <> <HelpIcon title={tr("{0}: how to make it", inp.target)} text={expectedFor(inp.target).description} /></>}</div>}</td>
              <td>
                <select value={inp.method || "template"} onChange={(e) => set(i, "method", e.target.value)} title={METHODS.find((m) => m.value === (inp.method || "template"))?.description}>
                  {METHODS.map((m) => <option key={m.value} value={m.value}>{m.value}</option>)}
                </select>
                {inp.method === "generate" && <HelpIcon title={tr("Generator")} text={METHOD_HELP} />}
                {inp.method === "generate" && <Combo value={inp.generator} onChange={(v) => set(i, "generator", v)} placeholder={tr("generator or script.py")}
                  choices={(ctx.generators || []).map((g: string) => ({ value: g, description: tr("registered generator") }))} />}
                <Toggle value={inp.optional} onChange={(v) => set(i, "optional", v)} label="optional" />
              </td>
              <td>
                {(inp.method || "template") === "template" && !String(inp.source || "").includes("{{") && <button className="small" onClick={() => setPreview(inp.source)}>{tr("Preview")}</button>}
                <button className="icon" onClick={() => onChange(value.filter((_, j) => j !== i))}>×</button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <button className="small" onClick={() => onChange([...value, { source: "", target: "" }])}>{tr("+ Input")}</button>
      {missing.length > 0 && (
        <div className="hint-box small expected-missing">
          <div>{trx("Also expected by the role {0}:", role)}</div>
          {missing.map((x) => (
            <div key={x.name} className="expected-input">
              <code>{x.name}</code> <span className="muted">{x.type}{x.optional ? tr(", optional") : ""}</span>
              {x.description && <> <HelpIcon title={tr("{0}: how to make it", x.name)} text={x.description} /></>}
              <button className="small" onClick={() => onChange([...value, { source: "", target: x.name, ...(x.type === "folder" ? { method: "copy" } : {}) }])}>{tr("Add")}</button>
            </div>
          ))}
        </div>
      )}
      {preview && <PreviewDialog setupPath={doc.path} type={type} source={preview} onClose={() => setPreview(null)} />}
    </>
  );
}

/** Rendered template, for a test definition using this setup (the keys come from it). */
export function PreviewDialog({ setupPath, source, type, onClose }: { setupPath: string; source: string; type?: string; onClose: () => void }) {
  const { sid, ctx } = useSession();
  const testdefs = (ctx.workspace?.testdefs || []).filter((t: any) => t.setup_file === setupPath);
  const [testdef, setTestdef] = useState(testdefs[0]?.path || "");
  const [result, setResult] = useState<any>(null);
  const setupDir = setupPath.split("/").slice(0, -1).join("/");
  const path = source.startsWith("/") ? source : [setupDir, source].filter(Boolean).join("/");
  const run = async (td: string) => {
    setTestdef(td);
    const setup = (ctx.workspace?.setups || []).find((s: any) => s.path === setupPath);
    const cfg = setup?.configurations?.[testdefs.find((t: any) => t.path === td)?.setup_config];
    const slot = Object.entries<any>(cfg?.slots || {}).find(([, c]) => c.slot_class === type)?.[0];
    setResult(await attempt(() => post(`edit/sessions/${sid}/preview`, { testdef: td, source: path, slot })));
  };
  useEffect(() => {
    if (testdef) run(testdef);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  return (
    <Dialog title={tr("Preview of {0}", source)} onClose={onClose} wide>
      {!testdefs.length && <p>{tr("No test definition uses this setup yet: the keys come from a test definition. Create one first.")}</p>}
      {testdefs.length > 1 && <Field label={tr("With the keys of")}><Choices value={testdef} onChange={(v) => v && run(v)} choices={testdefs.map((t: any) => ({ value: t.path, label: t.name || t.id }))} /></Field>}
      {result && !result.ok && <pre className="error-box">{result.error}</pre>}
      {result?.ok && <>
        <p className="muted small">{trx("slot {0} · keys used: {1}", result.slot || "?", Object.keys(result.keys || {}).map((k) => <code key={k}>{k}</code>))}</p>
        <pre className="preview">{result.text}</pre>
      </>}
    </Dialog>
  );
}

function NewSlotClass({ data, onClose, onCreate }: { data: any; onClose: () => void; onCreate: (name: string, body: any) => void }) {
  const { ctx } = useSession();
  const [name, setName] = useState(freeName("my_app", Object.keys(data.slot_classes || {})));
  const [role, setRole] = useState("");
  const taken = Object.keys(data.slot_classes || {});
  return (
    <Dialog title={tr("New slot class")} onClose={onClose} footer={<button className="primary" disabled={!name || taken.includes(name)} onClick={() => onCreate(name, newType(ctx, role || undefined))}>{tr("Create")}</button>}>
      <Field label={tr("Lab role")} help={tr("The lab role of its slots: its standard configuration starts with the inputs that role requires.")} hint={role ? tr("starts with {0}", defaultInputs(ctx, role).map((x) => x.target).join(", ") || "no input") : null}>
        <Combo value={role} onChange={(v) => {
          setRole(v || "");
          if (v && (!name || name.startsWith("my_app"))) setName(freeName(`${slug(v)}_app`, taken));
        }} choices={labRoleChoices(ctx)} strict placeholder={tr("pilot, telemetry…")} />
      </Field>
      <Field label={tr("Name")} help={tr("What the slot gets as inputs in the test (`pilot_app`, `exploit`). Its commands come from the role of the slots using it.")} error={idProblem(name, taken)}><Text value={name} onChange={(v) => setName(idInput(v))} /></Field>
    </Dialog>
  );
}

/** The commands a lab role offers a slot, as a short line (each with what it does on hover). */
function RoleCommands({ role }: { role?: string }) {
  const { ctx } = useSession();
  if (!role) return null;
  const r = ctx.lab.roles?.[role];
  if (!r) return <div className="error-text small">{tr("not a lab role")}</div>;
  const cmds = Object.entries<any>(r.commands || {});
  return <div className="muted small" title={cmds.length ? tr("commands of the role {0}:\n{1}", role, cmds.map(([c, i]) => `${c}: ${i.description || ""}`).join("\n")) : undefined}>{cmds.length ? tr("{0} commands", cmds.length) : tr("no command")}</div>;
}

/** The slot class for a role: the one other slots of that role use, or a new one named after it. */
function typeForRole(data: any, role: string): string {
  for (const cfg of Object.values<any>(data.configurations || {}))
    for (const c of Object.values<any>(cfg?.slots || {}))
      if (c?.role === role && c?.slot_class && data.slot_classes?.[c.slot_class]) return c.slot_class;
  return `${slug(role)}_app`;
}

function Configuration({ name, data, update, onAddFromLab, onOpenType, onRenamed, onDeleted }: {
  name: string; data: any; update: (fn: (d: any) => void) => void; onAddFromLab: (mode: "stage" | "adhoc") => void; onOpenType: (t: string) => void;
  onRenamed: (n: string) => void; onDeleted: () => void;
}) {
  const { ctx } = useSession();
  const help = useSetupHelp();
  const cfg = data.configurations[name] || {};
  const stages: Record<string, any> = cfg.stage_slots || {};
  const comps: Record<string, any> = cfg.slots || {};
  const types: Record<string, any> = data.slot_classes || {};
  const stageType = (s: string) => (typeof stages[s] === "object" ? stages[s]?.type : stages[s]);
  const stageTags = (s: string): string[] => (typeof stages[s] === "object" ? stages[s]?.tags || [] : []);
  /** The slot's tags, offering those of the lab components it could be bound to. */
  const tagsCell = (id: string) => {
    const c = comps[id];
    const stage = c?.stage_slot && c.stage_slot in stages ? c.stage_slot : null;
    const choices = slotTagChoices(ctx, c?.role || "", stage ? stageType(stage) : null, stage ? stageTags(stage) : []);
    return <td><Tags value={c?.tags} onChange={(v) => setComp(id, "tags", v)} choices={choices} placeholder={choices.length ? tr("+ tag") : tr("no lab component fits")} /></td>;
  };
  const setComp = (id: string, k: string, v: any) => update((d) => {
    const c = d.configurations[name].slots[id];
    if (v === undefined || v === "" || (Array.isArray(v) && !v.length)) delete c[k];
    else c[k] = v;
  });
  const typeOptions: Choice[] = Object.entries(types).map(([t, def]) => ({ value: t, kind: "slot_class" as const, description: [def?.description, tr("configurations {0}", Object.keys(def?.configurations || {}).join(", "))].filter(Boolean).join(" · ") }));
  const [newName, setNewName] = useState(name);
  useEffect(() => setNewName(name), [name]);         // another item picked, or created
  const aliased = Object.entries<any>(data.configurations).some(([other, c]) => other !== name && JSON.stringify(c) === JSON.stringify(cfg));
  const addComponent = (stage: string | null) => {
    // the id is the user's: the name the test definition and its keys use for this slot
    const typed = window.prompt(tr("Id of the new slot (as the pipeline and the keys will name it):"));
    const id = slug(typed || "");
    if (!id) return;
    if (id in comps) return window.alert(tr("There is already a slot '{0}' in this configuration.", id));
    update((d) => {
      d.configurations[name].slots ||= {};
      const t = Object.keys(types)[0];
      d.configurations[name].slots[id] = { slot_class: t || "", configuration: Object.keys(types[t]?.configurations || {})[0] || "standard", ...(stage ? { stage_slot: stage } : {}), role: "" };
    });
  };
  /** The slots of one stage slot (or the ad hoc ones), with roles narrowed to its lab stage type. */
  const componentsTable = (ids: string[], stage: string | null) => {
    if (!ids.length) return <p className="muted small">{tr("No slot yet.")}</p>;
    const st = stage ? stageType(stage) : null;
    return (
      <table className="grid compact components">
        <thead><tr><th><Named kind="role" name="">{tr("Role")}</Named></th><th><Named kind="slot" name="">{tr("Slot id")}</Named></th><th>{tr("Name")}</th><th><Named kind="slot_class" name="">{tr("Class")}</Named></th><th>{tr("Configuration")}</th><th>{tr("Needs")}</th><th>{tr("Tags")}</th><th /></tr></thead>
        <tbody>
          {ids.map((id) => {
            const c = comps[id];
            const roles = roleChoices(ctx, st ? { stageType: st } : { adhoc: true });
            const typeConfigs = Object.keys(types[c?.slot_class]?.configurations || {});
            return (
              <tr key={id}>
                <td>
                  <Combo value={c?.role} onChange={(v) => setComp(id, "role", v)} choices={roles} />
                  <RoleCommands role={c?.role} />
                </td>
                <td><code><Named kind="slot" name={id} /></code>{!stage && c?.stage_slot && <div className="error-text small">{trx("stage slot '{0}' is not declared", c.stage_slot)}</div>}</td>
                <td><input value={c?.name || ""} onChange={(e) => setComp(id, "name", e.target.value)} /></td>
                <td>
                  <Combo value={c?.slot_class} onChange={(v) => setComp(id, "slot_class", v)} choices={typeOptions} strict />
                  {c?.slot_class && types[c.slot_class] && <button className="link small" onClick={() => onOpenType(c.slot_class)}>{tr("open")}</button>}
                </td>
                <td><Combo value={c?.configuration} onChange={(v) => setComp(id, "configuration", v)} choices={typeConfigs.map((x) => ({ value: x }))} strict /></td>
                <td><Tags kind="slot" value={c?.needs} onChange={(v) => setComp(id, "needs", v)} choices={Object.keys(comps).filter((x) => x !== id).map((x) => ({ value: x }))} placeholder="+" /></td>
                {tagsCell(id)}
                <td><button className="icon" onClick={() => update((d) => delete d.configurations[name].slots[id])}>×</button></td>
              </tr>
            );
          })}
        </tbody>
      </table>
    );
  };
  /** A stage_slot's slots: one row per role its lab stages offer, ticked when the test uses it, and one more
   * row per further slot of that role (a stage can have several components of a role: each slot gets its own).
   * Ticking adds a slot for that role (with a slot class for its inputs), unticking removes that slot. Slots of
   * the stage slot with another role (one a lab role extends, or none of the lab) follow. */
  const stageTable = (stage: string) => {
    const st = stageType(stage);
    const labRoles: string[] = Object.keys(ctx.lab.stage_type_roles?.[st] || {});
    const counts: Record<string, number> = ctx.lab.stage_type_role_counts?.[st] || {};
    const inStage = Object.keys(comps).filter((id) => comps[id]?.stage_slot === stage);
    const ofRole = (r: string) => inStage.filter((id) => comps[id]?.role === r);
    const others = inStage.filter((id) => !labRoles.includes(comps[id]?.role));
    const tick = (role: string, on: boolean, slot?: string) => update((d) => {
      const c = d.configurations[name];
      c.slots ||= {};
      if (!on) {
        if (slot) delete c.slots[slot];
        return;
      }
      d.slot_classes ||= {};
      const t = typeForRole(d, role);
      d.slot_classes[t] ||= newType(ctx, role);
      const id = freeName(slug(role), Object.keys(c.slots));
      c.slots[id] = { name: role, slot_class: t, configuration: Object.keys(d.slot_classes[t].configurations || { standard: 1 })[0], stage_slot: stage, role };
    });
    const cells = (id: string) => {
      const c = comps[id];
      return (
        <>
          <td><code><Named kind="slot" name={id} /></code></td>
          <td><input value={c?.name || ""} onChange={(e) => setComp(id, "name", e.target.value)} /></td>
          <td>
            <Combo value={c?.slot_class} onChange={(v) => setComp(id, "slot_class", v)} choices={typeOptions} strict />
            {c?.slot_class && types[c.slot_class] && <button className="link small" onClick={() => onOpenType(c.slot_class)}>{tr("open")}</button>}
          </td>
          <td><Combo value={c?.configuration} onChange={(v) => setComp(id, "configuration", v)} choices={Object.keys(types[c?.slot_class]?.configurations || {}).map((x) => ({ value: x }))} strict /></td>
          <td><Tags kind="slot" value={c?.needs} onChange={(v) => setComp(id, "needs", v)} choices={Object.keys(comps).filter((x) => x !== id).map((x) => ({ value: x }))} placeholder="+" /></td>
          {tagsCell(id)}
        </>
      );
    };
    if (!labRoles.length && !others.length) return <p className="muted small">{tr("No lab stage of this type, so no role to pick.")}</p>;
    return (
      <table className="grid compact components">
        <thead><tr><th className="tick" /><th><Named kind="role" name="">{tr("Role")}</Named></th><th><Named kind="slot" name="">{tr("Slot id")}</Named></th><th>{tr("Name")}</th><th><Named kind="slot_class" name="">{tr("Class")}</Named></th><th>{tr("Configuration")}</th><th>{tr("Needs")}</th><th>{tr("Tags")}</th></tr></thead>
        <tbody>
          {labRoles.map((role) => {
            const ids = ofRole(role);
            const max = counts[role] || 1;
            if (!ids.length) return (
              <tr key={role} className="unused">
                <td className="tick"><input type="checkbox" checked={false} title={tr("tick to use it")} onChange={() => tick(role, true)} /></td>
                <td><Named kind="role" name={role} /><RoleCommands role={role} /></td>
                <td colSpan={6} className="muted small">{tr("not used by this test")}</td>
              </tr>
            );
            return ids.map((id, i) => (
              <tr key={id}>
                <td className="tick"><input type="checkbox" checked title={tr("the test uses it: untick to drop it")} onChange={() => tick(role, false, id)} /></td>
                <td>
                  <Named kind="role" name={role} />{i === 0 && <RoleCommands role={role} />}
                  {i === ids.length - 1 && ids.length < max && <button className="link small" title={tr("the {0} stages have up to {1} components for this role", st, max)} onClick={() => tick(role, true)}>{trx("+ another {0}", role)}</button>}
                  {i >= max && <div className="error-text small">{tr("the {0} stages have at most {1}", st, max)}</div>}
                </td>
                {cells(id)}
              </tr>
            ));
          })}
          {others.map((id) => (
            <tr key={id}>
              <td className="tick"><button className="icon" title="remove" onClick={() => update((d) => delete d.configurations[name].slots[id])}>×</button></td>
              <td>
                <Combo value={comps[id]?.role} onChange={(v) => setComp(id, "role", v)} choices={roleChoices(ctx, { stageType: st })} />
                {!(comps[id]?.role && counts[comps[id].role]) && <div className="error-text small">{comps[id]?.role ? tr("no lab stage of this type has this role") : tr("no role")}</div>}
              </td>
              {cells(id)}
            </tr>
          ))}
        </tbody>
      </table>
    );
  };
  return (
    <div>
      <div className="form-title">
        <h3>{tr("Configuration")}{" "}<input className={classes("inline-name", newName !== name && idProblem(newName, Object.keys(data.configurations)) && "invalid")} key={name} value={newName} onChange={(e) => setNewName(idInput(e.target.value))} onBlur={() => {
          if (newName === name || idProblem(newName, Object.keys(data.configurations))) return setNewName(name);
          update((d) => (d.configurations = Object.fromEntries(Object.entries(d.configurations).map(([k, v]) => [k === name ? newName : k, v]))));
          onRenamed(newName);
        }} /></h3>
        <button className="small" onClick={() => {
          const copy = freeName(`${name}_copy`, Object.keys(data.configurations));
          update((d) => (d.configurations[copy] = clone(cfg)));
          onRenamed(copy);
        }}>{tr("Duplicate")}</button>
        <button className="small danger" onClick={() => {
          if (!window.confirm(tr("Delete configuration {0}?", name))) return;
          update((d) => delete d.configurations[name]);
          onDeleted();
        }}>{tr("Delete")}</button>
      </div>
      {aliased && <div className="hint-box small">{tr("Same contents as another configuration (likely a YAML alias): changing it here gives it a copy of its own.")}</div>}
      <Markdown text={help(["configurations", "_"])} className="muted" />
      <Section title={tr("Stage slots")} help={help(["configurations", "_", "stage_slots"])}
        actions={<button className="small primary" onClick={() => onAddFromLab("stage")}>{tr("Add from the lab…")}</button>}>
        {!Object.keys(stages).length && <p className="muted small">{tr("No stage slot: the test only uses ad hoc slots.")}</p>}
        {Object.keys(stages).map((s) => {
          const st = stageType(s);   // one fold per stage slot, with its slots
          const inStage = Object.keys(comps).filter((id) => comps[id]?.stage_slot === s);
          return (
            <Section key={s} title={<><code><Named kind="stage_slot" name={s} /></code> <span className="muted small">{st ? <Named kind="stage_type" name={st} /> : tr("no lab stage type")} · {inStage.length}{" "}{tr("slot")}{inStage.length === 1 ? "" : "s"}</span></>}
              actions={<button className="small danger" onClick={() => {
                if (inStage.length && !window.confirm(tr("Remove stage_slot {0} and its slots {1}?", s, inStage.join(", ")))) return;
                update((d) => {
                  delete d.configurations[name].stage_slots[s];
                  for (const id of inStage) delete d.configurations[name].slots[id];
                });
              }}>{tr("Remove")}</button>}>
              <Field name="type" label={tr("Lab stage type")} help={tr("Bound at run time to any free lab stage of this type: its slots to the lab components of that stage.")}>
                <Combo value={st} onChange={(v) => update((d) => {
                  const cur = d.configurations[name].stage_slots[s];
                  d.configurations[name].stage_slots[s] = { ...(typeof cur === "object" && cur ? cur : {}), type: v };
                })} choices={stageTypeChoices(ctx)} />
                {!ctx.lab.stage_type_roles?.[st] && <div className="error-text small">{tr("no lab stage of this type")}</div>}
              </Field>
              <Field name="tags" label={tr("Tags")} help={tr("Tags the lab stage must have (`tsq_tags` of the stage, its id being one): routes the stage slot to given stages.")}>
                <Tags value={stageTags(s)} placeholder={tr("+ tag")} choices={stageSlotTagChoices(ctx, st)} onChange={(v) => update((d) => {
                  const cur = d.configurations[name].stage_slots[s];
                  const obj = typeof cur === "object" && cur ? { ...cur } : { type: cur };
                  if (v.length) obj.tags = v; else delete obj.tags;
                  d.configurations[name].stage_slots[s] = obj;
                })} />
              </Field>
              {stageTable(s)}
            </Section>
          );
        })}
        <button className="small" onClick={() => update((d) => {
          // a new stage_slot uses every role of its lab stages: untick the ones the test does not need
          const c = d.configurations[name];
          c.stage_slots ||= {};
          c.slots ||= {};
          d.slot_classes ||= {};
          const type = stageTypeChoices(ctx)[0]?.value || "";
          const stage = freeName(slug(type || "stage_slot"), Object.keys(stages));
          c.stage_slots[stage] = { type };
          for (const role of Object.keys(ctx.lab.stage_type_roles?.[type] || {})) {
            const t = typeForRole(d, role);
            d.slot_classes[t] ||= newType(ctx, role);
            const id = freeName(slug(role), Object.keys(c.slots));
            c.slots[id] = { name: role, slot_class: t, configuration: Object.keys(d.slot_classes[t].configurations || { standard: 1 })[0], stage_slot: stage, role };
          }
        })}>{tr("+ Stage slot")}</button>
      </Section>
      <Section title={tr("Ad hoc slots")} help={help(["configurations", "_", "slots"])}
        actions={<button className="small" onClick={() => onAddFromLab("adhoc")}>{tr("Add from the lab…")}</button>}>
        {componentsTable(Object.keys(comps).filter((id) => !comps[id]?.stage_slot || !(comps[id].stage_slot in stages)), null)}
        <button className="small" onClick={() => addComponent(null)}>{tr("+ Slot")}</button>
      </Section>
      <Section title={tr("Other keys")} collapsed>
        <KeyValues value={cfg} onChange={(v) => update((d) => (d.configurations[name] = v))} exclude={["stage_slots", "slots"]} />
      </Section>
    </div>
  );
}

/** Adds a stage slot of a lab stage type and a slot per role, with a slot class for each one's inputs. */
function FromLab({ data, config, initial, onClose, onApply }: { data: any; config: string; initial?: string; onClose: () => void; onApply: (draft: any) => void }) {
  const { ctx } = useSession();
  const stageTypes = Object.keys(ctx.lab.stage_type_roles || {});
  const [mode, setMode] = useState<string>(initial === "stage" && stageTypes.length ? "stage" : "adhoc");
  const [stageType, setStageType] = useState(stageTypes[0] || "");
  const cfg = data.configurations?.[config] || {};
  const [logical, setLogical] = useState(freeName(slug(stageTypes[0] || "stage_slot"), Object.keys(cfg.stage_slots || {})));
  const roles: string[] = Object.keys((mode === "stage" ? ctx.lab.stage_type_roles?.[stageType] : ctx.lab.adhoc_roles) || {});
  const existing = new Set(Object.values<any>(cfg.slots || {}).filter((c) => (mode === "stage" ? c?.stage_slot === logical : !c?.stage_slot)).map((c) => c?.role));
  const [picked, setPicked] = useState<Record<string, boolean>>({});
  const isPicked = (r: string) => picked[r] ?? (!existing.has(r) && (mode === "stage" || r !== "sequencer"));
  const types: Record<string, any> = data.slot_classes || {};
  const apply = () => {
    const draft = clone(data);
    draft.configurations ||= {};
    draft.configurations[config] ||= {};
    const c = draft.configurations[config];
    c.slots ||= {};
    if (mode === "stage") {
      c.stage_slots ||= {};
      c.stage_slots[logical] = { type: stageType };
    }
    draft.slot_classes ||= {};
    for (const role of roles) {
      if (!isPicked(role)) continue;
      const t = typeForRole(draft, role);
      draft.slot_classes[t] ||= { configurations: { standard: { inputs: [] } } };
      const id = freeName(slug(role), Object.keys(c.slots));
      c.slots[id] = { name: role, slot_class: t, configuration: Object.keys(draft.slot_classes[t].configurations || { standard: 1 })[0], ...(mode === "stage" ? { stage_slot: logical } : {}), role };
    }
    onApply(draft);
  };
  return (
    <Dialog title={tr("Add slots from the lab to {0}", config)} onClose={onClose} wide footer={<button className="primary" onClick={apply} disabled={!roles.some((r) => isPicked(r))}>{tr("Add them")}</button>}>
      <Field label={tr("From")}><Choices value={mode} onChange={(v) => v && setMode(v)} choices={[
        { value: "stage", label: tr("a lab stage type"), description: tr("a stage slot, bound at run time to any free lab stage of that type, with a slot per role") },
        { value: "adhoc", label: tr("ad hoc slots"), description: tr("slots in no stage slot, bound by role to ad hoc lab components: simulations, the sequencer host for the analysis") },
      ]} /></Field>
      {mode === "stage" && (
        <>
          <Field label={tr("Lab stage type")}><Choices value={stageType} onChange={(v) => {
            if (!v) return;
            setStageType(v);
            setLogical(freeName(slug(v), Object.keys(cfg.stage_slots || {})));
          }} choices={stageTypeChoices(ctx).filter((c) => stageTypes.includes(c.value))} /></Field>
          <Field label={tr("Stage slot id")} help={tr("The name the pipeline phases use (`stage_slots: [train]`).")}><Text value={logical} onChange={(v) => setLogical(idInput(v))} invalid={!!idProblem(logical)} /></Field>
        </>
      )}
      <table className="grid compact">
        <thead><tr><th /><th>{tr("Role")}</th><th>{tr("Slot class")}</th></tr></thead>
        <tbody>
          {roles.map((role) => (
            <tr key={role}>
              <td><input type="checkbox" checked={isPicked(role)} onChange={(e) => setPicked({ ...picked, [role]: e.target.checked })} /></td>
              <td><Named kind="role" name={role} />{existing.has(role) && <span className="muted small">{" "}{tr("(already there)")}</span>}<RoleCommands role={role} /></td>
              <td><code><Named kind="slot_class" name={typeForRole(data, role)} /></code>{!types[typeForRole(data, role)] && <span className="muted small">{" "}{tr("new")}</span>}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="muted small">{trx("New slot classes get a {0} configuration without inputs: add the files each slot needs in its class afterwards.", <code>standard</code>)}</p>
    </Dialog>
  );
}
