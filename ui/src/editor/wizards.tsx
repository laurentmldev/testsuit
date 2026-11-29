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

// "+ New…" (sequencer README, section 13.2): new files that start from what the lab and the workspace already
// have, so that a test definition comes with a pipeline that drives the slots of its setup.
import { useMemo, useState } from "react";
import { Choices, Combo, Dialog, Field, Text, type Choice } from "../fields";
import { attempt, Markdown, relPath, slug } from "../util";
import { createFile } from "./Session";
import { useSession } from "./state";
import { tr, trx } from "../i18n";

type Kind = "testdef" | "setup" | "library" | "subpipelines" | "dictionary" | "template";

const KINDS: Record<Kind, { label: string; description: string; lab?: boolean; workspace?: boolean }> = {
  testdef: { label: tr("Test definition"), description: tr("a test, from a setup configuration, with a starting pipeline"), workspace: true },
  setup: { label: tr("Setup"), description: tr("the slots a family of tests needs and their inputs"), workspace: true },
  subpipelines: { label: tr("Shared sub-pipelines"), description: tr("steps used by several test definitions"), workspace: true },
  dictionary: { label: tr("Key file"), description: tr("keys for the templates and commands"), workspace: true },
  template: { label: tr("Template"), description: tr("an input file rendered with the keys"), workspace: true },
  library: { label: tr("Lab roles and classes"), description: tr("a file of the lab library: roles (the commands offered) and component classes (their implementations)"), lab: true },
};

/** A starting pipeline for a setup configuration: deploy and start the components in the order of their
 * needs, wait until they are ready, run, then stop them and collect their outputs in finally. */
export function starterPipeline(setup: any, configName: string, ctx: any): any {
  const cfg = { stage_slots: {}, slots: {}, ...(setup.configurations[configName] || {}) };
  const labRoles = ctx.lab.roles || {};
  const comps = Object.entries<any>(cfg.slots);
  // the commands of a slot: those its lab role offers
  const has = (id: string, cmd: string) => Object.keys(labRoles[cfg.slots[id]?.role || ""]?.commands || {}).includes(cmd);
  const steps: any[] = [];
  const started: Record<string, string> = {};
  const order: string[] = [];
  const visit = (id: string, seen: Set<string>) => {
    if (order.includes(id) || seen.has(id) || !cfg.slots[id]) return;
    seen.add(id);
    for (const n of cfg.slots[id].needs || []) visit(n, seen);
    order.push(id);
  };
  for (const [id] of comps) visit(id, new Set());
  for (const id of order) {
    const needs = (cfg.slots[id].needs || []).map((n: string) => started[n]).filter(Boolean);
    let last: string | null = null;
    if (has(id, "deploy")) {
      steps.push({ id: `deploy_${id}`, slot: id, do: "deploy" });
      last = `deploy_${id}`;
    }
    if (has(id, "start")) {
      steps.push({ id: `start_${id}`, slot: id, do: "start", ...((last || needs.length) ? { needs: [...(last ? [last] : []), ...needs] } : {}) });
      last = `start_${id}`;
      if (has(id, "ready")) {
        steps.push({ id: `ready_${id}`, slot: id, do: "ready", needs: [last] });
        last = `ready_${id}`;
      }
    }
    if (last) started[id] = last;
  }
  const ends = Object.values(started).filter((s) => !steps.some((x) => (x.needs || []).includes(s)));
  steps.push({ id: "scenario", delay: "60s", ...(ends.length ? { needs: ends } : {}) });
  const fin: any[] = [];
  for (const id of [...order].reverse()) if (has(id, "stop")) fin.push({ id: `stop_${id}`, slot: id, do: "stop" });
  const stops = fin.map((s) => s.id);
  for (const id of order) if (has(id, "collect")) fin.push({ id: `collect_${id}`, slot: id, do: "collect", ...(stops.length ? { needs: stops } : {}) });
  return {
    phases: [{
      id: "main",
      ...(Object.keys(cfg.stage_slots).length ? { stage_slots: Object.keys(cfg.stage_slots) } : {}),
      ...(comps.some(([, c]) => !c.stage_slot) ? { slots: comps.filter(([, c]) => !c.stage_slot).map(([id]) => id) } : {}),
      steps, ...(fin.length ? { finally: fin } : {}),
    }],
  };
}

