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

// Review the changes of the session and push them (sequencer README, section 13.2): the diff, a commit message
// and an optional tag, the author (kept in this browser), and credentials used for this push only.
import { useEffect, useState } from "react";
import { get, post, url } from "../api";
import { Choices, Dialog, Field, Text } from "../fields";
import { DiffView } from "../monaco";
import { attempt, classes, Markdown, notify, Spinner } from "../util";
import { needs } from "../auth";
import { SessionContext, useSession, useSessionData } from "./state";
import { tr, trx } from "../i18n";

const AUTHOR = "tsq.author";

function nextTag(tag?: string | null): string {
  const m = tag?.match(/^(.*?)(\d+)$/);
  return m ? `${m[1]}${Number(m[2]) + 1}` : "";
}

/** One diff per file, out of a unified patch. */
export function splitPatch(patch: string): Record<string, { before: string; after: string }> {
  const result: Record<string, { before: string; after: string }> = {};
  for (const chunk of patch.split(/^diff --git /m).slice(1)) {
    const name = chunk.match(/^\+\+\+ b\/(.+)$/m)?.[1] || chunk.match(/^--- a\/(.+)$/m)?.[1] || chunk.split("\n")[0];
    const before: string[] = [];
    const after: string[] = [];
    let inHunk = false;
    for (const line of chunk.split("\n")) {
      if (line.startsWith("@@")) {
        if (inHunk) {
          before.push("⋯");
          after.push("⋯");
        }
        inHunk = true;
        continue;
      }
      if (!inHunk) continue;
      if (line.startsWith("-")) before.push(line.slice(1));
      else if (line.startsWith("+")) after.push(line.slice(1));
      else if (line.startsWith(" ")) {
        before.push(line.slice(1));
        after.push(line.slice(1));
      }
    }
    result[name] = { before: before.join("\n"), after: after.join("\n") };
  }
  return result;
}

