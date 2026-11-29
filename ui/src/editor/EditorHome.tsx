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

// Editor mode, start page (sequencer README, section 13.2): the repositories it can edit, the editing sessions.
import { useState } from "react";
import { del, post, useResource } from "../api";
import { ago, attempt, Markdown, navigate, Spinner } from "../util";
import { tr, trx } from "../i18n";

const INTRO = tr("The Editor changes the YAML files the sequencer and the datapack tool read, and nothing else: whatever it does can also be done with a text editor and git.\n\n- Each **editing session** works on one repository, in place or in a scratch clone on a branch, where half-done changes never reach the running lab.\n- Forms fill the files for you, with the choices the lab and the tests offer, and keep your comments and layout.\n- **In place**, ticked by default, edits the folder itself instead of a clone: the sequencer's copy, with whatever else it holds; closing such a session keeps the files. Untick it to work in a scratch clone on a branch (git work trees only).\n- **Review and push** commits your changes in your name and pushes them, with credentials used for that push only.\n- A pushed lab change is applied only when you click **Reload** (`tsq lab reload --pull`). Test definitions are used the next time a datapack is generated.");

export function EditorHome() {
  const home = useResource<any>("edit");
  const [branch, setBranch] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [inPlace, setInPlace] = useState<Record<string, boolean>>({});
  if (home.error) return <div className="page"><div className="error-box">{home.error}</div></div>;
  const open = async (repo: string, plain = false) => {
    setBusy(repo);
    const local = plain || (inPlace[repo] ?? true);
    const s = await attempt(() => post("edit/sessions", { repo, branch: local ? null : branch[repo] || null, local }));
    setBusy(null);
    if (s) navigate(`edit/${s.id}`);
  };
  const close = async (s: any) => {
    if (!s.local && s.changed && !window.confirm(tr("Session {0} has {1} changed file(s) that were not pushed. Close it and drop them?", s.id, s.changed))) return;
    await attempt(() => del(`edit/sessions/${s.id}`), tr("session closed"));
    home.refresh();
  };
  return (
    <div className="page editor-home">
      <div className="page-head"><h2>{tr("Editor")}</h2></div>
      <Markdown text={INTRO} className="intro" />
      <h3>{tr("Repositories")}</h3>
      {!home.data && <Spinner className="block" text={tr("Reading the repositories and their git state…")} />}
      <div className="cards">
        {(home.data?.repositories || []).map((r: any) => (
          <div key={r.id} className="card repo">
            <div className="card-head"><strong>{r.label}</strong></div>
            <div className="muted small mono repo-folder" title={r.folder}>{r.folder}</div>
            {r.git ? (
              <dl className="repo-git small">
                <dt>{tr("commit")}</dt><dd><code title={r.git.commit}>{r.git.commit?.slice(0, 10)}</code>{r.git.clean === false && <span className="muted">{" "}{tr("(local changes)")}</span>}</dd>
                {r.git.tag && <><dt>{tr("tag")}</dt><dd><code>{r.git.tag}</code></dd></>}
                {r.git.branch && <><dt>{tr("branch")}</dt><dd><code>{r.git.branch}</code></dd></>}
                {r.git.repo && <><dt>{tr("from")}</dt><dd><code title={r.git.repo}>{r.git.repo}</code></dd></>}
              </dl>
            ) : <div className="small muted">{tr("not a git work tree: it can only be edited in place")}</div>}
            <label className="small in-place" title={tr("Edit the folder itself, without a clone: changes are saved where the sequencer reads them")}>
              <input type="checkbox" checked={!r.git || (inPlace[r.id] ?? true)} disabled={!r.git}
                onChange={(e) => setInPlace({ ...inPlace, [r.id]: e.target.checked })} />{" "}{tr("in place (no clone)")}
            </label>
            <div className="card-actions">
              {r.git && !(inPlace[r.id] ?? true) && <input placeholder={r.git?.branch || tr("branch (default: the upstream default)")} value={branch[r.id] || ""}
                onChange={(e) => setBranch({ ...branch, [r.id]: e.target.value })} title={tr("Branch the session works on and pushes to")} />}
              <button className="primary" disabled={busy === r.id} onClick={() => open(r.id, !r.git)}>
                {busy === r.id ? <><span className="spinner" aria-hidden="true" />{!r.git || (inPlace[r.id] ?? true) ? tr("Opening…") : tr("Cloning…")}</> : r.kind === "lab" ? tr("Edit the lab") : tr("Edit the tests")}
              </button>
            </div>
          </div>
        ))}
      </div>
      <h3>{tr("Editing sessions")}</h3>
      {home.data && (home.data.sessions || []).length === 0 && <p className="muted">{tr("No session yet.")}</p>}
      <table className="grid">
        <tbody>
          {(home.data?.sessions || []).map((s: any) => (
            <tr key={s.id}>
              <td><a href={`#/edit/${s.id}`}><strong>{s.repo === "lab" ? tr("Lab") : s.folder}</strong></a> <span className="muted small">{s.id}</span></td>
              <td>{s.local && <span className="badge info">{tr("in place")}</span>} {s.git === false ? tr("files only") : tr("branch {0}", s.branch || "detached")}</td>
              <td>{s.changed == null ? "" : s.changed ? <span className="banner warn inline">{trx("{0} changed file{1}", s.changed, s.changed > 1 ? "s" : "")}</span> : tr("no change")}</td>
              <td>{s.pushed?.length ? tr("{0} push(es), last {1}", s.pushed.length, ago(s.pushed[s.pushed.length - 1].at)) : ""}</td>
              <td className="muted">{trx("opened {0}", ago(s.created_at))}</td>
              <td><button className="small" onClick={() => navigate(`edit/${s.id}`)}>{tr("Open")}</button> <button className="small" onClick={() => close(s)}>{tr("Close")}</button></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
