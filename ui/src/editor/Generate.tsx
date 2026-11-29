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

// Generate a datapack from the session's files (sequencer README, sections 9 and 13.2), look into it, then
// download it or post it to the queue: a way to try a change before pushing it.
import { needs } from "../auth";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { get, post, url } from "../api";
import { Choices, Dialog, Field, Toggle } from "../fields";
import { FileBrowser } from "../files";
import { handKeys, KeysByHand, latestRememberedKeys, rememberedKeys, rememberKeys, statusAmong, type HandKey } from "../keysbyhand";
import { attempt, classes, Markdown, navigate, size, Spinner } from "../util";
import { useSession } from "./state";
import { WorkspaceTag, type Repository } from "./workspace";
import { tr, trx } from "../i18n";

export function GenerateDialog({ onClose }: { onClose: () => void }) {
  const { sid, ctx, info } = useSession();
  if (info.kind === "lab")
    return (
      <Dialog title={tr("Generate a datapack")} onClose={onClose}>
        <p>{tr("Datapacks come from the test definitions of a tests repository: open an editing session on it. A datapack generated there is checked against the lab as it runs now.")}</p>
      </Dialog>
    );
  return <GenerateDatapack sid={sid} workspace={ctx.workspace} repository={ctx.repository} onClose={onClose} />;
}

const GENERATE_KEYS = "tsq.generateKeys";
export const USER_KEYS = "tsq.userKeys";                     // the values given to the user_keys of each test definition
const USER_KEY_ORIGIN = "<user key>";                   // the placeholder of such a key, before it is given

