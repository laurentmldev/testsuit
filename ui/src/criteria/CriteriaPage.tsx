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

// The two hosts of the criteria editor: the sequencer mode on an editing session (#/criteria/<session>),
// and the exploit mode of the testsuit app on its folder (#/criteria).
import { useCallback, useEffect, useMemo, useState } from "react";
import { get } from "../api";
import { navigate, setQuery, useRoute, type Route } from "../util";
import { restAdapter, type Overview } from "./adapter";
import { CriteriaEditor } from "./CriteriaEditor";
import { useTabTitle } from "../title";
import { currentWorkspace, type ExploitMode } from "./FolderPicker";
import { PersonalBadge } from "../editor/workspace";
import { tr, trx } from "../i18n";
import { WORKSPACE_FILES_CHANGED, WorkspaceGit } from "./WorkspaceGit";

function GitTag({ ov }: { ov: Overview | null }) {
  if (!ov?.git) return null;
  return (
    <span className="pill" title={tr("Commit and push with your own git tools")}>
      {tr("branch")}{" "}<strong>{ov.git.branch}</strong>{ov.git.changed ? tr(", {0} file(s) changed", ov.git.changed) : tr(", no change")}
    </span>
  );
}

export function SessionCriteriaPage({ sid, route }: { sid: string; route: Route }) {
  const adapter = useMemo(() => restAdapter(`edit/sessions/${sid}/criteria`, sid, sid), [sid]);
  const file = route.query.get("file");
  const scope = route.query.get("scope");
  const [session, setSession] = useState<any>(null);
  useEffect(() => { get(`edit/sessions/${sid}`).then(setSession).catch(() => setSession(null)); }, [sid]);
  const onFile = useCallback((p: string | null) => setQuery("file", p), []);
  useTabTitle(tr("Criteria{0}", scope ? ` · ${scope.split("/").pop()}` : ""));
  return (
    <CriteriaEditor adapter={adapter} file={file} onFile={onFile} scope={scope} bar={(ov) => (
      <div className="session-bar">
        <strong>{tr("Criteria")}</strong>
        {scope && <span className="muted">{trx("of {0}", <code>{scope}</code>)}</span>}
        {session && <span className="pill">{session.repo}{session.branch ? ` · ${session.branch}` : ""}</span>}
        {!session?.local && <GitTag ov={ov} />}
        <span style={{ flex: 1 }} />
        {scope && <button className="small" onClick={() => setQuery("scope", null)} title={tr("Every scenario of the repository")}>{tr("All scenarios")}</button>}
        <button className="small" onClick={() => navigate(`edit/${sid}`, { file: file || undefined })} title={tr("The other files of the repository, review and push")}>{tr("Open in the Editor")}</button>
      </div>
    )} />
  );
}

/** The workspace of this browser, shared by the Run and Edit subtabs of the exploit mode: its folder, its git
 *  state and actions (when it is in a git work tree), and Change workspace…. */
export function ExploitWorkspaceBar({ mode, onFolder }: { mode: ExploitMode; onFolder: () => void }) {
  const workspace = currentWorkspace(mode);
  const folder = workspace?.folder || mode.folder;
  const folderName = workspace?.id || folder?.split(/[\\/]/).filter(Boolean).pop() || folder || "";
  return (
    <div className="x-workspace-bar">
      <span className="muted small">{tr("Workspace")}</span>
      <code className="folder-path-pill" title={tr("The folder of the workspace {0} of this browser: {1}", workspace?.id || "", folder)}><bdi>{folder}</bdi></code>
      <PersonalBadge repository={workspace} />
      <WorkspaceGit name={folderName} onChanged={() => window.dispatchEvent(new Event(WORKSPACE_FILES_CHANGED))} />
      <button className="small" onClick={onFolder} title={tr("Work on another workspace in this browser, or add a folder")}>{tr("Change workspace…")}</button>
    </div>
  );
}

/** The criteria editor of the exploit mode (#/criteria), on the workspace of this browser (shown, with its git
 *  actions, by ExploitWorkspaceBar above the Run and Edit subtabs; here when there are no such subtabs). */
export function ExploitCriteriaPage({ mode, onFolder, withBar }: { mode: ExploitMode; onFolder: () => void; withBar: boolean }) {
  const workspace = currentWorkspace(mode);
  // labelled by the workspace: what this browser remembers of it (the file last opened in each card) is its own
  const adapter = useMemo(() => restAdapter("criteria", workspace?.id || "local"), [workspace?.id]);
  const route = useRoute();
  const file = route.query.get("file");
  const onFile = useCallback((p: string | null) => setQuery("file", p), []);
  const folder = workspace?.folder || mode.folder;
  const folderName = workspace?.id || folder?.split(/[\\/]/).filter(Boolean).pop() || folder || "";
  useTabTitle(tr("Criteria{0}", folderName ? ` · ${folderName}` : ""));
  // the same last browsed location as the Run page's scenario picker
  return <CriteriaEditor adapter={adapter} file={file} onFile={onFile} memory="exploit-scenarios" onDisk bar={withBar ? () => (
    <div className="session-bar"><ExploitWorkspaceBar mode={mode} onFolder={onFolder} /></div>) : undefined} />;
}
