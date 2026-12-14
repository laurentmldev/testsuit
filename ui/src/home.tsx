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
// the buttons of the user's roles. A button to the app gives its route as is ("exploit", "tools/extract": #/<url>);
// a default one (no ui.home.bullets) to a tab this app does not show (Datapacks without the editor) is left out.
import type { CSSProperties } from "react";
import { url } from "./api";
import { UserMenu } from "./auth";
import { hasNavIcon, NavIcon } from "./navicons";
import { classes } from "./util";
import { i18nTexts, tr } from "./i18n";

export type HomeBullet = { title: string; url: string; color: string | null; icon: string | null };
export type HomeInfo = {
  background: string | null; background_dark: string | null; label: string | null; label_color: string | null;
  label_font: string | null; label_font_size: string | null;
  default: boolean; bullets: HomeBullet[];
};

// the titles of the default buttons that no tab has (the server's, translated here)
i18nTexts(["Run criteria", "Edit criteria"]);

// the icon of a route whose tab's is not the right one: the Edit subtab of Criteria (#/criteria), an empty box and a pen
const ROUTE_ICONS: Record<string, string> = { criteria: "criteria-edit" };

// the words of the page, in one place (to translate)
const TEXT = {
  newTab: tr("opens in a new browser tab"),
  home: tr("Home"),
};

/** The first parts of the routes this app shows (a default button to another one is left out). */
export type HomeContext = { routes: Set<string> };

/** The link of a button, with no logic of its own: an http(s) URL as it is (external), anything else a route of this
 *  app as it is, as the browser shows it after "#/" ("exploit", "tools/extract", "#/plot" and "/plot" too). Its
 *  icon by default: that of the last part of the route that has one ("tools/extract": extract, "runs/42": runs;
 *  "criteria", the Edit subtab of Criteria: criteria-edit). */
export function resolveTarget(target: string): { href: string; external: boolean; tab: string; top: string } {
  if (/^https?:\/\//i.test(target)) return { href: target, external: true, tab: "", top: "" };
  const route = target.replace(/^#?\/*/, "");
  const parts = route.split(/[?#]/)[0].split("/").filter(Boolean);
  return { href: `#/${route}`, external: false, tab: [...parts].reverse().map((p) => ROUTE_ICONS[p] ?? p).find(hasNavIcon) ?? "", top: parts[0] ?? "" };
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
    .map((b) => ({ b, target: resolveTarget(b.url) }))
    .filter(({ target }) => !home.default || target.external || ctx.routes.has(target.top));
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
          const icon = b.icon || (target.external ? "link" : target.tab || null);
          const body = <>
            {icon && (/^https?:/.test(icon) ? <img className="home-bullet-icon" src={icon} alt="" />
              : icon.startsWith("app/") ? <img className="home-bullet-icon" src={url(icon)} alt="" />
              : <span className="home-bullet-icon"><NavIcon name={icon} size={64} strokeWidth={2} /></span>)}
            <span className="home-bullet-title">{home.default ? tr(b.title) : b.title}</span>
          </>;
          const look = { background: color, color: b.color ? textOn(b.color) : "#fff" };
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