/** Generate a datapack of a session's test definitions; testdef and config preselect one (Datapacks page). */
export function GenerateDatapack({ sid, workspace, repository, testdef: initial, config: initialConfig, onClose }: {
  sid: string; workspace: any; repository?: Repository | null; testdef?: string; config?: string | null; onClose: () => void;
}) {
  const testdefs: any[] = workspace?.testdefs || [];
  const [testdef, setTestdef] = useState<string>(initial || testdefs[0]?.path || "");
  const td = testdefs.find((t) => t.path === testdef);
  const setup = (workspace?.setups || []).find((s: any) => s.path === td?.setup_file);
  const configs = Object.keys(setup?.configurations || {});
  const [config, setConfig] = useState<string | null>(initialConfig && initialConfig !== td?.setup_config ? initialConfig : null);
  const [check, setCheck] = useState(false);
  // keys set by hand for this generation (datapack --set), and the keys the dictionaries define, to say what each does
  // remembered in this browser for each test definition of the repository: the last ones set for it come back
  // (none remembered for it: those set the most recently for another test definition of the repository)
  const memoryPrefix = `${repository?.id || ""}:`;
  const memory = memoryPrefix + testdef;
  const recall = (): { rows: HandKey[]; from: string | null } => {
    const own = rememberedKeys(GENERATE_KEYS, memory);
    if (own.length) return { rows: own, from: null };
    const other = latestRememberedKeys(GENERATE_KEYS, memoryPrefix, memory);
    return other ? { rows: other.rows, from: other.id.slice(memoryPrefix.length) } : { rows: [], from: null };
  };
  const [recalled, setRecalled] = useState(recall);
  useEffect(() => setRecalled(recall()), [memory]);
  const rows = recalled.rows;
  const setRows = (next: HandKey[]) => {
    setRecalled({ rows: next, from: null });
    rememberKeys(GENERATE_KEYS, memory, next);
  };
  const [defined, setDefined] = useState<any[] | null>(null);
  // the keys the test definition asks at each generation (user_keys), and the values given, remembered per test definition
  const [userKeys, setUserKeys] = useState<Record<string, { description?: string; choices?: any[] | null }>>({});
  const [given, setGiven] = useState<Record<string, string>>({});
  useEffect(() => setGiven(Object.fromEntries(rememberedKeys(USER_KEYS, memory).map((r) => [r.key, r.value]))), [memory]);
  const give = (name: string, value: string) => {
    const next = { ...given, [name]: value };
    setGiven(next);
    rememberKeys(USER_KEYS, memory, Object.entries(next).map(([key, v]) => ({ key, value: v })));
  };
  useEffect(() => {
    if (!testdef) return;
    let current = true;
    setDefined(null);
    post(`edit/sessions/${sid}/keys`, { testdef, setup_config: config }).then((r) => {
      if (!current) return;
      setDefined((r.keys || []).filter((k: any) => k.origin !== USER_KEY_ORIGIN));
      setUserKeys(r.user_keys || {});
    }).catch(() => current && setDefined([]));
    return () => { current = false; };
  }, [sid, testdef, config]);
  const keyStatus = defined ? statusAmong(defined, (origin) => origin === "<datapack>") : () => undefined;
  const ungiven = Object.keys(userKeys).filter((k) => !String(given[k] ?? "").trim());
  // a row with no value yet (a key proposed as undefined) is not set
  const byHand = handKeys(rows.filter((r) => r.value !== ""));
  const manual = Object.keys(userKeys).length
    ? { ...(byHand || {}), ...Object.fromEntries(Object.keys(userKeys).filter((k) => given[k] !== undefined && given[k] !== "").map((k) => [k, given[k]])) }
    : byHand;
  const blockedKeys = Object.keys(byHand || {}).filter((k) => keyStatus(k)?.blocked);
  // dataset versions for this generation only (datapack --dataset-version): dataset id -> version
  const [versions, setVersions] = useState<Record<string, string>>({});
  useEffect(() => setVersions({}), [testdef, config]);
  const versionsByHand = Object.fromEntries(Object.entries(versions).map(([k, v]) => [k, v.trim()]).filter(([, v]) => v));
  // the baseline datasets (versions and tags their importer lists), shared with the Baseline versions field
  const [datasets, setDatasets] = useState<any[] | null>(null);
  // the git state of the workspace: uncommitted changes or no tag make the datapack non-conform
  const [gitStatus, setGitStatus] = useState<any>(null);
  useEffect(() => {
    if (!repository?.id) return;
    get(`edit/repositories/${encodeURIComponent(repository.id)}/status`).then(setGitStatus).catch(() => setGitStatus(null));
  }, [repository?.id]);
  // why the datapack will be non-conform, as known before generating (the tool checks again)
  const nonconform: string[] = [
    ...(!check ? [tr("generated without the checks (Check against the lab is off): a draft")] : []),
    ...(gitStatus?.changes?.length ? [tr("{0} uncommitted change(s) in the workspace", gitStatus.changes.length)] : []),
    ...(gitStatus?.git && !gitStatus.git.tag ? [tr("the workspace is not on a git tag")] : []),
    ...(datasets || []).flatMap((d) => {
      const v = (versions[d.id] ?? "").trim();
      const why = v && v !== d.version ? versionProblem(d, v) : null;
      return why ? [tr("dataset {0} {1}: {2}", d.id, v, why)] : [];
    }),
    ...Object.keys(byHand || {}).filter((k) => keyStatus(k)?.overrides && !keyStatus(k)?.blocked)
      .map((k) => tr("key {0} overrides its defined value", k)),
  ];
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<any>(null);
  const [failed, setFailed] = useState("");            // the error of the last failed generation: its undefined keys are proposed
  const [commandKeys, setCommandKeys] = useState<string[]>([]);   // the undefined keys the commands of the steps read: proposed too
  useEffect(() => {                                     // known before generating: their rows are there from the start
    if (!testdef) return;
    let current = true;
    setCommandKeys([]);
    post(`edit/sessions/${sid}/run_problems`, { testdef, setup_config: config }).then((r) => current && setCommandKeys(r.missing_keys || [])).catch(() => {});
    return () => { current = false; };
  }, [sid, testdef, config]);
  const missingKeys = [...new Set([...undefinedIn(failed), ...commandKeys])].filter((k) => !(k in userKeys));
  useEffect(() => {                                     // a row for each undefined key, to fill in (not remembered empty)
    const absent = missingKeys.filter((k) => !rows.some((r) => r.key.trim() === k));
    if (absent.length) setRecalled((r) => ({ ...r, rows: [...r.rows.filter((x) => x.key.trim() || x.value), ...absent.map((key) => ({ key, value: "" }))] }));
  }, [missingKeys.join(" ")]);
  const [priority, setPriority] = useState("");
  const [posted, setPosted] = useState<any>(null);

  const [lines, setLines] = useState<string[]>([]);
  const [job, setJob] = useState<string | null>(null);
  const [started, setStarted] = useState(0);
  const [lastLine, setLastLine] = useState(0);
  const [stopping, setStopping] = useState(false);
  const live = useRef(true);
  useEffect(() => () => {
    live.current = false;
  }, []);
  // the problems the configuration shows before generating: the user confirms, or goes back to fix them
  const [problems, setProblems] = useState<string[] | null>(null);
  const [checking, setChecking] = useState(false);
  // the checks before generating, one at a time: what each looks at, how long it took, what it found
  const [checks, setChecks] = useState<Check[]>([]);
  const request = async () => {
    setChecking(true);
    setResult(null);
    setPosted(null);
    setChecks([]);
    const found: string[] = [];
    const step = async (label: string, call: () => Promise<any>, detail: (r: any) => string): Promise<boolean> => {
      const started = Date.now();
      setChecks((c) => [...c, { label, state: "running" }]);
      const end = (patch: Partial<Check>) => setChecks((c) => c.map((x, i) => i === c.length - 1 ? { ...x, seconds: (Date.now() - started) / 1000, ...patch } : x));
      try {
        const r = await call();
        found.push(...(r.problems || []));
        end({ state: r.problems?.length ? "problems" : "ok", detail: detail(r) + (r.problems?.length ? tr(" · {0} problem(s)", r.problems.length) : "") });
        return true;
      } catch (e: any) {
        end({ state: "error", detail: e.message });
        found.push(tr("The configuration cannot be read: {0}", e.message));
        return false;
      }
    };
    try {
      const body = { testdef, setup_config: config };
      const read = await step(tr("Setup, dictionaries and inputs"),
        () => post(`edit/sessions/${sid}/synthesis`, { ...body, versions: false, run_checks: false }),
        (r) => {
          const inputs = (r.slots || []).flatMap((c: any) => c.inputs || []);
          return tr("{0} slots, {1} inputs looked up, {2} dictionaries", (r.slots || []).length, inputs.length, (r.dictionaries || []).length);
        });
      if (read)
        await step(tr("Pipeline and lab: phases, stage slots, slots, step targets"),
          () => post(`edit/sessions/${sid}/run_problems`, { ...body, keys: manual }).then((r) => {
            setCommandKeys(r.missing_keys || []);
            return r;
          }), (r) => tr("against the lab as it is now") + ((r.missing_keys || []).length ? tr(" · keys to set: {0}", r.missing_keys.join(", ")) : ""));
      if (!live.current) return;
      if (found.length) {
        setProblems(found);
        return;
      }
    } finally {
      setChecking(false);
    }
    generate(false);
  };
  const generate = async (lenient: boolean) => {
    setProblems(null);
    setBusy(true);
    setResult(null);
    setPosted(null);
    setLines([]);
    setStopping(false);
    setStarted(Date.now());
    setLastLine(Date.now());
    try {
      // in the background: its log comes line by line, subprocess errors included
      if (recalled.from) rememberKeys(GENERATE_KEYS, memory, rows);   // taken from another test definition: now its own
      const { job } = await post(`edit/sessions/${sid}/datapack/jobs`, { testdef, setup_config: config, nocheck: !check, lenient, keys: manual, versions: versionsByHand });
      setJob(job);
      let since = 0;
      let failures = 0;
      for (;;) {
        if (!live.current) return;
        let r: any;
        try {
          r = await get(`edit/sessions/${sid}/datapack/jobs/${job}?since=${since}`);
          failures = 0;
        } catch (e: any) {
          // the server is unreachable for a moment: try again, a few times only
          if (++failures >= 5 || /no generation/.test(e.message)) throw e;
          await new Promise((ok) => setTimeout(ok, 1000));
          continue;
        }
        if (r.lines.length) {
          setLines((l) => [...l, ...r.lines]);
          setLastLine(Date.now());
        }
        since = r.next;
        if (r.done) {
          setResult(r.result || { ok: false, error: tr("The generation ended without a result."), log: "" });
          break;
        }
        await new Promise((ok) => setTimeout(ok, 400));
      }
    } catch (e: any) {
      setResult({ ok: false, error: tr("The generation cannot be followed: {0}", e.message), log: "" });
    } finally {
      setBusy(false);
      setJob(null);
    }
  };
  const stop = async () => {
    setStopping(true);
    await attempt(() => post(`edit/sessions/${sid}/datapack/jobs/${job}/stop`, {}));
  };
  const submit = async () => {
    const run = await attempt(() => post(`edit/sessions/${sid}/datapack/${result.name}/submit`, priority ? { priority: Number(priority) } : {}), tr("posted to the queue"));
    if (run) {
      setPosted(run);
      navigate(`/runs/${run.id}`);          // follow the run it became
      onClose();
    }
  };

  const footer = result?.ok ? (
    <>
      <a className="button" href={url(`edit/sessions/${sid}/datapack/${result.name}`)} download>{trx("Download {0}", result.zip)}</a>
      <input className="priority" type="number" min={0} max={100} placeholder="priority" value={priority} onChange={(e) => setPriority(e.target.value)} />
      <button className="primary" onClick={submit} disabled={!!posted} {...needs("editor")}>{tr("Post to the queue")}</button>
      <button onClick={request} disabled={busy || checking} {...needs("editor")}>{tr("Generate again")}</button>
    </>
  ) : problems ? (
    <>
      <button onClick={() => setProblems(null)}>{tr("Back")}</button>
      <button className="primary" onClick={() => generate(true)} title={tr("Inputs that cannot be found or are empty are left out, with a warning; the datapack is a draft")} {...needs("editor")}>{tr("Generate anyway")}</button>
    </>
  ) : (
    <>
      {busy && <button onClick={stop} disabled={!job || stopping} title={tr("Stop the generation: at its next line of output; a command it runs is killed")}>{stopping ? tr("Stopping…") : tr("Stop")}</button>}
      <ConformBadge reasons={nonconform} />
      <button className="primary" disabled={!testdef || busy || checking || blockedKeys.length > 0 || ungiven.length > 0}
        title={ungiven.length ? tr("Give {0} first", ungiven.join(", ")) : undefined} onClick={request} {...needs("editor")}>{busy ? tr("Generating…") : checking ? tr("Checking…") : tr("Generate")}</button>
    </>
  );
  return (
    <Dialog title={repository ? tr("Generate a datapack from {0}", repository.id) : tr("Generate a datapack")} onClose={onClose} footer={footer} wide>
      {repository && <div className="workspace-banner"><WorkspaceTag repository={repository} />
        {(repository as any).workspaces > 1 && <span className="muted small">{tr("only the test definitions of this workspace are listed")}</span>}</div>}
      {!result && checks.length > 0 && <Checks checks={checks} />}
      {busy && (
        <>
          <LiveLog lines={lines} />
          <Elapsed started={started} lastLine={lastLine} />
        </>
      )}
      {problems && (
        <div className="banner warn list">
          <p>{trx("{0}: generate anyway, and the inputs concerned are left out with a warning (the datapack is an incomplete draft); or go back and fix {1} first.", <strong>{trx("This configuration has {0}", problems.length === 1 ? tr("a problem") : tr("{0} problems", problems.length))}</strong>, problems.length === 1 ? "it" : "them")}</p>
          <ul className="problems">{problems.map((p, i) => <li key={i}><code>{p}</code></li>)}</ul>
          {commandKeys.length > 0 && <p className="small">{trx("Undefined keys read by the commands of the steps: {0}: go back to set {1} by hand (proposed under {2}), or define {3} in a dictionary.", commandKeys.map((k) => <code key={k}>{k} </code>), commandKeys.length === 1 ? "it" : "them", <strong>{tr("Keys set by hand")}</strong>, commandKeys.length === 1 ? "it" : "them")}</p>}
        </div>
      )}
      {!result && !busy && !problems && (
        <>
          <Markdown text={tr("Runs the datapack tool on the files of this session, as `datapack <testdef>` would: nothing is pushed. A datapack generated from uncommitted files is a **draft**: the queue accepts it, its report says so.")} />
          <Field label={tr("Test definition")}>
            <Choices value={testdef} onChange={(v) => {
              setTestdef(v || "");
              setConfig(null);
            }} choices={testdefs.map((t) => ({ value: t.path, label: t.name || t.id || t.path, description: `${t.path} · ${t.setup_config || ""}` }))} />
          </Field>
          {configs.length > 1 && (
            <Field label={tr("Setup configuration")} help={tr("The test definition names one; another can be tried here (`datapack --setup-config`).")}>
              <Choices value={config} onChange={setConfig} allowNone={tr("its own ({0})", td?.setup_config)} choices={configs.filter((c) => c !== td?.setup_config).map((c) => ({ value: c }))} />
            </Field>
          )}
          {Object.keys(userKeys).length > 0 && (
            <Field label={tr("Keys to give")} help={tr("Keys this test definition asks at each generation (its `user_keys`): no dictionary defines them. The values are remembered in this browser for the test definition.")}>
              <UserKeyInputs keys={userKeys} given={given} onGive={give} />
            </Field>
          )}
          {testdef && <BaselineVersions sid={sid} testdef={testdef} config={config} versions={versions} onChange={setVersions} datasets={datasets} setDatasets={setDatasets} />}
          <Field label={tr("Check against the lab")} help={tr("Also check that the lab has the lab stages and roles the setup asks for, and run the checks of each slot class, as the queue does on posting.")}>
            <Toggle value={check} onChange={setCheck} label={tr("check (slower)")} />
          </Field>
          <Field label={tr("Keys set by hand")} help={tr("Values given for this generation only, over the dictionaries (`datapack --set key=value`): nothing is written to the files. Setting a key no dictionary defines keeps the datapack conform. Overriding a defined key makes the datapack **non-conform**. Both are recorded in its `datapack.yml` and `baseline.yml`. A value is read as YAML: `3` is a number, `true` a boolean; quote it to keep it as text. The keys set here are remembered in this browser for each test definition (one with none remembered starts from those last set for another): check them before generating.")}>
            {recalled.from && rows.length > 0 && <div className="muted small">{trx("None remembered for this test definition: these are the keys last set for {0}.", <code>{recalled.from}</code>)}</div>}
            <KeysByHand rows={rows} onChange={setRows} status={keyStatus} missing={missingKeys}
              known={(defined || []).filter((d) => d.origin !== "<datapack>").map((d) => ({ value: d.key, description: `\`${d.value}\`${d.origin ? ` · ${d.origin}` : ""}` }))}
              emptyNote={tr("read and not defined: give it a value (not set until then)")} />
          </Field>
        </>
      )}
      {result && !result.ok && (
        <>
          <pre className="error-box">{result.error}</pre>
          {result.log && <details open><summary>{tr("Log")}</summary><LiveLog lines={result.log.split("\n")} /></details>}
          {undefinedIn(result.error).length > 0 && <p className="small">{trx("Undefined: {0}: go back to define {1} in a dictionary, or to set {2} by hand for this generation.", undefinedIn(result.error).map((k) => <code key={k}>{k} </code>), undefinedIn(result.error).length === 1 ? "it" : "them", undefinedIn(result.error).length === 1 ? "it" : "them")}</p>}
          <button onClick={() => {
            setFailed(result.error || "");
            setResult(null);
          }}>{tr("Back")}</button>
        </>
      )}
      {result?.ok && (
        <>
          {result.datapack?.skipped?.length > 0 && (
            <div className="banner warn list">
              {trx("Incomplete: {0} input(s) left out.", result.datapack.skipped.length)}
              <ul className="problems">{result.datapack.skipped.map((p: string, i: number) => <li key={i}><code>{p}</code></li>)}</ul>
            </div>
          )}
          {result.datapack?.versions_set_by_hand?.length > 0 && (
            <div className={classes("banner list", result.datapack.versions_set_by_hand.some((v: any) => v.overrides && !v.tag) ? "warn" : "info")}>
              {result.datapack.versions_set_by_hand.some((v: any) => v.overrides && !v.tag)
                ? <>{trx("{0}: a dataset version set for this generation is not a tag of its source.", <strong>{tr("Non-conform")}</strong>)}</>
                : <>{tr("Dataset versions set for this generation (each is a tag of its source, or the version written: the datapack stays conform).")}</>}
              <ul className="problems">{result.datapack.versions_set_by_hand.map((v: any) => (
                <li key={v.dataset}><code>{v.dataset} {v.version}</code>{v.overrides ? <>{" "}{trx("instead of {0}{1}", <code>{v.was}</code>, v.tag ? tr(" (a tag)") : tr(" (not a tag)"))}</> : <>{" "}{tr("(the version written)")}</>}</li>
              ))}</ul>
            </div>
          )}
          {result.datapack?.keys_set_by_hand?.length > 0 && (
            <div className={classes("banner list", result.datapack.keys_set_by_hand.some((k: any) => k.overrides) ? "warn" : "info")}>
              {result.datapack.keys_set_by_hand.some((k: any) => k.overrides)
                ? <>{trx("{0}: defined keys were overridden by hand.", <strong>{tr("Non-conform")}</strong>)}</>
                : <>{tr("Keys set by hand (none overrides a defined key: this does not make the datapack non-conform).")}</>}
              <ul className="problems">{result.datapack.keys_set_by_hand.map((k: any) => (
                <li key={k.key}><code>{k.key} = {text(k.value)}</code>{k.overrides ? <>{" "}{tr("overrides")}{" "}<code>{text(k.was)}</code>{k.origin && <>{" "}{trx("from {0}", k.origin)}</>}</> : <>{" "}{tr("(not defined by a dictionary)")}</>}</li>
              ))}</ul>
            </div>
          )}
          <p>
            <strong>{result.zip}</strong>: {result.files.length}{" "}{tr("files,")}{" "}{size(result.files.reduce((n: number, f: any) => n + f.size, 0))}.
            {result.datapack?.draft && <span className="badge warn" title={tr("Generated from uncommitted files")}>{" "}{tr("draft")}</span>}
          </p>
          {result.baseline && (
            <details className="small">
              <summary>{tr("Baseline: the revisions and versions it is built from")}</summary>
              <pre className="log">{typeof result.baseline === "string" ? result.baseline : JSON.stringify(result.baseline.datapack?.sources || result.baseline, null, 2)}</pre>
            </details>
          )}
          {posted && (
            <div className="banner ok">
              {tr("Posted as")}{" "}<button className="link" onClick={() => navigate(`/runs/${posted.id}`)}>{posted.id}</button>
              {posted.conform === false && <>{" "}{trx("(non-conform: {0})", (posted.problems || []).join("; "))}</>}
            </div>
          )}
          <div className="dialog-browser"><FileBrowser base={`edit/sessions/${sid}/datapack/${result.name}/files`} initial="datapack.yml"
            plot={`plot/datapacks/${sid}/${result.name}`} /></div>
          <details><summary>{trx("Log of the datapack tool{0}", logWarnings(result.log))}</summary><LiveLog lines={result.log.split("\n")} /></details>
        </>
      )}
    </Dialog>
  );
}

