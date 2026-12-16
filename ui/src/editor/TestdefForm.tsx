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

// Test definition form (sequencer README, section 8.3): what it is, the setup configuration it uses and its
// key files. The pipeline itself has its own view (PipelineEditor).
import { Named } from "../kinds";
import { useMemo, useState } from "react";
import { useResource } from "../api";
import { Combo, Field, helpText, Section, Tags, Text, type Choice } from "../fields";
import { joinPath, Markdown, relPath } from "../util";
import { DictionaryDialog } from "./DictionaryDialog";
import { DescriptionPreview } from "../description";
import { clone, useSession, type Doc } from "./state";
import { tr, trx } from "../i18n";

export function TestdefForm({ doc, api }: { doc: Doc; api: { setData: (d: any) => void } }) {
  const { sid, ctx, schemas, files, open } = useSession();
  const data = doc.data || {};
  const help = (f: string) => helpText(schemas.testdef, [f]);
  const set = (k: string, v: any) => {
    const next = clone(data);
    if (v === undefined || v === "" || (Array.isArray(v) && !v.length)) delete next[k];
    else next[k] = v;
    api.setData(next);
  };
  const setups: any[] = ctx.workspace?.setups || [];
  const setupPath = data.setup_file ? joinPath(doc.path, data.setup_file) : null;
  const setup = setups.find((s) => s.path === setupPath);
  const setupChoices: Choice[] = setups.map((s) => ({
    value: relPath(doc.path, s.path),
    label: relPath(doc.path, s.path),
    description: tr("{0} · configurations {1}", s.name || s.id || s.path, Object.keys(s.configurations).join(", ") || "none"),
  }));
  const configChoices: Choice[] = Object.entries<any>(setup?.configurations || {}).map(([name, c]) => ({
    value: name,
    description: tr("stage_slots {0} · slots {1}", Object.entries<any>(c.stage_slots || {}).map(([s, t]) => `${s} (${t})`).join(", ") || "none", Object.keys(c.slots || {}).join(", ") || "none"),
  }));
  const config = setup?.configurations?.[data.setup_config];
  const dictChoices: Choice[] = files.filter((f) => f.kind === "dictionary").map((f) => ({ value: relPath(doc.path, f.path), description: f.path }));
  const [dictionary, setDictionary] = useState<string | null>(null);
  // the Markdown files of the session, for the description document
  const mdChoices: Choice[] = files.filter((f) => /\.(md|markdown)$/i.test(f.path)).map((f) => ({ value: relPath(doc.path, f.path), description: f.path }));
  const descriptionPath = data.description_file ? joinPath(doc.path, data.description_file) : null;
  const [previewKey, setPreviewKey] = useState(0);
  // every requirement of the sources, for the quick search of the Requirements field
  const reqSearch = useResource<any>(`edit/sessions/${sid}/requirements/search?path=${encodeURIComponent(doc.path)}`);
  const reqChoices: Choice[] = useMemo(() => (reqSearch.data?.items || []).map((r: any) => ({
    value: r.key, label: r.title ? `${r.key} · ${r.title}` : r.key, group: r.path || undefined,
    description: r.status || undefined,
  })), [reqSearch.data]);
  const usedIds = (ctx.workspace?.testdefs || []).filter((t: any) => t.path !== doc.path).map((t: any) => t.id);
  return (
    <div className="form pad">
      {dictionary && <DictionaryDialog fromFile={doc.path} entry={dictionary} onClose={() => setDictionary(null)} />}
      <Section title={tr("Test definition")}>
        <Field label={tr("Id")} help={help("id")} error={usedIds.includes(data.id) ? tr("another test definition has this id") : null}>
          <Text mono value={data.id} onChange={(v) => set("id", v)} />
        </Field>
        <Field label={tr("Name")} help={help("name")}><Text value={data.name} onChange={(v) => set("name", v)} /></Field>
        <Field label={tr("Description")} help={help("description")} wide><Text multiline value={data.description} onChange={(v) => set("description", v)} /></Field>
      </Section>
      <Section title={tr("Description document")} collapsed={!data.description_file}
        help={tr("A Markdown file that describes the test.\n\n- Rendered with the keys at generation.\n- Shipped in the datapack with the pictures, files and documents it shows.\n- Shown on the Datapacks page, the Run page and in the run report.")}
        actions={data.description_file ? <button className="small" onClick={() => setPreviewKey((n) => n + 1)} title={tr("Render it again, as saved")}>{tr("Refresh")}</button> : undefined}>
        <Field label={tr("Description file")} help={help("description_file")} wide
          error={descriptionPath && !files.some((f) => f.path === descriptionPath) ? tr("no file at this path in the session") : null}>
          <Combo mono value={data.description_file} onChange={(v) => set("description_file", v)} choices={mdChoices} />
          {descriptionPath && files.some((f) => f.path === descriptionPath) && <button className="link small" onClick={() => open(descriptionPath)}>{trx("open {0}", descriptionPath)}</button>}
        </Field>
        {data.description_file && <DescriptionPreview key={`${data.description_file}|${previewKey}`} sid={sid} testdef={doc.path} />}
      </Section>
      <Section title={tr("Setup")} help={tr("The setup says which stage slots and slots the test needs; the configuration picks one of its sets.")}>
        <Field label={tr("Setup file")} help={help("setup_file")} error={data.setup_file && !setup ? tr("no setup at this path in the session") : null}>
          <Combo mono value={data.setup_file} onChange={(v) => set("setup_file", v)} choices={setupChoices} strict
            onPick={(v) => {
              const s = setups.find((x) => x.path === joinPath(doc.path, v));
              const configs = Object.keys(s?.configurations || {});
              const next = clone(data);
              next.setup_file = v;
              if (!configs.includes(next.setup_config) && configs.length) next.setup_config = configs[0];
              api.setData(next);
            }} />
          {setup && <button className="link small" onClick={() => open(setup.path)}>{trx("open {0}", setup.path)}</button>}
        </Field>
        <Field label={tr("Configuration")} help={help("setup_config")}
          error={setup && data.setup_config && !config ? tr("not a configuration of {0}", setup.id || setup.path) : null}>
          <Combo value={data.setup_config} onChange={(v) => set("setup_config", v)} choices={configChoices} strict={!!setup} />
        </Field>
        {config && (
          <table className="grid compact">
            <thead><tr><th>{tr("Slot")}</th><th>{tr("Slot class")}</th><th>{tr("Configuration")}</th><th>{tr("Stage slot")}</th><th>{tr("Role")}</th><th>{tr("Needs")}</th></tr></thead>
            <tbody>
              {Object.entries<any>(config.slots || {}).map(([id, c]) => (
                <tr key={id}>
                  <td><code>{id}</code> <span className="muted small">{c.name}</span></td>
                  <td>{c.slot_class}</td><td>{c.configuration}</td>
                  <td>{c.stage_slot ? `${c.stage_slot} (${config.stage_slots?.[c.stage_slot] || "?"})` : <span className="muted">{tr("ad hoc")}</span>}</td>
                  <td>{c.role && <Named kind="role" name={c.role} />}</td><td className="small">{(c.needs || []).join(", ")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Section>
      <Section title={tr("Key files")} collapsed={!data.dictionaries?.length}
        help={tr("YAML files whose keys the templates and commands use, on top of those of the setup: `{{ section.key }}`. A later file overrides an earlier one.")}>
        <Field label={tr("Dictionaries")} help={help("dictionaries")}><Tags value={data.dictionaries} onChange={(v) => set("dictionaries", v)} choices={dictChoices}
          onOpen={setDictionary} openTitle={tr("View or edit this key file")} /></Field>
      </Section>
      <Section title={tr("Requirements")} collapsed={!(Array.isArray(data.reqs) ? data.reqs.length : data.reqs)}
        help={tr("Requirements the test verifies, `[<source>:]<id>[@<version>]`, from the sources of `requirements.yml` at the root of the tests repository.\n\n- A requirement listed here is verified by the run verdict.\n- A check of the criteria can list its own (`reqs`).\n- Unknown, deleted or rejected ones are problems: they fail the generation unless forced.")}>
        <Field label={tr("Requirements")} help={help("reqs")}
          hint={reqSearch.data && (reqSearch.data.sources_file
            ? <>{trx("{0} requirement(s) from {1}: click the field and type an id, a title or a path{2}", reqSearch.data.items.length, <code>{reqSearch.data.sources_file}</code>, reqSearch.data.errors?.length ? <span className="bad-text"> · {reqSearch.data.errors.join("; ")}</span> : null)}</>
            : <>{trx("No {0} in this repository yet.", <code>requirements.yml</code>)}</>)}>
          <Tags value={Array.isArray(data.reqs) ? data.reqs : data.reqs ? [String(data.reqs)] : []} onChange={(v) => set("reqs", v)}
            placeholder={tr("search: id, title or path…")} choices={reqChoices} />
        </Field>
      </Section>
      <Section title={tr("Keys given at each generation")} collapsed={!Object.keys(data.user_keys || {}).length}
        help={tr("Keys the user gives each time a datapack is generated: free text, or one of a list of choices.\n\n- Given with `datapack --set name=value`, or in the Generate form (a field each).\n- No dictionary defines them.\n- The generation refuses to start without them.")}>
        <UserKeys value={data.user_keys || {}} onChange={(v) => set("user_keys", Object.keys(v).length ? v : undefined)} />
      </Section>
      <Section title={tr("Pipeline")}>
        <Markdown text={tr("{0} phase(s): {1}. Open the **Pipeline** view above to edit it as a graph.", (data.pipeline?.phases || []).length, (data.pipeline?.phases || []).map((p: any) => `\`${p.id}\``).join(", ") || "none yet")} />
      </Section>
    </div>
  );
}

function UserKeys({ value, onChange }: { value: Record<string, any>; onChange: (v: Record<string, any>) => void }) {
  const entries = Object.entries<any>(value);
  const [name, setName] = useState("");
  const update = (key: string, patch: any) => {
    const spec = { ...(value[key] || {}), ...patch };
    for (const k of Object.keys(spec)) if (spec[k] === undefined || spec[k] === "" || (Array.isArray(spec[k]) && !spec[k].length)) delete spec[k];
    onChange({ ...value, [key]: spec });
  };
  const bad = name && !/^[A-Za-z_]\w*(\.\w+)*$/.test(name) ? tr("not a key name (name, or name.sub)") : name in value ? tr("already declared") : null;
  return (
    <div className="user-keys">
      {entries.length > 0 && (
        <table className="grid compact">
          <thead><tr><th>{tr("Key")}</th><th>{tr("Description")}</th><th>{tr("Choices (none: free text)")}</th><th /></tr></thead>
          <tbody>
            {entries.map(([key, spec]) => (
              <tr key={key}>
                <td><code>{key}</code></td>
                <td><Text value={spec?.description} onChange={(v) => update(key, { description: v })} /></td>
                <td><Tags value={(spec?.choices || []).map(String)} onChange={(v) => update(key, { choices: v })} /></td>
                <td><button className="icon" title={tr("Remove")} onClick={() => onChange(Object.fromEntries(entries.filter(([k]) => k !== key)))}>×</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <div className="row">
        <input className="mono" placeholder={tr("key (name.sub)")} value={name} onChange={(e) => setName(e.target.value.trim())} />
        <button className="small" disabled={!name || !!bad} onClick={() => { onChange({ ...value, [name]: {} }); setName(""); }}>{tr("Declare")}</button>
        {bad && <span className="bad-text small">{bad}</span>}
      </div>
    </div>
  );
}
