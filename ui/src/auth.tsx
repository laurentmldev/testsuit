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

// Login and app roles (README, "Login and app roles"): with an [auth] section in testsuit.toml, the server logs the
// user in and checks every request; the UI only follows: it shows who is logged in (the user menu of the top bar),
// greys out what the app role does not allow, and offers to log in again once the session ended. Without [auth],
// nothing here shows and everything is allowed.
import { useEffect, useRef, useState } from "react";
import { API } from "./api";
import { classes } from "./util";
import { tr, trx } from "./i18n";

export type Role = "guest" | "editor" | "admin";
export type AuthUser = { username: string; name: string; role: Role | null; oidc_roles: string[]; matched: string[]; service: boolean };
type Allowed = { name: string; label: string; type: string };
export type AuthInfo = { enabled: boolean; user: AuthUser | null; sources?: Allowed[]; destinations?: Allowed[]; logout?: string };

const RANK: Record<string, number> = { guest: 1, editor: 2, admin: 3 };
const WHAT: Record<Role, string> = {
  guest: tr("sees runs, the lab and the workspaces, plots data and checks criteria; gets no data file and changes nothing"),
  editor: tr("edits the workspaces, adds and removes their own personal workspaces, generates and posts datapacks, extracts and downloads data, deletes parameters of databases (roles_delete), puts components on hold or in maintenance"),
  admin: tr("adds and removes shared workspaces, edits the lab, drops databases and tables (roles_delete), restarts the sequencer, stops testsuit"),
};

let auth: AuthInfo = { enabled: false, user: null };
const listeners = new Set<() => void>();

export function setAuth(a: AuthInfo | undefined) {
  auth = a || { enabled: false, user: null };
  listeners.forEach((l) => l());
}

/** Whether the user may do what needs that role (always, with login off). */
export function can(role: Role): boolean {
  if (!auth.enabled) return true;
  return (RANK[auth.user?.role || ""] || 0) >= RANK[role];
}

/** Props greying out a control the user's role does not allow: {disabled, title} (nothing with login off). */
export function needs(role: Role, title?: string): { disabled?: boolean; title?: string } {
  if (can(role)) return title ? { title } : {};
  return { disabled: true, title: tr("Needs the {0} role (you are {1})", role, auth.user?.role || "without a testsuit role") };
}

/** Whether the user may remove (or download) a workspace: a shared one (owner null), the admins; a personal one, its
 *  owner and the admins (always, with login off). */
export function managesWorkspace(owner: string | null | undefined): boolean {
  if (!auth.enabled || can("admin")) return true;
  return !!owner && owner === auth.user?.username;
}

/** Props of a control acting on a workspace, greyed out unless managesWorkspace(owner). */
export function needsWorkspace(owner: string | null | undefined, title?: string): { disabled?: boolean; title?: string } {
  if (managesWorkspace(owner)) return title ? { title } : {};
  return { disabled: true, title: owner ? tr("Personal workspace of {0}: only they and the admins can do that", owner)
    : tr("A shared workspace: needs the admin role (you are {0})", auth.user?.role || "without a testsuit role") };
}

/** The user logged in (null with login off): what this browser remembers is kept per user. */
export function currentUsername(): string | null {
  return auth.enabled ? auth.user?.username || null : null;
}

/** Whether personal workspaces can be added: with login on, by editors. */
export function personalWorkspaces(): boolean {
  return auth.enabled && can("editor");
}

export function useAuth(): AuthInfo {
  const [, setTick] = useState(0);
  useEffect(() => {
    const l = () => setTick((t) => t + 1);
    listeners.add(l);
    return () => { listeners.delete(l); };
  }, []);
  return auth;
}

// ── the session: the CSRF header on every change, a 401 noticed ───────

let ended = false;
const endedListeners = new Set<() => void>();
const native = window.fetch.bind(window);

/** fetch of the whole page: X-Testsuit on every change sent to testsuit (the server refuses a change made with the
 *  session cookie without it), and a 401 noticed (the session ended: the banner offers to log in again). */
