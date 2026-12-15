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

// The workspaces of the exploit mode of the testsuit app (README, "Workspaces"): folders of the machine, shared ones
// (testsuit.toml, or added by an admin) and personal ones (login on: an editor's own). Each browser works on one of
// them, picked in the top bar (remembered in this browser); a folder is picked when there is none yet (the first
// launch from the shortcut).

import { needs, needsWorkspace, personalWorkspaces } from "../auth";
import { useEffect, useState } from "react";
import { del, get, post, setExploitWorkspace } from "../api";
import { Dialog } from "../fields";
import { PersonalBadge, WorkspaceScope } from "../editor/workspace";
import { classes, notify } from "../util";
import { tr, trx } from "../i18n";

export type XWorkspace = {
  id: string; folder: string; name: string; personal: boolean; owner: string | null; by: string | null;
  at: number | null; config: boolean; default: boolean;
};

export type ExploitMode = {
  folder: string | null; testsuit: string; recent?: string[];
  workspace?: string | null; workspaces?: XWorkspace[];     // the default one (the shared one opened last), the list
};

type Listing = { path: string; parent: string | null; folders: string[] };

const KEY = "testsuit.exploit.workspace";

const sep = (path: string) => (path.includes("\\") && !path.includes("/") ? "\\" : "/");
const join = (path: string, name: string) => (path.endsWith(sep(path)) ? path + name : path + sep(path) + name);

/** The workspace this browser works on: the one picked here before, while it is listed, else the default one. */
export function currentWorkspace(mode: ExploitMode | null): XWorkspace | null {
  const list = mode?.workspaces || [];
  let picked: string | null = null;
  try { picked = localStorage.getItem(KEY); } catch { /* no storage: the default one */ }
  return list.find((w) => w.id === picked) || list.find((w) => w.id === mode?.workspace) || list[0] || null;
}

