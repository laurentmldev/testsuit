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

// Test campaigns (sequencer README, Campaigns): the Campaigns subtab of the Datapacks page (a campaign's test
// definitions, the dataset versions it pins, its routing tags; generating and posting it whole), and the page of a
// campaign run (its runs at a glance, the synthetic report).
import { RunsCoverage } from "./Requirements";
import { useEffect, useRef, useState } from "react";
import { get, post, put, url, useResource } from "../api";
import { Dialog, Field, IdText, Section, Text, Toggle } from "../fields";
import { LiveLog, logWarnings, USER_KEYS, UserKeyInputs } from "../editor/Generate";
import { rememberedKeys, rememberKeys } from "../keysbyhand";
import { ago, attempt, Badge, classes, duration, Markdown, navigate, openInNewTab, setQuery, Spinner, time, type Route } from "../util";
import { NavIcon } from "../navicons";
import { ACTION_LABELS, PausedFlag } from "./Operator";
import { ManualFlag, rerun } from "./Manual";
import { Named } from "../kinds";
import { CampaignReview, ExportButton, ReviewedVerdict, ReviewNotes, ReviewStateBadge } from "./Review";
import { IssueChip } from "./Issues";
import { tr, trx } from "../i18n";

const CAMPAIGN_KEYS = "tsq.campaignKeys";              // the values given at generation to the keys of each campaign

const CAMPAIGNS_INTRO = tr("A **campaign** is a list of test definitions generated and run together: one datapack each, all with the **same version of every dataset** they import (the campaign lists each one, no test definition chooses on its own) and **one value of each key** they ask at each generation, queued under one campaign run with their **priority** and the **tags** the lab resources must carry. Its runs are grouped under it in **All runs**, with a synthetic report.");

/** The Campaigns subtab: the campaign files of the repository, and the one picked. */
export function CampaignsTab({ sid, ctx, route, reread }: { sid: string; ctx: any; route: Route; reread: () => void }) {
  const campaigns: any[] = ctx?.workspace?.campaigns || [];
  const selected = route.query.get("campaign") || campaigns[0]?.path || null;
  const [creating, setCreating] = useState(false);
  return (
    <>
      <Markdown text={CAMPAIGNS_INTRO} className="intro" />
      <div className="datapacks">
        <nav className="testdef-list">
          {campaigns.length === 0 && <p className="muted small">{trx("No campaign in this repository yet: a campaign is a {0} file.", <code>*.campaign.yml</code>)}</p>}
          {campaigns.map((c) => (
            <button key={c.path} className={classes("testdef-item", c.path === selected && "active")} onClick={() => setQuery("campaign", c.path)}>
              <strong>{c.name || c.id || c.path}</strong>
              <span className="muted small mono">{c.path}</span>
              <span className="muted small">{trx("{0} test definition{1}", c.testdefs, c.testdefs === 1 ? "" : "s")}</span>
            </button>
          ))}
          <button className="small" onClick={() => setCreating(true)} title={tr("Write a new campaign file in this repository, with the test definitions you pick")}>{tr("New campaign…")}</button>
        </nav>
        {selected && <CampaignSynthesis key={`${sid}:${selected}`} sid={sid} campaign={selected} repository={ctx?.repository?.id || ""} />}
      </div>
      {creating && <NewCampaignDialog sid={sid} ctx={ctx} onClose={() => setCreating(false)}
        onCreated={(path) => { setCreating(false); reread(); setQuery("campaign", path); }} />}
    </>
  );
}

/** A new campaign file: its id and name, and the test definitions it runs. The dataset versions are read from the
 *  test definitions as they are written, to start from: every one is listed, to be changed in the file. */