export function NewFileDialog({ onClose, onCreated }: { onClose: () => void; onCreated: (path: string) => void }) {
  const { sid, ctx, info, files } = useSession();
  const lab = info.kind === "lab";
  const kinds = (Object.keys(KINDS) as Kind[]).filter((k) => (lab ? KINDS[k].lab : KINDS[k].workspace));
  const [kind, setKind] = useState<Kind>(kinds[0]);
  const setups: any[] = ctx.workspace?.setups || [];
  const [setupPath, setSetupPath] = useState<string>(setups[0]?.path || "");
  const setup = setups.find((s) => s.path === setupPath);
  const [config, setConfig] = useState<string>(Object.keys(setups[0]?.configurations || {})[0] || "");
  const [name, setName] = useState("");
  const [id, setId] = useState("");
  const libraryFolders: string[] = (ctx.lab.library_folders || []).filter((f: string) => !f.startsWith("/"));
  const folders = useMemo(() => [...new Set(files.map((f) => f.path.split("/").slice(0, -1).join("/")).filter(Boolean))].sort(), [files]);
  const defaultFolder: Record<Kind, string> = {
    testdef: (ctx.workspace?.testdefs?.[0]?.path || "testdef/x/y").split("/").slice(0, -2).join("/") || "testdef",
    setup: (setups[0]?.path || "setup/x").split("/").slice(0, -1).join("/") || "setup",
    subpipelines: "pipelines",
    dictionary: (setups[0]?.path || "setup/x").split("/").slice(0, -1).join("/") || ".",
    template: ((setups[0]?.path || "setup/x").split("/").slice(0, -1).join("/") || ".") + "/templates",
    library: libraryFolders[0] || "roles",
  };
  const [folder, setFolder] = useState<string | null>(null);
  const dir = folder ?? defaultFolder[kind];
  const fileName = (() => {
    const base = slug(id || name || kind);
    if (kind === "testdef") return `${base}/${base}.yml`;
    if (kind === "template") return name || "input.yml.j2";
    return `${base}.yml`;
  })();
  const path = [dir, fileName].filter(Boolean).join("/").replace(/^\.\//, "");
  const exists = files.some((f) => f.path === path);

  const create = async () => {
    let data: any = null;
    let content: string | undefined;
    if (kind === "testdef") {
      data = {
        id: slug(id || name), name: name || id, setup_file: relPath(path, setup.path), setup_config: config,
        pipeline: starterPipeline(setup, config, ctx),
      };
    } else if (kind === "setup") {
      data = { id: slug(id || name), name: name || id, dictionaries: [], configurations: { default: { stage_slots: {}, slots: {} } }, slot_classes: {} };
    } else if (kind === "library") data = { roles: {}, component_classes: {} };
    else if (kind === "subpipelines") data = { subpipelines: {} };
    else if (kind === "dictionary") content = `# Keys for the templates and commands: {{ ${slug(id || name || "section")}.example }}\n${slug(id || name || "section")}:\n  example: value\n`;
    else content = "# Rendered with the datapack keys: type {{ to get them.\n";
    const ok = await attempt(() => createFile(sid, path, data, content), tr("{0} created", path));
    if (ok) onCreated(path);
  };

  const configChoices: Choice[] = Object.entries<any>(setup?.configurations || {}).map(([c, v]) => ({
    value: c, description: tr("slots {0}", Object.keys(v.slots || {}).join(", ") || "none"),
  }));
  const canCreate = !exists && (kind !== "testdef" || (setup && config && (id || name)));
  return (
    <Dialog title={tr("New file")} onClose={onClose} footer={<button className="primary" disabled={!canCreate} onClick={create}>{trx("Create {0}", path)}</button>}>
      <Field label={tr("What")}><Choices value={kind} onChange={(v) => v && setKind(v as Kind)} choices={kinds.map((k) => ({ value: k, label: KINDS[k].label, description: KINDS[k].description }))} /></Field>
      {kind === "testdef" && (
        <>
          {!setups.length && <div className="banner warn">{tr("No setup in this session yet: create one first.")}</div>}
          <Field label={tr("Setup")} help={tr("The test uses one configuration of a setup: its stage slots and slots.")}>
            <Choices value={setupPath} onChange={(v) => {
              setSetupPath(v || "");
              setConfig(Object.keys(setups.find((s) => s.path === v)?.configurations || {})[0] || "");
            }} choices={setups.map((s) => ({ value: s.path, label: s.name || s.id, description: s.path }))} />
          </Field>
          <Field label={tr("Configuration")}><Choices value={config} onChange={(v) => setConfig(v || "")} choices={configChoices} /></Field>
          <Markdown className="small muted" text={tr("The pipeline starts with one phase that locks the stage slots and slots of the configuration: each slot is deployed, started and waited for in the order of its `needs`, a `delay` stands for the test itself, and **finally** stops the slots and collects their outputs. Only the commands their lab roles offer are used.")} />
        </>
      )}
      {["testdef", "setup", "dictionary"].includes(kind) && (
        <div className="inline-fields">
          {kind !== "dictionary" && <Field label={tr("Name")}><Text value={name} onChange={setName} placeholder={kind === "testdef" ? tr("Front contact at full speed") : tr("Toy train")} /></Field>}
          <Field label={kind === "dictionary" ? tr("Section") : tr("Id")} help={kind === "dictionary" ? tr("The top-level key of the file.") : tr("Part of the datapack name: letters, digits, _.")}>
            <Text mono value={id} onChange={(v) => setId(slug(v))} placeholder={slug(name) || "id"} />
          </Field>
        </div>
      )}
      {kind === "template" && <Field label={tr("File name")} help={tr("The extension picks the highlighting: `.yml.j2`, `.ini`, `.sh`…")}><Text mono value={name} onChange={setName} placeholder="input.yml.j2" /></Field>}
      {["subpipelines", "library"].includes(kind) && <Field label={tr("File name")}><Text mono value={id} onChange={(v) => setId(slug(v))} placeholder={kind} /></Field>}
      <Field label={tr("Folder")} error={exists ? tr("{0} exists", path) : null} hint={kind === "library" && libraryFolders.length ? tr("library folders of the inventory: {0}", libraryFolders.join(", ")) : null}>
        <Combo mono value={dir} onChange={setFolder} choices={folders.map((f) => ({ value: f }))} />
      </Field>
    </Dialog>
  );
}