/** The versions of the baseline of a test definition, to change for one generation (datapack --dataset-version):
 *  nothing is written to the files (that is done in the Editor). */
export interface UserKeySpec { description?: string; choices?: any[] | null; note?: ReactNode }

/** A field for each key asked at each generation (user_keys): a list to pick from for its choices, else free text. */
export function UserKeyInputs({ keys, given, onGive }: {
  keys: Record<string, UserKeySpec>; given: Record<string, string>; onGive: (name: string, value: string) => void;
}) {
  return (
    <div className="user-keys">
      {Object.entries(keys).map(([name, spec]) => (
        <div key={name} className="user-key">
          <code>{name}</code>
          {spec.choices?.length
            ? <select value={given[name] ?? ""} onChange={(e) => onGive(name, e.target.value)}>
                <option value="">{tr("choose…")}</option>
                {spec.choices.map((c) => <option key={String(c)} value={String(c)}>{String(c)}</option>)}
              </select>
            : <input className="mono" value={given[name] ?? ""} placeholder="value" onChange={(e) => onGive(name, e.target.value)} />}
          <span className="muted small">{spec.description}{spec.description && spec.note ? " · " : ""}{spec.note}</span>
          {!String(given[name] ?? "").trim() && <span className="warn-text small">{tr("to give")}</span>}
        </div>
      ))}
    </div>
  );
}