function NewCampaignDialog({ sid, ctx, onClose, onCreated }: { sid: string; ctx: any; onClose: () => void; onCreated: (path: string) => void }) {
  const testdefs: any[] = ctx?.workspace?.testdefs || [];
  const taken = (ctx?.workspace?.campaigns || []).map((c: any) => c.id);
  const [id, setId] = useState("");
  const [name, setName] = useState("");
  const [folder, setFolder] = useState("campaigns");
  const [picked, setPicked] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const path = `${folder.replace(/^\/+|\/+$/g, "")}/${id}.campaign.yml`.replace(/^\//, "");
  const depth = folder.replace(/^\/+|\/+$/g, "").split("/").filter(Boolean).length;
  const create = async () => {
    setBusy(true);
    try {
      // the versions the test definitions write today, to start from (one per dataset: the first one met)
      const versions: Record<string, string> = {};
      for (const t of picked) {
        const found: any = await post(`edit/sessions/${sid}/synthesis`, { testdef: t, versions: false, run_checks: false }).catch(() => null);
        for (const d of found?.baseline || []) if (!(d.id in versions) && (d.version ?? d.written)) versions[d.id] = String(d.version ?? d.written);
      }
      const datasets = Object.entries(versions);
      const lines = [
        `# Test campaign: its test definitions are generated with these dataset versions and run together.`,
        `id: ${id}`,
        `name: ${JSON.stringify(name || id)}`,
        `description: ""`,
        `priority: 50                       # of its runs; a test definition may give its own`,
        `testdefs:                          # relative to this file`,
        ...picked.map((t) => `  - ${"../".repeat(depth)}${t}`),
        `routing:                           # tags the lab resources of its runs must carry (a stage's id is one of its tags)`,
        `  stage_tags: []`,
        `  component_tags: {}               # role: [tags]`,
        datasets.length ? `datasets:                          # the version of every dataset its test definitions import`
          : `datasets: {}                       # the version of every dataset its test definitions import`,
        ...datasets.map(([k, v]) => `  ${k}: ${JSON.stringify(v)}`),
        `keys: {}                           # keys pinned for every test definition (else, those they ask are given at generation)`,
      ];
      await put(`edit/sessions/${sid}/files/${path}`, { content: lines.join("\n") + "\n" });
      onCreated(path);
    } catch (e: any) {
      await attempt(() => Promise.reject(e));
    } finally {
      setBusy(false);
    }
  };
  const problem = !id ? tr("give it an id") : taken.includes(id) ? tr("a campaign has this id already") : !picked.length ? tr("pick at least one test definition") : null;
  return (
    <Dialog title={tr("New campaign")} onClose={onClose} footer={
      <>
        <span className="muted small">{problem || <>{trx("writes {0}", <code>{path}</code>)}</>}</span>
        <button className="primary" disabled={!!problem || busy} onClick={create}>{busy ? tr("Reading the versions…") : tr("Create")}</button>
      </>
    }>
      <Field label={tr("Id")} help={tr("The campaign's id: its file is <id>.campaign.yml")}><IdText value={id} onChange={setId} taken={taken} placeholder="nightly" /></Field>
      <Field label={tr("Name")}><Text value={name} onChange={setName} placeholder={tr("Nightly")} /></Field>
      <Field label={tr("Folder")} help={tr("Where the file goes, in the repository")}><Text value={folder} onChange={setFolder} /></Field>
      <Field label={tr("Test definitions")}>
        <div className="campaign-pick">
          {testdefs.map((t) => (
            <label key={t.path} className="small">
              <input type="checkbox" checked={picked.includes(t.path)}
                onChange={(e) => setPicked(e.target.checked ? [...picked, t.path] : picked.filter((p) => p !== t.path))} />{" "}
              <strong>{t.name || t.id}</strong> <span className="muted mono">{t.path}</span>
            </label>
          ))}
        </div>
      </Field>
    </Dialog>
  );
}

/** A campaign at a glance: what it runs, the versions it pins against those its test definitions write, its routing. */
function CampaignSynthesis({ sid, campaign, repository }: { sid: string; campaign: string; repository: string }) {
  const [data, setData] = useState<any>(null);
  const [error, setError] = useState<string | null>(null);
  const [running, setRunning] = useState(false);
  useEffect(() => {
    let live = true;
    setData(null);
    setError(null);
    post(`edit/sessions/${sid}/campaign/synthesis`, { campaign })
      .then((d) => live && setData(d)).catch((e) => live && setError(e.message));
    return () => { live = false; };
  }, [sid, campaign]);
  const edit = (file: string) => navigate(`edit/${sid}`, { file });
  const c = data?.campaign;
  const testdefs: any[] = data?.testdefs || [];
  const routing = data?.routing || {};
  const stageTags = routing.stage_tags || [];
  return (
    <div className="synthesis campaign">
      <div className="synthesis-head">
        <div>
          <h3>{c?.name || c?.id || campaign}</h3>
          <div className="muted small">{c?.id && <><code>{c.id}</code> · </>}<button className="link" onClick={() => edit(campaign)}>{campaign}</button>
            {data?.git && <> · {data.git.tag ? <>{trx("tag {0}", <code>{data.git.tag}</code>)}</> : tr("not on a tag")}{data.git.clean === false && tr(", local changes")}</>}</div>
          {c?.description && <Markdown text={c.description} className="small" />}
        </div>
        <span className="spacer" />
        <div className="synthesis-actions">
          <button className="edit-testdef" onClick={() => openInNewTab({ path: `edit/${sid}`, query: { file: campaign } })}
            title={tr("Open this campaign ({0}) in the Editor, in a new browser tab", campaign)}>{trx("{0}Edit", <NavIcon name="edit" size={16} />)}</button>
          <button className="primary" disabled={!data || data.problems.length > 0} onClick={() => setRunning(true)}
            title={data?.problems?.length ? tr("Fix the problems first") : tr("Generate the datapack of every test definition, then post them to the queue as one campaign run")}>
            {trx("{0}Generate and run…", <NavIcon name="campaigns" size={16} />)}</button>
        </div>
      </div>
      {error && <pre className="error-box">{error}</pre>}
      {!data && !error && <Spinner className="block" text={tr("Reading the campaign and its test definitions…")} />}
      {data?.problems?.length > 0 && (
        <div className="banner warn list">
          <strong>{trx("{0} to fix before generating", data.problems.length === 1 ? tr("A problem") : tr("{0} problems", data.problems.length))}</strong>
          <ul className="problems">{data.problems.map((p: string, i: number) => <li key={i}><code>{p}</code></li>)}</ul>
        </div>
      )}
      {data?.warnings?.length > 0 && (
        <div className="banner info list"><ul className="problems">{data.warnings.map((p: string, i: number) => <li key={i}>{p}</li>)}</ul></div>
      )}
      {data && (
        <>
          <Section title={<>{trx("Test definitions {0}", <span className="muted small">{tr("one datapack and one run each, in this order")}</span>)}</>}>
            <table className="grid compact">
              <thead><tr><th>{tr("Test definition")}</th><th>{tr("Configuration")}</th><th>{tr("Priority")}</th><th>{tr("Checks")}</th></tr></thead>
              <tbody>
                {testdefs.map((t) => (
                  <tr key={`${t.testdef}:${t.setup_config || ""}`}>
                    <td>
                      <button className="link" onClick={() => { setQuery("view", null); setQuery("campaign", null); setQuery("def", t.path); }}
                        title={tr("Open this test definition in the Test definitions subtab")}><strong>{t.name || t.id || t.testdef}</strong></button>
                      <div className="muted small mono">{t.testdef}</div>
                    </td>
                    <td className="small">{t.configuration || t.setup_config || <span className="muted">?</span>}{t.setup_config && <span className="muted">{" "}{tr("(the campaign's)")}</span>}</td>
                    <td className="small">{t.priority ?? <span className="muted" title={tr("queue.default_priority of the sequencer")}>{tr("default")}</span>}</td>
                    <td className="small">{t.problems?.length ? <span className="badge warn" title={t.problems.join("\n")}>{trx("{0} problem(s)", t.problems.length)}</span> : <span className="badge ok">{tr("ok")}</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Section>
          <Section title={<>{trx("Dataset versions {0}", <span className="muted small">{tr("one version of each dataset for the whole campaign")}</span>)}</>}>
            {data.datasets.length === 0 && <p className="muted small">{tr("Its test definitions import no dataset.")}</p>}
            {data.datasets.length > 0 && (
              <table className="grid compact baseline">
                <thead><tr><th>{tr("Dataset")}</th><th>{tr("Pinned by the campaign")}</th>{testdefs.map((t) => <th key={t.testdef} title={t.testdef}>{t.id || t.testdef}</th>)}</tr></thead>
                <tbody>
                  {data.datasets.map((d: any) => (
                    <tr key={d.id} className={classes(d.unused && "off")}>
                      <td><strong>{d.id}</strong>{d.importer && <div className="muted small"><span className="badge">{d.importer}</span> <code title={d.source}>{d.source}</code></div>}</td>
                      <td>{d.pinned ? <code>{d.pinned}</code> : <span className="badge bad" title={tr("Every dataset its test definitions import must be listed under datasets: in the campaign file")}>{tr("missing")}</span>}
                        {d.unused && <div className="muted small">{tr("imported by none of its test definitions")}</div>}</td>
                      {testdefs.map((t) => {
                        const u = (d.used_by || []).find((x: any) => x.testdef === t.testdef);
                        return (
                          <td key={t.testdef} className="small">
                            {u ? <><span className="muted" title={tr("written in {0}", u.defined_in || "the setup")}>{tr("writes")}</span> <code className={classes(d.pinned && u.written !== d.pinned && "replaced")}>{u.written}</code></> : <span className="muted">—</span>}
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            <p className="muted small">{trx("The pinned version replaces the one each test definition writes, for this campaign only; the datapacks record it ({0}) and stay conform when it is a tag of its source and the campaign file is on a clean tag. Change them in the campaign file.", <code>versions_pinned_by_campaign</code>)}</p>
          </Section>
          <CampaignKeys keys={data.keys || []} />
          <Section title={<>{trx("Routing {0}", <span className="muted small">{tr("tags the lab resources of its runs must carry")}</span>)}</>}>
            <dl className="facts small">
              <dt>{tr("Stages")}</dt>
              <dd>{(Array.isArray(stageTags) ? stageTags.length : Object.keys(stageTags).length) === 0 ? <span className="muted">{tr("any (no tag)")}</span>
                : Array.isArray(stageTags) ? stageTags.map((t: string) => <span key={t} className="chip">{t}</span>)
                : Object.entries(stageTags).map(([type, tags]: any) => <div key={type}><code>{type}</code>: {tags.map((t: string) => <span key={t} className="chip">{t}</span>)}</div>)}</dd>
              <dt>{tr("Components")}</dt>
              <dd>{Object.keys(routing.component_tags || {}).length === 0 ? <span className="muted">{tr("any (no tag)")}</span>
                : Object.entries(routing.component_tags).map(([role, tags]: any) => <div key={role}>{tr("role")}{" "}<code><Named kind="role" name={role} /></code>: {tags.map((t: string) => <span key={t} className="chip">{t}</span>)}</div>)}</dd>
            </dl>
            <p className="muted small">{trx("Added to the tags of the slots and stage slots of every run (a stage's or component's id is one of its tags: {0} runs everything on that stage). The sequencer refuses the campaign when the lab has nothing that fits.", <code>stage_tags: [bench_2]</code>)}</p>
          </Section>
        </>
      )}
      {running && data && <RunCampaignDialog sid={sid} campaign={campaign} repository={repository} data={data} onClose={() => setRunning(false)} />}
    </div>
  );
}

const show = (v: any) => (typeof v === "string" ? v : JSON.stringify(v));

/** The keys its test definitions ask at each generation, one value each for the whole campaign, and those it pins. */
function CampaignKeys({ keys }: { keys: any[] }) {
  return (
    <Section title={<>{trx("Keys {0}", <span className="muted small">{tr("one value of each key for the whole campaign")}</span>)}</>} collapsed={!keys.length}>
      {keys.length === 0 && <p className="muted small">{tr("Its test definitions ask no key at each generation, and the campaign pins none.")}</p>}
      {keys.length > 0 && (
        <table className="grid compact">
          <thead><tr><th>{tr("Key")}</th><th>{tr("Value")}</th><th>{tr("Asked by")}</th></tr></thead>
          <tbody>
            {keys.map((k) => (
              <tr key={k.key}>
                <td><code>{k.key}</code>{k.description && <div className="muted small">{k.description}</div>}</td>
                <td className="small">
                  {k.is_pinned ? <>{trx("pinned {0}", <code>{show(k.pinned)}</code>)}</>
                    : k.given_at_generation ? <span className="badge" title={k.choices ? tr("one of {0}", k.choices.map(String).join(", ")) : tr("free text")}>{tr("given at generation")}</span>
                    : null}
                  {k.choices && k.given_at_generation && <div className="muted small">{trx("one of {0}", k.choices.map((c: any) => <code key={String(c)}>{String(c)} </code>))}</div>}
                  {k.pinned_for.map((p: any) => <div key={p.testdef} className="small">{tr("for")}{" "}<span className="mono">{p.testdef}</span>: <code>{show(p.value)}</code></div>)}
                </td>
                <td className="small">{k.asked_by.length ? k.asked_by.map((a: any) => <div key={a.testdef} className="mono">{a.testdef}</div>)
                  : <span className="muted" title={tr("No test definition asks it (user_keys): it is set like a key set by hand")}>{tr("none")}</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <p className="muted small">{trx("A key its test definitions ask at each generation (their {0}) has one value for every test definition that asks it, given in {1} (remembered in this browser for the campaign), unless the campaign file pins it: {2} for every test definition, or the {3} of an entry for that one only. A pinned key is recorded in each datapack ({4}, {5}) and cannot be given at generation. Change them in the campaign file.", <code>user_keys</code>, <strong>{tr("Generate and run…")}</strong>, <code>keys:</code>, <code>keys:</code>, <code>keys_set_by_hand</code>, <code>pinned_by_campaign</code>)}</p>
    </Section>
  );
}

/** Generate every datapack of the campaign (all of them or none), then post them as one campaign run. */
function RunCampaignDialog({ sid, campaign, repository, data, onClose }: { sid: string; campaign: string; repository: string; data: any; onClose: () => void }) {
  // the keys given at generation: one value each for every test definition that asks it, remembered for the campaign
  // (none remembered: the value last given to it for one of the test definitions that ask it, in their Generate form)
  const asked: any[] = (data.keys || []).filter((k: any) => k.given_at_generation);
  const memory = `${repository}:${campaign}`;
  const [given, setGiven] = useState<Record<string, string>>(() => {
    const own = Object.fromEntries(rememberedKeys(CAMPAIGN_KEYS, memory).map((r) => [r.key, r.value]));
    const values: Record<string, string> = {};
    for (const k of asked) {
      if (own[k.key] !== undefined) values[k.key] = own[k.key];
      else for (const a of k.shared_by || []) {
        const found = rememberedKeys(USER_KEYS, `${repository}:${a.path}`).find((r) => r.key === k.key && r.value !== "");
        if (found) { values[k.key] = found.value; break; }
      }
      if (k.choices && values[k.key] !== undefined && !k.choices.map(String).includes(values[k.key])) delete values[k.key];
    }
    return values;
  });
  const give = (name: string, value: string) => {
    const next = { ...given, [name]: value };
    setGiven(next);
    rememberKeys(CAMPAIGN_KEYS, memory, Object.entries(next).map(([key, v]) => ({ key, value: v })));
  };
  const ungiven = asked.filter((k) => !String(given[k.key] ?? "").trim()).map((k) => k.key);
  const keys = Object.fromEntries(asked.filter((k) => String(given[k.key] ?? "").trim()).map((k) => [k.key, given[k.key]]));
  const [check, setCheck] = useState(false);
  const [priority, setPriority] = useState("");
  const [busy, setBusy] = useState(false);
  const [lines, setLines] = useState<string[]>([]);
  const [job, setJob] = useState<string | null>(null);
  const [result, setResult] = useState<any>(null);
  const live = useRef(true);
  useEffect(() => () => { live.current = false; }, []);
  const generate = async () => {
    setBusy(true);
    setResult(null);
    setLines([]);
    try {
      const { job } = await post(`edit/sessions/${sid}/campaign/jobs`, { campaign, nocheck: !check, keys });
      setJob(job);
      let since = 0;
      for (;;) {
        if (!live.current) return;
        const r: any = await get(`edit/sessions/${sid}/datapack/jobs/${job}?since=${since}`);
        if (r.lines.length) setLines((l) => [...l, ...r.lines]);
        since = r.next;
        if (r.done) {
          setResult(r.result);
          break;
        }
        await new Promise((ok) => setTimeout(ok, 400));
      }
    } catch (e: any) {
      setResult({ ok: false, error: e.message, log: "" });
    } finally {
      setBusy(false);
      setJob(null);
    }
  };
  const stop = () => job && attempt(() => post(`edit/sessions/${sid}/datapack/jobs/${job}/stop`, {}));
  const submit = async () => {
    const view = await attempt(() => post(`edit/sessions/${sid}/campaign/${result.name}/submit`, priority ? { priority: Number(priority) } : {}),
      tr("campaign posted to the queue"));
    if (view) {
      onClose();
      navigate(`campaigns/${view.id}`);
    }
  };
  const manifest = result?.manifest;
  const footer = result?.ok ? (
    <>
      <input className="priority" type="number" min={0} max={100} placeholder="priority" value={priority} onChange={(e) => setPriority(e.target.value)}
        title={tr("A priority for all its runs, instead of the campaign's (and its test definitions')")} />
      <button className="primary" onClick={submit}>{tr("Post the campaign to the queue")}</button>
      <button onClick={generate}>{tr("Generate again")}</button>
    </>
  ) : (
    <>
      {busy && <button onClick={stop}>{tr("Stop")}</button>}
      {!busy && ungiven.length > 0 && <span className="muted small">{trx("give {0} first", ungiven.join(", "))}</span>}
      <button className="primary" disabled={busy || ungiven.length > 0} onClick={generate}>{busy ? tr("Generating…") : tr("Generate")}</button>
    </>
  );
  return (
    <Dialog title={tr("Generate and run {0}", data.campaign?.name || data.campaign?.id || campaign)} onClose={onClose} footer={footer} wide>
      {!result && !busy && (
        <>
          <p className="small">{trx("Generates the {0} datapack(s) of the campaign with the dataset versions it pins. If one cannot be generated, none is kept.", data.testdefs.length)}</p>
          <Field label={tr("Check against the lab")} help={tr("Without it (draft), the datapacks are generated even from files that are not on a clean git tag: they are non-conform.")}>
            <Toggle value={check} onChange={setCheck} label={tr("clean git tags required (conform datapacks)")} />
          </Field>
          {asked.length > 0 && (
            <Field label={tr("Keys to give")} help={tr("Keys its test definitions ask at each generation (their `user_keys`) and the campaign file does not pin: one value for every test definition that asks it (a list holds the choices they have in common). The values are remembered in this browser for the campaign; with none remembered, a key starts from the value last given to it in the Generate form of one of its test definitions.")}>
              <UserKeyInputs given={given} onGive={give} keys={Object.fromEntries(asked.map((k) => [k.key, {
                description: k.description, choices: k.choices,
                note: <span title={k.shared_by.map((a: any) => a.testdef).join("\n")}>{trx("for {0} test definition{1}", k.shared_by.length, k.shared_by.length === 1 ? "" : "s")}</span>,
              }]))} />
            </Field>
          )}
        </>
      )}
      {(busy || (result && !result.ok)) && <LiveLog lines={busy ? lines : (result.log || "").split("\n")} />}
      {result && !result.ok && <pre className="error-box">{result.error}</pre>}
      {result?.ok && manifest && (
        <>
          <p>
            {trx("{0} datapack(s) generated {1}", <strong>{manifest.datapacks.length}</strong>, manifest.conform ? <span className="badge ok">{tr("conform")}</span> : <span className="badge warn">{tr("non-conform")}</span>)}
          </p>
          <table className="grid compact">
            <thead><tr><th>{tr("Test definition")}</th><th>{tr("Datapack")}</th><th>{tr("Keys")}</th><th>{tr("Priority")}</th><th>{tr("Conform")}</th><th></th></tr></thead>
            <tbody>
              {manifest.datapacks.map((d: any) => (
                <tr key={d.zip}>
                  <td className="small mono">{d.testdef}{d.setup_config && <span className="muted"> · {d.setup_config}</span>}</td>
                  <td className="small"><code>{d.name}</code></td>
                  <td className="small">{Object.keys(d.keys || {}).length === 0 ? <span className="muted">—</span>
                    : Object.entries(d.keys).map(([k, v]: any) => <div key={k} style={{ whiteSpace: "nowrap" }}><code>{k}</code>: <code>{show(v)}</code></div>)}</td>
                  <td className="small">{d.priority ?? <span className="muted">{tr("default")}</span>}</td>
                  <td><Badge value={d.conform ? "conform" : "non-conform"} /></td>
                  <td><a className="small" href={url(`edit/sessions/${sid}/campaign/${result.name}/files/${d.zip}`)} download>{tr("download")}</a></td>
                </tr>
              ))}
            </tbody>
          </table>
          <details><summary>{trx("Log of the datapack tool{0}", logWarnings(result.log))}</summary><LiveLog lines={result.log.split("\n")} /></details>
        </>
      )}
    </Dialog>
  );
}

// ── campaign runs ──────────────────────────────────────────────────────────

/** A campaign run's verdict, or its state while it runs. */
export function CampaignBadge({ view }: { view: any }) {
  return view.state === "done" ? <Badge value={view.verdict} /> : <Badge value={view.state} />;
}

/** "3 of 5 done: 2 succeeded, 1 failed", as a bar and its text. */
export function CampaignProgress({ counts }: { counts: any }) {
  const done = counts.succeeded + counts.failed + counts.error;
  const part = (n: number) => `${(100 * n) / Math.max(1, counts.total)}%`;
  return (
    <span className="campaign-progress" title={tr("{0} succeeded, {1} failed, {2} error, {3} running, {4} waiting", counts.succeeded, counts.failed, counts.error, counts.running, counts.waiting)}>
      <span className="bar">
        <span className="succeeded" style={{ width: part(counts.succeeded) }} />
        <span className="failed" style={{ width: part(counts.failed) }} />
        <span className="error" style={{ width: part(counts.error) }} />
        <span className="running" style={{ width: part(counts.running) }} />
      </span>
      <span className="small">{trx("{0} of {1} done", done, counts.total)}</span>
    </span>
  );
}

/** The page of a campaign run (#/campaigns/<id>): its runs at a glance, with links to go deeper, and its report. */
export function CampaignRunPage({ id }: { id: string }) {
  const view = useResource<any>(`campaigns/${id}`, ["run", "phase", "campaign", "manual_operation", "pause", "review", "issue"]);
  const v = view.data;
  if (view.error) return <div className="page"><div className="error-box">{view.error}</div></div>;
  if (!v) return <div className="page"><Spinner className="block" text={tr("Reading the campaign run…")} /></div>;
  const routing = v.routing || {};
  const stageTags = routing.stage_tags || [];
  const tags = [
    ...(Array.isArray(stageTags) ? stageTags : Object.entries(stageTags).flatMap(([type, t]: any) => t.map((x: string) => `${type}: ${x}`))),
    ...Object.entries(routing.component_tags || {}).flatMap(([role, t]: any) => t.map((x: string) => `${role}: ${x}`)),
  ];
  const cancel = (mode: string) => attempt(() => post(`campaigns/${v.id}/${mode}`, {}), tr("{0} requested", mode)).then(() => view.refresh());
  return (
    <div className="page campaign-page">
      <div className="page-head">
        <div>
          <div className="muted small">{trx("{0} › campaign run {1}", <a href="#/runs">{tr("All runs")}</a>, <code>{v.id}</code>)}</div>
          <h2>{v.title || v.campaign} <CampaignBadge view={v} /> {v.raw_verdict && <span className="muted small" title={tr("The verdict as reviewed differs from the runs' own")}>{tr("raw")}{" "}<Badge value={v.raw_verdict} /> <span className="reviewed-mark">✎</span></span>} <ReviewStateBadge review={v.review} /> {!v.conform && <Badge value="non-conform" />}</h2>
          <div className="muted small">
            {tr("campaign")}{" "}<code>{v.campaign}</code>{" "}{tr("· submitted")}{" "}{ago(v.submitted_at)} <span title={time(v.submitted_at)}>({time(v.submitted_at)})</span>
            {v.state === "done" && v.started_at && <>{" "}{trx("· ran {0}", duration(v.started_at, v.last_ended_at))}</>}
          </div>
        </div>
        <span className="spacer" />
        {v.state !== "done" && <button onClick={() => cancel("cancel")} title={tr("Cancel every run of the campaign that has not ended")}>{tr("Cancel all")}</button>}
        <a className="button" href={url(`campaigns/${v.id}/report`)} target="_blank" rel="noreferrer" title={tr("The synthetic report as a page of its own")}>{tr("Report")}</a>
        <a className="button" href={url(`campaigns/${v.id}/report?download=true`)} title={tr("The synthetic report as a self-contained HTML file, its links to this sequencer")}>{tr("Download")}</a>
        <ExportButton kind="campaign" id={v.id} />
      </div>
      {v.description && <Markdown text={v.description} className="intro" />}
      <div className="campaign-tiles">
        {([["total", "runs"], ["succeeded", "succeeded"], ["failed", "failed"], ["error", "error"], ["running", "running"], ["waiting", "waiting"]] as const).map(([k, label]) => (
          <div key={k} className={classes("tile", k)}><b>{v.counts[k]}</b>{label}</div>
        ))}
        {(["accepted", "rejected"] as const).filter((k) => v.reviews?.[k]).map((k) => (
          <div key={k} className={classes("tile", k === "accepted" ? "succeeded" : "failed")} title={tr("results {0} by a review", k)}>{trx("{0}{1} by review", <b>{v.reviews[k]}</b>, k)}</div>
        ))}
      </div>
      <table className="grid campaign-runs">
        <thead><tr><th>{tr("Test definition")}</th><th>{tr("Run")}</th><th>{tr("Verdict")}</th><th>{tr("Duration")}</th><th>{tr("Ran on")}</th><th>{tr("Checks met")}</th><th>{tr("Details")}</th></tr></thead>
        <tbody>
          {v.runs.map((r: any) => {
            const f = r.failed_step;
            const step = f ? `${f.phase}:${f.id}${f.slot ? `[${f.slot}]` : ""}` : null;
            return (
              <tr key={r.run}>
                <td><strong>{r.testdef}</strong><div className="muted small mono">{r.testdef_file}{r.setup_config && ` · ${r.setup_config}`}</div></td>
                <td><a href={`#/runs/${r.run}`}>{r.run}</a><div className="muted small">{tr("priority")}{" "}{r.priority}{r.attempt > 1 && <>{" "}{trx("· attempt {0}", r.attempt)}</>}</div>
                  {(r.earlier || []).map((a: any) => <div key={a.run} className="small muted earlier-attempt" title={a.failed_step ? `${a.failed_step.phase}:${a.failed_step.id}: ${a.failed_step.reason}` : a.reason}>
                    {tr("earlier:")}{" "}<a href={`#/runs/${a.run}`}>{a.run}</a> <Badge value={a.verdict || a.state} /></div>)}</td>
                <td>{r.state === "done" || r.state === "cancelled" ? <ReviewedVerdict verdict={r.verdict} raw={r.raw_verdict} /> : <Badge value={r.state} />} <ManualFlag run={r} /> <PausedFlag run={r} /> <ReviewStateBadge review={r.review} />
                  {(r.state === "done" || r.state === "cancelled") && <div><button className="small" title={tr("Run this datapack again, unchanged (the bench was not set up right, for example): a new run takes its place in the campaign, this one is kept as an earlier attempt")}
                    onClick={() => rerun(r).then(() => view.refresh())}>{tr("Run again")}</button></div>}</td>
                <td className="small">{r.activated_at ? duration(r.activated_at, r.ended_at) : ""}</td>
                <td className="small">{(r.stages?.length ? r.stages : [...new Set(Object.values(r.components || {}))]).map((s: any) => <span key={s} className="chip">{s}</span>)}</td>
                <td className="small">
                  {r.checks?.total ? <span className={classes("badge", r.checks.met === r.checks.total ? "ok" : "bad")}>{r.checks.met} / {r.checks.total}</span> : <span className="muted">{tr("none")}</span>}
                  {(r.reports || []).map((x: any) => <div key={x.path}><a href={url(`runs/${r.run}/exploit/${encodeURIComponent(x.key || x.step)}/report`)} target="_blank" rel="noreferrer">{tr("exploit report")}</a></div>)}
                </td>
                <td className="small">
                  {f && <div><Badge value={f.state} /> <a href={`#/runs/${r.run}?tab=steps`}><code>{step}</code></a>{f.reason && <span className="muted"> {f.reason}</span>}
                    {" · "}<a href={url(`runs/${r.run}/logs/${step}`)} target="_blank" rel="noreferrer">{tr("log")}</a></div>}
                  {(r.checks?.not_met || []).slice(0, 3).map((c: any, i: number) => <div key={i} className="muted">✗ <code>{c.criteria}</code> {c.check || c.scenario}</div>)}
                  {!f && r.reason && <div className="muted">{r.reason}</div>}
                  {(r.bypassed_checks || []).map((b: any, i: number) => <div key={"b" + i} className="warn-text" title={tr("step {0}{1}", b.step, b.by ? `, by ${b.by}` : "")}>{tr("bypassed")}{b.nonconform ? tr(" (non-conform)") : ""}: {b.check} <span className="muted">({b.comment})</span></div>)}
                  {(r.interventions || []).filter((i: any) => !["next", "bypass"].includes(i.action)).map((i: any, n: number) => <div key={"i" + n} className={i.action === "continue" ? "warn-text" : "muted"} title={time(i.at)}>
                    {ACTION_LABELS[i.action] || i.action} <code>{i.action === "redo_from" ? i.target : i.step}</code>{i.by ? ` (${i.by})` : ""}{i.reason ? `: ${i.reason}` : ""}</div>)}
                  {(r.nonconform || []).slice(0, 2).map((n: string, i: number) => <div key={i} className="warn-text">{trx("non-conform: {0}", n)}</div>)}
                  {(r.review?.entries || []).length > 0 && <ReviewNotes notes={r.review.entries.slice(0, 4).map((x: any) => ({ ...x, reason: `${x.label}${x.reason ? `: ${x.reason}` : ""}` }))} />}
                  {(r.review?.warnings || []).map((w: string) => <div key={w} className="warn-text">{trx("review: {0}", w)}</div>)}
                  {(r.issues || []).map((i: any) => <div key={`${i.binding}`} className="small"><IssueChip issue={i} /> {i.title} <span className="muted">({i.target})</span></div>)}
                  {r.results && <div><a href={url(`runs/${r.run}/files/results.zip?results=true`)}>{tr("results zip")}</a></div>}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <div className="campaign-review-section">
        <Section title={tr("Review")}>
          <CampaignReview view={v} onChanged={view.refresh} />
        </Section>
      </div>
      <div className="campaign-facts">
        <Section title={tr("Dataset versions")}>
          {Object.keys(v.datasets || {}).length === 0 ? <p className="muted small">{tr("The campaign pins no dataset.")}</p> : (
            <table className="grid compact"><tbody>
              {Object.entries(v.datasets).map(([k, ver]: any) => <tr key={k}><td><code>{k}</code></td><td><code>{ver}</code></td></tr>)}
            </tbody></table>
          )}
        </Section>
        <Section title={tr("Baseline and routing")}>
          <dl className="facts small">
            <dt>{tr("Campaign file")}</dt><dd><code>{v.file}</code></dd>
            <dt>{tr("Git")}</dt><dd>{v.git?.repo} <code>{v.git?.tag || v.git?.commit?.slice(0, 12) || "not in git"}</code>{v.git && v.git.clean === false && <span className="warn-text">{" "}{tr("(local changes)")}</span>}</dd>
            <dt>{tr("Tags")}</dt><dd>{tags.length ? tags.map((t) => <span key={t} className="chip">{t}</span>) : <span className="muted">{tr("none")}</span>}</dd>
          </dl>
        </Section>
      </div>
      <div className="campaign-requirements">
        <Section title={tr("Requirements")} collapsed>
          <RunsCoverage path={`campaigns/${v.id}/requirements`} events={["run", "step", "campaign"]} title={tr("The requirements the campaign's test definitions and their checks verify, over its runs")} />
        </Section>
      </div>
    </div>
  );
}