export function PublishDialog({ onClose }: { onClose: () => void }) {
  const { sid, info } = useSession();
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
  const [name, setName] = useState<string>(stored.name || "");
  const [email, setEmail] = useState<string>(stored.email || "");
  const lastTag = [...(info.pushed || [])].reverse().find((p: any) => p.tag)?.tag;
  const [tag, setTag] = useState<string>(nextTag(lastTag));
  const [message, setMessage] = useState("");
  const creds = useCredentials();                              // the user's own: never those of tsqd
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<any>(null);

  const load = () => get(`edit/sessions/${sid}/diff`).then((d) => {
    setDiff(d);
    if (!message) setMessage(suggest(d.files));
    setFile(d.files[0]?.path || null);
  }).catch((e) => setError(e.message));
  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sid]);

  const credentials = creds.value;
  const push = async () => {
    setBusy(true);
    try {
      localStorage.setItem(AUTHOR, JSON.stringify({ name, email }));
    } catch {
      // private window: the author is not remembered
    }
    try {
      setResult(await post(`edit/sessions/${sid}/push`, { message, author_name: name, author_email: email, tag: tag || null, ...credentials }));
    } catch (e: any) {
      setResult({ ok: false, error: e.message });
    } finally {
      setBusy(false);
    }
  };
  const rebase = async () => {
    setBusy(true);
    const r = await attempt(() => post(`edit/sessions/${sid}/rebase`, credentials));
    setBusy(false);
    if (r?.ok) {
      setResult(null);
      load();
    } else if (r) setResult({ ok: false, error: r.error + (r.conflicts?.length ? `: ${r.conflicts.join(", ")}` : ""), hint: r.hint });
  };

  const files = diff ? splitPatch(diff.patch) : {};
  if (result?.ok)
    return (
      <Dialog title={tr("Pushed")} onClose={onClose} footer={<button className="primary" onClick={onClose}>{tr("Close")}</button>}>
        <p>{trx("Commit {0} pushed to {1}{2}.", <code>{result.commit.slice(0, 10)}</code>, <strong>{result.branch}</strong>, result.tag && <>{" "}{trx("with the tag {0}", <code>{result.tag}</code>)}</>)}</p>
        {info.kind === "lab" ? (
          <>
            <Markdown text={tr("The running lab is not changed by a push: the operator reloads it when the lab is idle enough. The **Lab** page now shows that a newer configuration is published.")} />
            <button onClick={() => attempt(() => post("lab/reload", { pull: true, revision: result.tag || null }), tr("lab reloaded"))}>{tr("Pull and reload the lab now")}</button>
          </>
        ) : <p>{tr("The next datapacks generated from this repository will carry this revision.")}</p>}
      </Dialog>
    );
  return (
    <Dialog title={tr("Review and push")} onClose={onClose} wide footer={
      <>
        {result && !result.ok && result.hint?.startsWith("the branch moved") && <button onClick={rebase} disabled={busy}>{tr("Rebase on the latest revision")}</button>}
        <button className="primary" disabled={busy || !diff?.files.length || !message.trim() || !name.trim() || !email.trim() || !creds.complete} onClick={push}>
          {busy ? tr("Pushing…") : tr("Push to {0}", diff?.branch || info.branch)}
        </button>
      </>
    }>
      {error && <pre className="error-box">{error}</pre>}
      {(diff?.detached ?? info.detached) && (
        <p className="muted">{trx("The {0} is on no branch (detached HEAD, such as a checkout of a tag): the commit is made on top of {1} and pushed to the branch {2}. The folder stays on the pushed commit.", info.kind === "lab" ? tr("lab folder") : "folder", <code>{(diff?.base || info.base || "").slice(0, 10)}</code>, <strong>{diff?.branch || info.branch}</strong>)}</p>
      )}
      {diff && !diff.files.length && <p>{tr("No change since the session started: nothing to push.")}</p>}
      {diff && diff.files.length > 0 && (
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
      )}
      {result && !result.ok && (
        <div className="banner error">
          <strong>{tr("Not pushed:")}</strong> {result.error}
          {result.hint && <div>{trx("{0}. Your changes are still in the session.", tr(result.hint))}</div>}
        </div>
      )}
      <Field label={tr("Message")} help={tr("The commit message: what changed and why, for whoever reads the history of the lab or the tests.")} wide>
        <Text multiline value={message} onChange={setMessage} />
      </Field>
      <div className="inline-fields">
        <Field label={tr("Author")} help={tr("Commits are made in your name, as if you had pushed from your own checkout. Kept in this browser.")}><Text value={name} onChange={setName} placeholder={tr("Your Name")} /></Field>
        <Field label="E-mail"><Text value={email} onChange={setEmail} placeholder={tr("you@example.com")} /></Field>
        <Field label={tr("Tag")} help={tr("An annotated tag on the commit, pushed with it. {0}{1}", info.kind === "lab" ? "Operators reload the lab at a tag: `tsq lab reload --pull <tag>`." : "Datapacks record the revision they come from.", lastTag ? ` Last tag of this session: \`${lastTag}\`.` : "")}>
          <Text mono value={tag} onChange={setTag} placeholder="none" />
        </Field>
      </div>
      <CredentialsFields creds={creds} help={tr("Your own, needed for every push and its tag.\n\n- Used for this push only, never stored.\n- Given to git through its askpass, then forgotten.\n- A push is refused without them.")} />
    </Dialog>
  );
}

export type Credentials = ReturnType<typeof useCredentials>;

const GIT_USER = "tsq.git.user";
const GIT_AUTH = "tsq.git.auth";      // the credentials method picked last: token, ssh or none

/** Git credentials typed for one request (a push, a clone, a pull): kept in this component's state only, never stored.
 * Asked as a user and token first. optional: "none" may be picked (a public repository, to read it). */
export function useCredentials(optional = false) {
  // the method picked last (user and token by default) is kept in this browser, for every pull and push
  const [auth, setStoredAuth] = useState<string>(() => {
    let stored: string | null = null;
    try {
      stored = localStorage.getItem(GIT_AUTH);
    } catch {
      // no storage: the default
    }
    return stored === "ssh" || (stored === "none" && optional) ? stored : "token";
  });
  const setAuth = (v: string) => {
    setStoredAuth(v);
    try {
      localStorage.setItem(GIT_AUTH, v);
    } catch {
      // private window: not remembered
    }
  };
  // the user name (never the token or passphrase) is kept in this browser, like the commit author
  const [username, setStoredUsername] = useState<string>(() => {
    try {
      return localStorage.getItem(GIT_USER) || "";
    } catch {
      return "";
    }
  });
  const setUsername = (v: string) => {
    setStoredUsername(v);
    try {
      localStorage.setItem(GIT_USER, v);
    } catch {
      // private window: not remembered
    }
  };
  const [secret, setSecret] = useState("");
  const value: Record<string, string> = auth === "token" ? { username, password: secret } : auth === "ssh" ? { passphrase: secret } : {};
  const complete = auth === "none" || (!!secret && (auth !== "token" || !!username.trim()));
  return { auth, setAuth, username, setUsername, secret, setSecret, value, complete, optional };
}

