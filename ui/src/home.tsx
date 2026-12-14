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

// The Home page (ui.home of testsuit.toml): the whole window, a background image (one for the light theme, one for
// the dark one), the user menu at the top right, an optional vertical label along the left edge ("Production",
// "Dev"), and big round buttons to the tabs of the app, its tools, or other apps (Grafana...). The server sends only
// the buttons of the user's roles. A button to the app names its tab by path ("Plot", "Tools/Extract", "Infra"),
// resolved here against the tabs this app shows: one to a tab missing here is greyed out (left out when the buttons
// are the default ones).
import type { CSSProperties } from "react";
import { url } from "./api";
import { UserMenu } from "./auth";
import { hasNavIcon, NavIcon } from "./navicons";
import { classes } from "./util";
import { tr } from "./i18n";

export type HomeBullet = { title: string; url: string; color: string | null; icon: string | null };
export type HomeInfo = {
  background: string | null; background_dark: string | null; label: string | null; label_color: string | null;
  label_font: string | null; label_font_size: string | null;
  default: boolean; bullets: HomeBullet[];
};

// the words of the page, in one place (to translate)
const TEXT = {
  newTab: tr("opens in a new browser tab"),
  missing: (path: string) => tr("No tab “{0}” in this app (ui.home.bullets of testsuit.toml)", path),
  home: tr("Home"),
};

/** What the paths of the buttons resolve against: the tabs shown (key, label), the modes, the tools. */
export type HomeContext = { tabs: string[][]; seqOn: boolean; xOn: boolean; tools: { name: string; label: string }[] };

const norm = (s: string) => s.toLowerCase().replace(/[\s_-]+/g, "");
// names of tabs that are not their key
const ALIASES: Record<string, string> = { infra: "lab", configuration: "config", allruns: "runs", home: "" };

/** The link of a button: an http(s) URL as it is (external), "#/..." as it is, else a path of tabs ("Tools/Extract")
 *  as the hash route of this app; null when the tab is not shown here. */
