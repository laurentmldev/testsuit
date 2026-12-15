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

// Git on the workspace of the exploit mode, when its folder is in a git work tree (testsuit.exploit.editor.gitfolder):
// in the criteria editor's bar, as on the Datapacks page for the sequencer's tests repositories: the local changes
// (shown file by file, reverted), the commits not pushed and the upstream ones not pulled, Commit and push…, Pull….
import { useEffect, useState } from "react";
import { get, post } from "../api";
import { currentUsername, needs } from "../auth";
import { Dialog, Field, Text } from "../fields";
import { DiffView } from "../monaco";
import { CredentialsFields, LocalChangesDialog, splitPatch, useCredentials } from "../editor/Publish";
import { classes, notify, Spinner } from "../util";
import { i18nTexts, tr, trx } from "../i18n";

// the hints the server gives with a refused pull or push (testsuit.gittls, gitfolder, sequencer editor), translated here
i18nTexts(["check the credentials and their rights on the repository", "git does not trust the certificate of the git server (often a company's own certificate authority): give git that authority's certificate with [git] ssl_ca_info in testsuit.toml, or on Windows use the Windows certificate store with [git] ssl_backend = \"schannel\"", "the branch moved meanwhile: pull, then push again", "upstream changed files that have local changes here: commit and push them, or revert them, first", "the branch has commits that are not pushed: push them first", "the folder has commits that are not pushed: push them first", "the branch moved meanwhile: rebase the session on the latest revision and push again"]);

/** Dispatched on window when a pull or a revert changed the files of the workspace: the criteria editor reads
 *  them again. */
export const WORKSPACE_FILES_CHANGED = "testsuit-workspace-files-changed";
const AUTHOR = "tsq.author";          // the commit author, as the Editor's Review and push keeps it
const SSH = tr("SSH remote: the passphrase of your SSH key");
const NONE = tr("this machine's own git configuration (credential helper, SSH agent), as your own tools");

type GitStatus = {
  git: { branch: string | null; commit: string | null; tag: string | null; remote: string | null; upstream: string | null } | null;
  folder?: string; changes?: { status: string; path: string }[]; ahead?: number; behind?: number; login?: boolean;
};

/** The git state of the workspace and its actions, for the criteria editor's bar: nothing when the folder is in no
 *  git work tree. onChanged: the files changed (a pull, a revert). */
export function WorkspaceGit({ name, onChanged }: { name: string; onChanged: () => void }) {
  const [status, setStatus] = useState<GitStatus | null>(null);
  const [dialog, setDialog] = useState<null | "changes" | "push" | "pull">(null);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let stop = false;
    const check = () => {
      if (document.visibilityState !== "visible") return;
      get("git/status").then((s) => !stop && setStatus(s)).catch(() => undefined);
    };
    check();
    const t = window.setInterval(check, 3000);
    document.addEventListener("visibilitychange", check);
    return () => { stop = true; window.clearInterval(t); document.removeEventListener("visibilitychange", check); };
  }, [tick]);
  if (!status?.git) return null;
  const refresh = () => setTick((t) => t + 1);
  const changed = () => { refresh(); onChanged(); };
  const { branch, upstream } = status.git;
  const changes = status.changes || [];
  const ahead = status.ahead || 0;
  const behind = status.behind || 0;
  return (
    <>
      <span className="pill" title={tr("The revision of the workspace's folder{0}{1}", branch ? ` (branch ${branch})` : " (on no branch)", upstream ? `, following ${upstream}` : ", with no upstream branch")}>
        {branch ? <>{tr("branch")}{" "}<strong>{branch}</strong></> : tr("no branch")}{" "}{tr("at")}{" "}<code>{status.git.tag || status.git.commit?.slice(0, 10)}</code>
      </span>
      {changes.length > 0 && (
        <span className="chip warn" title={changes.map((c) => `${c.status} ${c.path}`).join("\n")}>
          {trx("{0} local change{1} not committed", changes.length, changes.length > 1 ? "s" : "")}
        </span>
      )}
      {ahead > 0 && <span className="chip warn">{trx("{0} commit{1} not pushed", ahead, ahead > 1 ? "s" : "")}</span>}
      {behind > 0 && <span className="chip info" title={tr("The upstream branch {0} has commits this folder does not (as last fetched)", upstream)}>{trx("{0} new upstream commit{1}", behind, behind > 1 ? "s" : "")}</span>}
      {changes.length > 0 && <button className="small" onClick={() => setDialog("changes")} title={tr("See the local changes file by file, download them as a patch, or revert them")}>{tr("Show changes…")}</button>}
      {branch && (changes.length > 0 || ahead > 0) &&
        <button className="small" onClick={() => setDialog("push")} title={tr("Review the changes, then commit, tag and push them in your name")} {...needs("editor")}>{tr("Commit and push…")}</button>}
      {!branch && changes.length > 0 && <span className="muted small" title={tr("Check a branch out to push")}>{tr("(no branch: cannot push)")}</span>}
      {branch && upstream && (
        <button className={classes("small", behind > 0 && "primary")} onClick={() => setDialog("pull")} {...needs("editor")}
                title={tr("Fetch the repository and bring the folder to the latest commit of its branch (commits pushed from elsewhere are only known after a fetch)")
                  + (changes.length ? tr(". The local changes stay; if upstream changed one of those files, nothing is pulled: commit and push, or revert, it first") : "")}>{tr("Pull…")}</button>
      )}
      {dialog === "changes" && <LocalChangesDialog name={name} base="git" onClose={() => setDialog(null)} onChanged={changed}
                                                   onPush={branch ? () => setDialog("push") : undefined} />}
      {dialog === "push" && <GitPushDialog login={!!status.login} onClose={() => { setDialog(null); refresh(); }} />}
      {dialog === "pull" && <GitPullDialog login={!!status.login} onClose={() => setDialog(null)} onPulled={() => { setDialog(null); changed(); }} />}
    </>
  );
}