export function CredentialsFields({ creds, help, none, ssh }: { creds: Credentials; help: string; none?: string; ssh?: string }) {
  return (
    <>
      <Field label={tr("Credentials")} help={help}>
        <Choices value={creds.auth} onChange={(v) => v && creds.setAuth(v)} choices={[
          ...(creds.optional ? [{ value: "none", label: "none", description: none || tr("a public repository, or one tsqd may read") }] : []),
          { value: "token", label: tr("user and token"), description: tr("HTTPS remote: a personal access token") },
          { value: "ssh", label: tr("SSH key passphrase"), description: ssh || tr("SSH remote: the passphrase of tsqd's key") },
        ]} />
      </Field>
      {creds.auth === "token" && (
        <div className="inline-fields">
          <Field label={tr("User")}><Text value={creds.username} onChange={creds.setUsername} /></Field>
          <Field label={tr("Token")}><input type="password" value={creds.secret} onChange={(e) => creds.setSecret(e.target.value)} autoComplete="off" /></Field>
        </div>
      )}
      {creds.auth === "ssh" && <Field label={tr("Passphrase")}><input type="password" value={creds.secret} onChange={(e) => creds.setSecret(e.target.value)} autoComplete="off" /></Field>}
    </>
  );
}

/** The Editor's Pull: fetches the session's branch and puts its changes on top of the latest upstream commit
 * (POST .../rebase), with the user's credentials for this fetch only. In place, the folder's own commits not pushed
 * are replayed on it; in a scratch clone, the changes not pushed are kept on top. */