export function resolveTarget(target: string, ctx: HomeContext): { href: string; external: boolean; tab: string } | null {
  if (/^https?:\/\//i.test(target)) return { href: target, external: true, tab: "" };
  if (target.startsWith("#/")) return { href: target, external: false, tab: target.slice(2).split("/")[0] };
  const parts = target.replace(/^\/+/, "").split("/").filter(Boolean).map(norm);
  if (!parts.length) return { href: "#/", external: false, tab: "home" };
  const labels = new Map(ctx.tabs.map(([key, label]) => [norm(label), key]));
  let [first, ...rest] = parts;
  first = ALIASES[first] ?? labels.get(first) ?? first;
  if (first === "") return { href: "#/", external: false, tab: "home" };
  // a tool's own top-level tab (the exploit mode alone: "Extract" is tools/extract)
  if (first.includes("/")) { rest = [...first.split("/").slice(1), ...rest]; first = first.split("/")[0]; }
  // Plot and Tools are subtabs of the sequencer's Exploit tab without the exploit mode, top-level ones with it
  if (!ctx.xOn && (first === "plot" || first === "tools")) { rest = [first, ...rest]; first = "exploit"; }
  if (ctx.xOn && first === "exploit" && (rest[0] === "plot" || rest[0] === "tools")) { first = rest[0]; rest = rest.slice(1); }
  // a tool by its name or its label ("Delete DB data")
  const toolAt = first === "tools" ? 0 : first === "exploit" && rest[0] === "tools" ? 1 : -1;
  if (toolAt >= 0 && rest[toolAt]) {
    const tool = ctx.tools.find((t) => t.name === rest[toolAt] || norm(t.label) === rest[toolAt]);
    if (!tool) return null;
    rest[toolAt] = tool.name;
  }
  const shown = new Set(ctx.tabs.map(([key]) => key));
  // the exploit mode alone has no Tools tab: each tool is a tab of its own (tools/<tool>), Tools alone its first one
  if (first === "tools" && !shown.has("tools")) {
    const own = ctx.tabs.map(([key]) => key).filter((key) => key.startsWith("tools/"));
    if (!own.length || (rest[0] && !shown.has(`tools/${rest[0]}`))) return null;
    if (!rest[0]) rest = [own[0].slice("tools/".length)];
    return { href: `#/tools/${rest.join("/")}`, external: false, tab: rest[0] };
  }
  if (!shown.has(first) && !(ctx.seqOn && first === "queue")) return null;
  if (first === "runs" && !rest.length) return { href: "#/runs-home", external: false, tab: "runs" };
  // the Criteria tab of the exploit mode alone opens its Run subtab first (#/exploit)
  if (first === "criteria" && !rest.length && !ctx.seqOn) return { href: "#/exploit", external: false, tab: "criteria" };
  return { href: `#/${[first, ...rest].join("/")}`, external: false, tab: toolAt >= 0 && rest[toolAt] ? rest[toolAt] : first };
}

/** Black or white, whichever reads better on a color (a CSS color of any form). */
function textOn(color: string): string {
  const ctx = document.createElement("canvas").getContext("2d");
  if (!ctx) return "#fff";
  ctx.fillStyle = "#000";
  ctx.fillStyle = color;
  const hex = String(ctx.fillStyle);
  const m = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(hex);
  if (!m) return "#fff";
  const [r, g, b] = [m[1], m[2], m[3]].map((h) => {
    const c = parseInt(h, 16) / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.6 ? "#1d2330" : "#fff";
}

const imageUrl = (u: string | null) => (u ? (/^https?:/.test(u) ? u : url(u)) : null);

export function HomePage({ home, ctx, versions }: { home: HomeInfo; ctx: HomeContext; versions?: { testsuit: string; app: string | null } }) {
  const light = imageUrl(home.background);
  const dark = imageUrl(home.background_dark) || light;
  const style = {
    ...(light ? { "--home-bg": `url("${light}")` } : {}),
    ...(dark ? { "--home-bg-dark": `url("${dark}")` } : {}),
  } as CSSProperties;
  const bullets = home.bullets
    .map((b) => ({ b, target: resolveTarget(b.url, ctx) }))
    .filter(({ target }) => target || !home.default);
  return (
    <div className="home" style={style}>
      {home.label && <div className="home-label" style={{
        ...(home.label_color ? { color: home.label_color } : {}),
        ...(home.label_font ? { fontFamily: home.label_font } : {}),
        ...(home.label_font_size ? { fontSize: home.label_font_size } : {}),
      }}>{home.label}</div>}
      <div className="home-user"><UserMenu /></div>
      <nav className="home-bullets" aria-label={TEXT.home}>
        {bullets.map(({ b, target }, i) => {
          const color = b.color || "var(--accent)";
          const icon = b.icon || (target && !target.external && hasNavIcon(target.tab) ? target.tab : target?.external ? "link" : null);
          const body = <>
            {icon && (/^https?:/.test(icon) ? <img className="home-bullet-icon" src={icon} alt="" />
              : icon.startsWith("app/") ? <img className="home-bullet-icon" src={url(icon)} alt="" />
              : <span className="home-bullet-icon"><NavIcon name={icon} size={64} strokeWidth={2} /></span>)}
            <span className="home-bullet-title">{home.default ? tr(b.title) : b.title}</span>
          </>;
          const look = { background: color, color: b.color ? textOn(b.color) : "#fff" };
          if (!target) {
            return <span key={i} className="home-bullet disabled" style={look} title={TEXT.missing(b.url)} aria-disabled="true">{body}</span>;
          }
          return (
            <a key={i} className={classes("home-bullet", target.external && "external")} style={look} href={target.href}
               title={target.external ? `${b.url}: ${TEXT.newTab}` : undefined}
               {...(target.external ? { target: "_blank", rel: "noreferrer" } : {})}>{body}</a>
          );
        })}
      </nav>
      {versions && <footer className="home-versions">testsuit {versions.testsuit}{versions.app && <> · app {versions.app}</>}</footer>}
    </div>
  );
}