window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
  const target = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
  const method = (init?.method || (input instanceof Request ? input.method : "GET")).toUpperCase();
  const ours = new URL(target, window.location.href).href.startsWith(new URL(API, window.location.href).href);
  if (ours && method !== "GET" && method !== "HEAD") {
    const headers = new Headers(init?.headers || (input instanceof Request ? input.headers : undefined));
    headers.set("X-Testsuit", "1");
    init = { ...init, headers };
  }
  const response = await native(input, init);
  if (ours && response.status === 401 && auth.enabled && !ended) {
    ended = true;
    endedListeners.forEach((l) => l());
  }
  return response;
};

function loginHref(): string {
  return `${API}app/auth/login?next=${encodeURIComponent(window.location.pathname + window.location.hash)}`;
}

/** The banner of an ended session (expired, logged out elsewhere): log in again, in place. */
export function SessionEnded() {
  const [shown, setShown] = useState(ended);
  useEffect(() => {
    const l = () => setShown(true);
    endedListeners.add(l);
    return () => { endedListeners.delete(l); };
  }, []);
  if (!shown) return null;
  return (
    <div className="banner warn session-ended">
      {trx("Your session ended: log in again to go on. What you typed in this page is kept until you leave it.{0}", <a className="button primary small" href={loginHref()} target="_blank" rel="noreferrer"
         onClick={() => { window.setTimeout(() => { ended = false; setShown(false); }, 3000); }}>{tr("Log in again")}</a>)}
    </div>
  );
}

/** The page of a user the provider knows but who has none of testsuit's roles. */
export function NoRole({ info }: { info: AuthInfo }) {
  const u = info.user!;
  return (
    <div className="page">
      <h2>{tr("No access to testsuit")}</h2>
      <p>{trx("You are logged in as {0} ({1}), but none of your roles gives a testsuit role.", <strong>{u.name}</strong>, u.username)}</p>
      <p className="muted">{trx("Your roles: {0}. Ask an administrator for one of the roles that testsuit.toml maps to guest, editor or admin.", u.oidc_roles.length ? u.oidc_roles.join(", ") : "none")}</p>
      <p><a className="button" href={`${API}${info.logout || "app/auth/logout"}`}>{tr("Log out")}</a></p>
    </div>
  );
}

/** The user in the top bar: their name and app role; a click shows the role, the OIDC roles, the data sources and
 *  destinations they may use, and Log out. */
export function UserMenu() {
  const info = useAuth();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);
  if (!info.enabled || !info.user) return null;
  const u = info.user;
  const list = (items: Allowed[] | undefined) => items && items.length
    ? <ul className="user-list">{items.map((s) => <li key={s.name}><strong>{s.label}</strong> <span className="muted">{s.name !== s.label ? `${s.name}, ` : ""}{s.type}</span></li>)}</ul>
    : <p className="muted small">{tr("none")}</p>;
  return (
    <div className="user-menu" ref={ref}>
      <button className={classes("user-button", open && "open")} onClick={() => setOpen(!open)} title={`${u.username}: ${u.role || "no testsuit role"}`}>
        <span className="user-avatar" aria-hidden>{(u.name || u.username).slice(0, 1).toUpperCase()}</span>
        {u.name || u.username}
        <span className={classes("role-badge", `role-${u.role || "none"}`)}>{u.role || tr("no role")}</span>
      </button>
      {open && (
        <div className="user-pop">
          <div className="user-head"><strong>{u.name}</strong> <span className="muted">{u.username}{u.service ? tr(", service account") : ""}</span></div>
          <h4>{tr("App role")}</h4>
          <p><span className={classes("role-badge", `role-${u.role || "none"}`)}>{u.role || "none"}</span>{" "}
            <span className="muted small">{u.role ? WHAT[u.role] : tr("none of your roles is mapped to a testsuit role")}</span></p>
          <h4>{tr("OIDC roles")}</h4>
          <p className="user-roles">{u.oidc_roles.length ? u.oidc_roles.map((r) => (
            <span key={r} className={classes("chip", u.matched.includes(r) && "matched")} title={u.matched.includes(r) ? tr("gives the {0} role", u.role) : undefined}>{r}</span>
          )) : <span className="muted small">{tr("none")}</span>}</p>
          <h4>{tr("Data sources")}</h4>
          {list(info.sources)}
          <h4>{tr("Data destinations")}</h4>
          {list(info.destinations)}
          <div className="user-foot"><a className="button small" href={`${API}${info.logout || "app/auth/logout"}`}>{tr("Log out")}</a></div>
        </div>
      )}
    </div>
  );
}