/** Work on another workspace in this browser (the page reloads on it). */
function pick(id: string) {
  try { localStorage.setItem(KEY, id); } catch { /* the default one at the next load */ }
  setExploitWorkspace(id);
  if (!/^#\/(criteria|exploit|plot|extract)/.test(window.location.hash)) window.location.hash = "#/exploit";
  window.location.reload();
}

/** Browse the folders of the machine and add one as a workspace, then work on it. */
export function FolderPicker({ mode }: { mode: ExploitMode }) {
  const [listing, setListing] = useState<Listing | null>(null);
  const [typed, setTyped] = useState("");
  const [history, setHistory] = useState<string[]>([]);     // the folders shown before, the last one on top
  const [busy, setBusy] = useState(false);
  const canPersonal = personalWorkspaces();
  const [personal, setPersonal] = useState(canPersonal && !!needs("admin").disabled);
  // back: going to the folder shown before, taken off the history; else the one left is put on it
  const browse = (path?: string, back = false) =>
    get<Listing>(path ? `x/folders?path=${encodeURIComponent(path)}` : "x/folders")
      .then((l) => {
        if (back) setHistory((h) => h.slice(0, -1));
        else if (listing && listing.path !== l.path) setHistory((h) => [...h, listing.path]);
        setListing(l);
        setTyped(l.path);
      })
      .catch((e) => notify(String(e.message || e), "error"));
  const previous = history[history.length - 1];
  useEffect(() => { browse(currentWorkspace(mode)?.folder || mode.folder || mode.recent?.[0] || undefined); }, []);
  const open = async (path: string) => {
    setBusy(true);
    try {
      const added = await post<XWorkspace>("x/workspaces", { path, personal: canPersonal && personal });
      pick(added.id);
    } catch (e: any) {
      notify(String(e.message || e), "error");
      setBusy(false);
    }
  };
  const listed = new Set((mode.workspaces || []).map((w) => w.folder));
  const recent = (mode.recent || []).filter((f) => !listed.has(f));
  const allowed = canPersonal ? needs("editor") : needs("admin");
  return (
    <div className="folder-picker">
      {canPersonal && <WorkspaceScope personal={personal} onChange={setPersonal} />}
      {recent.length > 0 && (
        <section>
          <h4>{tr("Opened before")}</h4>
          <ul className="folder-list">
            {recent.map((f) => (
              <li key={f}><button className="link mono" disabled={busy || allowed.disabled} onClick={() => open(f)} title={tr("Add this folder as a workspace, and work on it")}>{f}</button></li>
            ))}
          </ul>
        </section>
      )}
      <section>
        <h4>{tr("Browse")}</h4>
        <form className="folder-path" onSubmit={(e) => { e.preventDefault(); browse(typed); }}>
          <button type="button" className="small icon-only" disabled={!previous} onClick={() => browse(previous, true)}
                  aria-label={tr("Back")} title={previous ? tr("Back to the folder shown before: {0}", previous) : tr("Back to the folder shown before (none yet)")}>
            <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"
                 strokeLinejoin="round" aria-hidden="true"><path d="M19 12H5M11 6l-6 6 6 6" /></svg>
          </button>
          <button type="button" className="small icon-only" disabled={!listing?.parent} onClick={() => listing?.parent && browse(listing.parent)}
                  aria-label={tr("Parent folder")} title={listing?.parent ? tr("Up to the parent folder: {0}", listing.parent) : tr("Up to the parent folder (none: this is the top)")}>
            <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"
                 strokeLinejoin="round" aria-hidden="true"><path d="M12 19V5M6 11l6-6 6 6" /></svg>
          </button>
          <input className="mono" value={typed} onChange={(e) => setTyped(e.target.value)} spellCheck={false}
                 aria-label={tr("Folder path")} title={tr("Type a path and press Enter to go there")} />
          <button type="submit" className="small">{tr("Go")}</button>
        </form>
        <ul className="folder-list tree-box">
          {listing?.parent && <li><button className="link" onClick={() => browse(listing.parent!)}>..</button></li>}
          {listing?.folders.map((name) => (
            <li key={name}><button className="link" onClick={() => browse(join(listing.path, name))}>{name}</button></li>
          ))}
          {listing && listing.folders.length === 0 && <li className="muted">{tr("no subfolder")}</li>}
        </ul>
        <div className="folder-go">
          <button className="primary" disabled={!listing || busy || allowed.disabled} title={allowed.title} onClick={() => listing && open(listing.path)}>
            {listed.has(listing?.path || "") ? tr("Work on this folder") : tr("Add this folder")}
          </button>
          {listing && <code className="muted">{listing.path}</code>}
        </div>
      </section>
    </div>
  );
}

/** The whole page when there is no workspace yet. */
export function FolderPickerPage({ mode }: { mode: ExploitMode }) {
  return (
    <div className="page folder-picker-page">
      <h2>{tr("Choose the folder to work on")}</h2>
      <p className="muted">{trx("A workspace of the exploit mode: a tests repository, a test definition, a folder of scenarios… It is listed again at the next launch, and you can add others, and switch between them, from the top bar ({0} and {1} in {2} list some for everybody).", <code>exploit.folder</code>, <code>exploit.folders</code>, <code>testsuit.toml</code>)}</p>
      <FolderPicker mode={mode} />
    </div>
  );
}

/** The workspaces, the one of this browser marked: switch, remove, or add a folder. */
function WorkspacesDialog({ mode, onClose }: { mode: ExploitMode; onClose: () => void }) {
  const current = currentWorkspace(mode);
  const [adding, setAdding] = useState(!(mode.workspaces || []).length);
  const remove = async (w: XWorkspace) => {
    try {
      await del(`x/workspaces/${encodeURIComponent(w.id)}`);
      notify(tr("workspace {0} removed from the list (its folder is left as it is)", w.id));
      if (w.id === current?.id) {
        try { localStorage.removeItem(KEY); } catch { /* nothing remembered */ }
      }
      window.location.reload();
    } catch (e: any) {
      notify(String(e.message || e), "error");
    }
  };
  return (
    <Dialog title={tr("Workspaces")} onClose={onClose} footer={
      <button className="small" onClick={() => setAdding(!adding)} {...(personalWorkspaces() ? needs("editor") : needs("admin"))}>
        {adding ? tr("Hide the folders") : tr("Add a folder…")}</button>
    }>
      <p className="muted small">{trx("The one you work on in this browser; other browsers pick their own. Shared ones are listed for everybody{0}.", personalWorkspaces() ? tr(", personal ones for their owner and the admins") : "")}</p>
      <ul className="x-workspaces">
        {(mode.workspaces || []).map((w) => (
          <li key={w.id} className={classes(w.id === current?.id && "selected")}>
            <button type="button" className="link" onClick={() => w.id !== current?.id && pick(w.id)}
                    title={w.id === current?.id ? tr("The workspace of this browser") : tr("Work on this workspace in this browser")}>
              <strong>{w.id}</strong></button>
            <PersonalBadge repository={w} />
            {w.default && <span className="badge" title={tr("Served to the browsers that picked none (the shared workspace opened last)")}>{tr("default")}</span>}
            <code className="muted small">{w.folder}</code>
            <span className="spacer" />
            {w.config
              ? <button className="small" disabled title={tr("Set in testsuit.toml (exploit.folder, exploit.folders): remove it there")}>{tr("Remove")}</button>
              : <button className="small" onClick={() => remove(w)} {...needsWorkspace(w.owner, tr("Take it off the list (its folder is not touched)"))}>{tr("Remove")}</button>}
          </li>
        ))}
      </ul>
      {adding && <FolderPicker mode={mode} />}
    </Dialog>
  );
}

/** The workspace of this browser in the top bar: switched, added or removed from there. */
export function FolderButton({ mode, open, setOpen }: { mode: ExploitMode; open: boolean; setOpen: (o: boolean) => void }) {
  const w = currentWorkspace(mode);
  return (
    <>
      <button className="small folder-button" onClick={() => setOpen(true)}
              title={tr("The workspace of the exploit mode in this browser: {0}{1}. Click to switch, add or remove one.", w ? `${w.id}, ${w.folder}` : "none yet", w?.personal ? ` (personal, ${w.owner})` : "")}>
        <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round"
             strokeLinejoin="round" aria-hidden="true"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" /></svg>
        <span>{w?.id || tr("no folder")}</span>
        {(mode.workspaces || []).length > 1 && <span className="count">{mode.workspaces!.length}</span>}
      </button>
      {open && <WorkspacesDialog mode={mode} onClose={() => setOpen(false)} />}
    </>
  );
}

/** Stop the testsuit app (the shortcut has no console to stop it from). */
export function StopApp({ onStopped }: { onStopped: () => void }) {
  const [stopping, setStopping] = useState(false);
  const stop = async () => {
    try {
      await post("app/stop");
      onStopped();
    } catch (e: any) {
      notify(String(e.message || e), "error");
    }
    setStopping(false);
  };
  return (
    <>
      <button className="small" onClick={() => setStopping(true)} {...needs("admin", tr("Stop the testsuit app (and the tsqd it started)"))}>{tr("Stop testsuit…")}</button>
      {stopping && (
        <Dialog title={tr("Stop testsuit?")} onClose={() => setStopping(false)} footer={<>
          <button onClick={() => setStopping(false)}>{tr("Cancel")}</button>
          <button className="primary" onClick={stop}>{tr("Stop")}</button>
        </>}>
          <p>{trx("The server of this page stops, and the runs going on with it (the sequencer's are killed, their results packed). Your files are saved as you edit them. Launch it again from its shortcut or with {0}.", <code>testsuit</code>)}</p>
        </Dialog>
      )}
    </>
  );
}

/** What is left once the app is stopped. */
export function AppStopped() {
  return (
    <div className="page folder-picker-page">
      <h2>{tr("testsuit is stopped")}</h2>
      <p className="muted">{tr("You can close this tab.")}</p>
    </div>
  );
}