export function PullSessionDialog({ onClose, onPulled }: { onClose: () => void; onPulled: () => void }) {
  const { sid, info } = useSession();
  const creds = useCredentials(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const pull = async () => {
    setBusy(true);
    setError(null);
    try {
      const r = await post(`edit/sessions/${sid}/rebase`, creds.value);
      if (r.ok) {
        notify(r.updated ? tr("pulled: now on {0}", r.base.slice(0, 10)) : tr("already on the latest commit"));
        onPulled();
      } else setError(r.error + (r.conflicts?.length ? `: ${r.conflicts.join(", ")}` : "") + (r.hint ? `. ${tr(r.hint)}.` : ""));
    } catch (e: any) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog title={tr("Pull the latest revision")} onClose={onClose} footer={
      <button className="primary" disabled={busy || !creds.complete} onClick={pull}>{busy ? tr("Pulling…") : tr("Pull")}</button>
    }>
      <p>{trx("Fetches the branch {0} and brings this session to its latest commit. The changes made here and not pushed stay, on top of it; where upstream changed the same lines, the files are left with conflict markers to fix.", <code>{info.branch}</code>)}</p>
      {error && <div className="banner error"><strong>{tr("Not pulled:")}</strong> {error}</div>}
      <CredentialsFields creds={creds} help={tr("Your own, if the repository needs them to be read: used for this pull only, never stored.")} />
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

/** The local changes of a repository's folder (the lab, or a tests repository), committed and pushed from the banner
 * that shows them: through its in-place session (opened, or the one already open), with the same review, author and
 * credentials (used for this push only, never stored) as the Editor's "Review and push". */
export function RepoPushDialog({ repo, onClose }: { repo: string; onClose: () => void }) {
  const [sid, setSid] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    post("edit/sessions", { repo, local: true }).then((s) => setSid(s.id)).catch((e) => setError(e.message));
  }, [repo]);
  if (error || !sid)
    return (
      <Dialog title={tr("Review and push")} onClose={onClose}>
        {error ? <div className="error-box">{trx("Cannot open the {0}: {1}", repo === "lab" ? tr("lab folder") : tr("repository's folder"), error)}</div> : <p className="muted">{tr("Reading the local changes…")}</p>}
      </Dialog>
    );
  return <RepoPushSession sid={sid} onClose={onClose} />;
}

export function LabPushDialog({ onClose }: { onClose: () => void }) {
  return <RepoPushDialog repo="lab" onClose={onClose} />;
}

function RepoPushSession({ sid, onClose }: { sid: string; onClose: () => void }) {
  const session = useSessionData(sid, () => undefined);
  if (!session)
    return <Dialog title={tr("Review and push")} onClose={onClose}><p className="muted">{tr("Reading the local changes…")}</p></Dialog>;
  return <SessionContext.Provider value={session}><PublishDialog onClose={onClose} /></SessionContext.Provider>;
}

/** The local changes of the workspace's folder, file by file (what is not committed, against its last commit): downloaded
 * as a patch, reverted file by file or all at once. Commits are never touched here: no merge, no reset. */
export function LocalChangesDialog({ name, base, onClose, onChanged, onPush }: {
  /** the workspace, in the title */
  name: string;
  /** the routes of its changes: <base>/diff, <base>/revert */
  base: string; onClose: () => void; onChanged: () => void; onPush?: () => void;
}) {
  const [diff, setDiff] = useState<any>(null);
  const [error, setError] = useState<string | null>(null);
  const [file, setFile] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<string | null>(null);   // what a second click reverts: a file, or "all"
  const [busy, setBusy] = useState(false);
  const load = () => get(`${base}/diff`).then((d) => {
    setDiff(d);
    setFile((f) => (d.files.some((x: any) => x.path === f) ? f : d.files[0]?.path || null));
  }).catch((e) => setError(e.message));
  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [base]);
  const files = diff ? splitPatch(diff.patch) : {};
  // the files are given from the root of the repository; reverting takes them from the workspace's folder
  const folderOf = (path: string) => (diff?.folder && path.startsWith(`${diff.folder}/`) ? path.slice(diff.folder.length + 1) : path);
  const revert = async (what: string) => {
    if (confirm !== what) {
      setConfirm(what);
      return;
    }
    setBusy(true);
    setConfirm(null);
    const r = await attempt(() => post(`${base}/revert`, what === "all" ? {} : { paths: [folderOf(what)] }));
    setBusy(false);
    if (r) {
      notify(tr("reverted: {0} file{1}", r.reverted.length, r.reverted.length === 1 ? "" : "s"));
      onChanged();
      load();
    }
  };
  return (
    <Dialog title={tr("Local changes of {0}", name)} onClose={onClose} wide footer={
      <>
        {diff?.files.length > 0 && <a className="button" href={url(`${base}/diff?download=true`)} download title={tr("The changes as a patch file, to apply at the root of the repository with git apply")}>{tr("Download patch")}</a>}
        {diff?.files.length > 0 && <button className="danger" disabled={busy} onClick={() => revert("all")} {...needs("editor")}>
          {confirm === "all" ? tr("Click again: revert all {0} files", diff.files.length) : tr("Revert all…")}</button>}
        {onPush && diff?.files.length > 0 && <button className="primary" onClick={onPush} {...needs("editor")}>{tr("Commit and push…")}</button>}
      </>
    }>
      <p className="muted small">{trx("What is not committed in the workspace's folder, against its last commit{0}. Reverting puts a file back as committed, and deletes a new one: it cannot be undone.{1}", diff?.base ? <> (<code>{diff.base.slice(0, 10)}</code>{diff.branch ? <>{" "}{trx("on {0}", <code>{diff.branch}</code>)}</> : null})</> : null, diff?.ahead ? tr(" {0} commit{1} not pushed: not shown here, and never reverted.", diff.ahead, diff.ahead > 1 ? "s are" : " is") : "")}</p>
      {error && <div className="error-box">{error}</div>}
      {!diff && !error && <Spinner text={tr("Reading the local changes…")} />}
      {diff && !diff.files.length && <p>{tr("No local change: the folder is as committed.")}</p>}
      {diff && diff.files.length > 0 && (
        <div className="publish">
          <div className="diff-files">
            {diff.files.map((f: any) => (
              <div key={f.path} className={classes("tree-row", file === f.path && "selected")} onClick={() => { setFile(f.path); setConfirm(null); }}>
                <span className={classes("status", `st-${f.status[0]}`)}>{f.status[0]}</span> {f.path}
              </div>
            ))}
          </div>
          <div className="diff-view">
            {file && files[file] ? <DiffView key={file} original={files[file].before} modified={files[file].after} height={300} /> : <p className="muted">{file ? tr("binary file") : ""}</p>}
            {file && <button className="small danger" disabled={busy} onClick={() => revert(file)} {...needs("editor")}>
              {confirm === file ? tr("Click again: revert {0}", file.split("/").pop()) : tr("Revert this file…")}</button>}
          </div>
        </div>
      )}
    </Dialog>
  );
}