function BaselineVersions({ sid, testdef, config, versions, onChange, datasets, setDatasets }: {
  sid: string; testdef: string; config: string | null; versions: Record<string, string>; onChange: (v: Record<string, string>) => void;
  datasets: any[] | null; setDatasets: (f: any[] | null | ((cur: any[] | null) => any[] | null)) => void;
}) {
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let current = true;
    setDatasets(null);
    (async () => {
      try {
        const found: any = await post(`edit/sessions/${sid}/synthesis`, { testdef, setup_config: config, versions: false, run_checks: false });
        if (!current) return;
        const baseline: any[] = found.baseline || [];
        setDatasets(baseline);
        setError(null);
        // the versions of each source, one source at a time (a remote can be slow)
        const pending = [...new Map(baseline.filter((d) => d.versions_pending).map((d) => [`${d.importer}|${d.source}`, d])).values()];
        await Promise.all(pending.map(async (src) => {
          const r: any = await post(`edit/sessions/${sid}/versions`, { importer: src.importer, source: src.source }).catch((e: any) => ({ versions: null, error: e.message }));
          if (!current) return;
          setDatasets((cur) => cur && cur.map((d) => d.importer === src.importer && d.source === src.source
            ? { ...d, versions: r.versions, tags: r.tags, versions_error: r.error, versions_pending: false } : d));
        }));
      } catch (e: any) {
        if (current) setError(e.message);
      }
    })();
    return () => { current = false; };
  }, [sid, testdef, config]);
  if (datasets && datasets.length === 0 && !error) return null;
  return (
    <Field label={tr("Baseline versions")} help={tr("The version of each dataset the datapack is built from. A version picked here is used **for this generation only** (`datapack --dataset-version`): nothing is written to the files, and a version other than the one written keeps the datapack conform when it is a **tag** of its source (a git tag, a release), and makes it **non-conform** otherwise (a branch, a commit). Both are recorded in its `datapack.yml` and `baseline.yml`. To change a version in the files, edit them in the Editor.")}>
      {error && <pre className="error-box">{error}</pre>}
      {!datasets && !error && <Spinner text={tr("Reading the baseline…")} />}
      {datasets && datasets.length > 0 && (
        <table className="grid compact baseline">
          <thead><tr><th>{tr("Dataset")}</th><th>{tr("Version for this generation")}</th></tr></thead>
          <tbody>
            {datasets.map((d) => {
              const value = versions[d.id] ?? "";
              const overrides = value.trim() !== "" && value.trim() !== d.version;
              const why = overrides ? versionProblem(d, value.trim()) : null;
              return (
                <tr key={d.id}>
                  <td><strong>{d.id}</strong>{d.name && <div className="muted small">{d.name}</div>}
                    {d.versions_pending && <div className="muted small"><Spinner text={tr("listing its versions…")} /></div>}
                    {d.versions_error && <div className="muted small" title={d.versions_error}>{trx("versions not listed: {0}", d.versions_error)}</div>}</td>
                  <td>
                    <div className="version-edit">
                      <input list={`gen-versions-${d.id}`} placeholder={d.version || d.written} value={value}
                        onChange={(e) => onChange({ ...versions, [d.id]: e.target.value })}
                        title={tr("Pick one of the versions available, or type one: for this generation only")} />
                      <datalist id={`gen-versions-${d.id}`}>
                        {(d.versions || []).map((v: string) => <option key={v} value={v}>{v === d.version ? "written" : ""}</option>)}
                      </datalist>
                      {value && <button className="small" onClick={() => onChange({ ...versions, [d.id]: "" })} title={tr("Use the version written")}>×</button>}
                    </div>
                    <div className="small">{overrides ? <>{trx("instead of {0}", <code>{d.version ?? d.written}</code>)}</> : <>{trx("written {0}", <code>{d.version ?? d.written}</code>)}</>}
                      {why && <span className="warn-text" title={tr("Only a tag of the source (a git tag, a release) keeps the datapack conform")}>{" "}{trx("· {0}: datapack will be {1}", why, <strong>{tr("non-conform")}</strong>)}</span>}
                      {d.versions && <span className="muted"> · {d.versions.length}{" "}{tr("available")}{d.versions[0] && d.versions[0] !== d.version ? tr(", latest {0}", d.versions[0]) : ""}</span>}</div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </Field>
  );
}

/** Why a version set by hand makes the datapack non-conform (null: a tag of its source, it stays conform). */
function versionProblem(d: any, version: string): string | null {
  if (d.versions && !d.versions.includes(version)) return tr("not listed by its source");
  return (d.tags || []).includes(version) ? null : tr("not a tag");
}

/** Conform or non-conform, as known before generating; the reasons on hover. */
function ConformBadge({ reasons }: { reasons: string[] }) {
  return reasons.length
    ? <span className="badge warn" title={tr("The datapack will be non-conform:\n") + reasons.map((r) => `• ${r}`).join("\n")}>{tr("non-conform")}</span>
    : <span className="badge ok" title={tr("Nothing found that makes it non-conform (the datapack tool checks again as it generates)")}>{tr("conform")}</span>;
}

const text = (value: unknown) => typeof value === "string" ? value : JSON.stringify(value);

/** The keys an error of the datapack tool says are undefined ('name' is undefined). */
function undefinedIn(error: string): string[] {
  return [...new Set([...(error || "").matchAll(/'([A-Za-z_]\w*(?:\.\w+)*)' is undefined/g)].map((m) => m[1]))];
}

type Check = { label: string; state: "running" | "ok" | "problems" | "error"; detail?: string; seconds?: number };

/** The checks before generating, as they go: running, then what each found and how long it took. */
function Checks({ checks }: { checks: Check[] }) {
  return (
    <ul className="gen-checks">
      {checks.map((c, i) => (
        <li key={i} className={c.state}>
          {c.state === "running" ? <Spinner text={`${c.label}…`} /> : <><span className="mark">{c.state === "ok" ? "✓" : "!"}</span> {c.label}</>}
          {c.detail && <span className="muted small"> · {c.detail}</span>}
          {c.seconds !== undefined && <span className="muted small"> · {c.seconds.toFixed(1)} s</span>}
        </li>
      ))}
    </ul>
  );
}

/** How long the generation has been running, and since when its log has not moved. */
function Elapsed({ started, lastLine }: { started: number; lastLine: number }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);
  const quiet = Math.round((now - lastLine) / 1000);
  return (
    <p className="muted small">
      {trx("Running for {0} s{1}", Math.round((now - started) / 1000), quiet >= 10 && <>{" "}{trx("· no output for {0} s: a long copy or command, or a stuck one (Stop ends it)", quiet)}</>)}
    </p>
  );
}

/** " (N warnings)" for the summary of a log that has any. */
export function logWarnings(log: string): string {
  const n = (log || "").split("\n").filter((line) => logLevel(line) === "log-warn").length;
  return n ? tr(" ({0} warning{1})", n, n === 1 ? "" : "s") : "";
}

/** How a line of the datapack tool's log stands out. A line the tool writes as a warning stays one, even when
 *  it quotes an error (a dataset not confirmed with --nocheck: the generation goes on). */
function logLevel(line: string): "log-error" | "log-warn" | undefined {
  if (/^\s*WARNING\b/.test(line)) return "log-warn";
  if (/\b(ERROR|Error|error:|fatal:|Traceback|failed)\b/.test(line)) return "log-error";
  return /WARNING|warning:/.test(line) ? "log-warn" : undefined;
}

/** The log of the datapack tool, scrolled to its last line while it grows; error lines stand out. */
export function LiveLog({ lines }: { lines: string[] }) {
  const box = useRef<HTMLPreElement>(null);
  useEffect(() => {
    const el = box.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [lines.length]);
  return (
    <pre className="log live-log" ref={box}>
      {lines.length === 0 ? <span className="muted">Starting…</span> : lines.map((line, i) => (
        <div key={i} className={logLevel(line)}>{line || "\u00a0"}</div>
      ))}
    </pre>
  );
}