function GitPullDialog({ login, onClose, onPulled }: { login: boolean; onClose: () => void; onPulled: () => void }) {
  const creds = useCredentials(true, login ? "token" : "none");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<any>(null);
  const pull = async () => {
    setBusy(true);
    try {
      const r = await post("git/pull", creds.value);
      if (r.ok) {
        notify(r.updated ? tr("pulled: now on {0}", r.git?.tag || r.commit.slice(0, 10)) : tr("already on the latest commit"));
        onPulled();
      } else setResult(r);
    } catch (e: any) {
      setResult({ ok: false, error: e.message });
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog title={tr("Pull the workspace")} onClose={onClose} footer={
      <button className="primary" disabled={busy || !creds.complete} onClick={pull}>{busy ? tr("Pulling…") : tr("Pull")}</button>
    }>
      <p>{tr("Fetches the branch of the workspace's repository and brings its folder to its latest commit (fast-forward only). The local changes stay, unless upstream changed one of those files; refused while there are commits not pushed.")}</p>
      {result && !result.ok && <div className="banner error"><strong>{tr("Not pulled:")}</strong> {result.error}{result.hint && <div>{tr(result.hint)}.</div>}</div>}
      <CredentialsFields creds={creds} none={NONE} ssh={SSH} help={tr("Your own, if the repository needs them to be read: used for this pull only, never stored.")} />
    </Dialog>
  );
}

function suggest(files: { status: string; path: string }[]): string {
  if (!files.length) return "";
  const verb = (s: string) => (s.startsWith("A") ? tr("Add") : s.startsWith("D") ? tr("Remove") : tr("Update"));
  if (files.length === 1) return `${verb(files[0].status)} ${files[0].path}`;
  const dirs = [...new Set(files.map((f) => f.path.split("/").slice(0, -1).join("/") || "."))];
  return tr("Update {0} files in {1}{2}", files.length, dirs.slice(0, 3).join(", "), dirs.length > 3 ? "…" : "");
}

/** Review the local changes of the workspace's folder, then commit them in the user's name, tag and push. */
function GitPushDialog({ login, onClose }: { login: boolean; onClose: () => void }) {
  const [diff, setDiff] = useState<any>(null);
  const [error, setError] = useState<string | null>(null);
  const [file, setFile] = useState<string | null>(null);
  const stored = (() => {
    try {
      return JSON.parse(localStorage.getItem(AUTHOR) || "{}");
    } catch {
      return {};
    }
  })();
  const [name, setName] = useState<string>(stored.name || currentUsername() || "");
  const [email, setEmail] = useState<string>(stored.email || "");
  const [tag, setTag] = useState("");
  const [message, setMessage] = useState("");
  // with login on, the app may serve several users from one account: their own credentials, never the account's
  const creds = useCredentials(!login, login ? "token" : "none");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<any>(null);
  useEffect(() => {
    get("git/diff").then((d) => {
      setDiff(d);
      setMessage((m) => m || suggest(d.files));
      setFile(d.files[0]?.path || null);
    }).catch((e) => setError(e.message));
  }, []);
  const push = async () => {
    setBusy(true);
    try {
      localStorage.setItem(AUTHOR, JSON.stringify({ name, email }));
    } catch { /* private window: the author is not remembered */ }
    try {
      setResult(await post("git/push", { message, author_name: name, author_email: email, tag: tag || null, ...creds.value }));
    } catch (e: any) {
      setResult({ ok: false, error: e.message });
    } finally {
      setBusy(false);
    }
  };
  const files = diff ? splitPatch(diff.patch) : {};
  if (result?.ok)
    return (
      <Dialog title={tr("Pushed")} onClose={onClose} footer={<button className="primary" onClick={onClose}>{tr("Close")}</button>}>
        <p>{trx("Commit {0} pushed to {1}{2}.", <code>{result.commit.slice(0, 10)}</code>, <strong>{result.branch}</strong>, result.tag && <>{" "}{trx("with the tag {0}", <code>{result.tag}</code>)}</>)}</p>
      </Dialog>
    );
  const nothing = diff && !diff.files.length && !diff.ahead;
  return (
    <Dialog title={tr("Review and push")} onClose={onClose} wide footer={
      <button className="primary" disabled={busy || !diff || nothing || (diff.files.length > 0 && !message.trim()) || !name.trim() || !email.trim() || !creds.complete} onClick={push}>
        {busy ? tr("Pushing…") : tr("Push to {0}", diff?.branch || "")}
      </button>
    }>
      {error && <pre className="error-box">{error}</pre>}
      {!diff && !error && <Spinner text={tr("Reading the local changes…")} />}
      {nothing && <p>{tr("No local change and no commit not pushed: nothing to push.")}</p>}
      {diff && !diff.files.length && diff.ahead > 0 && <p>{trx("No local change: the {0} commit{1} not pushed go{2} as {3}.", diff.ahead, diff.ahead > 1 ? "s" : "", diff.ahead > 1 ? "" : "es", diff.ahead > 1 ? tr("they are") : tr("it is"))}</p>}
      {diff && diff.files.length > 0 && (
        <>
          <p className="muted small">{trx("The changes of the workspace's folder only{0}; files outside it are left as they are.{1}", diff.folder ? <> (<code>{diff.folder}</code>)</> : null, diff.ahead ? tr(" The {0} commit{1} not pushed go with it.", diff.ahead, diff.ahead > 1 ? "s" : "") : "")}</p>
          <div className="publish">
            <div className="diff-files">
              {diff.files.map((f: any) => (
                <div key={f.path} className={classes("tree-row", file === f.path && "selected")} onClick={() => setFile(f.path)}>
                  <span className={classes("status", `st-${f.status[0]}`)}>{f.status[0]}</span> {f.path}
                </div>
              ))}
            </div>
            <div className="diff-view">
              {file && files[file] ? <DiffView key={file} original={files[file].before} modified={files[file].after} height={260} /> : <p className="muted">{file ? tr("binary or renamed file") : ""}</p>}
            </div>
          </div>
        </>
      )}
      {result && !result.ok && (
        <div className="banner error">
          <strong>{tr("Not pushed:")}</strong> {result.error}
          {result.hint && <div>{trx("{0}. Your changes are still in the folder.", tr(result.hint))}</div>}
        </div>
      )}
      {diff && diff.files.length > 0 && (
        <Field label={tr("Message")} help={tr("The commit message: what changed and why.")} wide>
          <Text multiline value={message} onChange={setMessage} />
        </Field>
      )}
      <div className="inline-fields">
        <Field label={tr("Author")} help={tr("Commits are made in your name. Kept in this browser.")}><Text value={name} onChange={setName} placeholder={tr("Your Name")} /></Field>
        <Field label="E-mail"><Text value={email} onChange={setEmail} placeholder={tr("you@example.com")} /></Field>
        <Field label={tr("Tag")} help={tr("An annotated tag on the commit, pushed with it.")}><Text mono value={tag} onChange={setTag} placeholder="none" /></Field>
      </div>
      <CredentialsFields creds={creds} none={NONE} ssh={SSH} help={login
        ? tr("Your own, needed for every push and its tag: used for this push only, never stored.")
        : tr("Your own, typed for this push only and never stored; or none, to push with this machine's own git configuration.")} />
    </Dialog>
  );
}
