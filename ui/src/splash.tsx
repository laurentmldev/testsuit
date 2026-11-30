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

import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from "react";
import type { AppInfo } from "./appinfo";
import { url } from "./api";

// The splash screen (ui.splash of testsuit.toml): the logo and title of the app, or the image of ui.splash.image,
// over the whole window at the opening of the UI, on a blank background: its content fades in, then all of it fades out to the app. Shown once per login session (with
// [auth]: `session` of app/info, a digest of the session cookie), else once a day in this browser. What it was last
// shown for is kept in the browser's storage; a click hides it at once.

export type SplashInfo = {
  duration: number; image: string | null; session: string | null;
  text: string | null; font: string; font_size: string | null; color: string | null; color_dark: string | null;
};

const STORE = "testsuit.splash";
const FADE_IN = 400;    // ms: the logo and text, on a blank background
const FADE_OUT = 400;   // ms: the whole splash, to the screen under it
const TITLE_WIDTH = 0.4;    // of the window: the title is drawn as wide as that, whatever its length
const TITLE_HEIGHT = 0.3;   // at most this much of the window's height (a very short title)

function today(): string {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

/** What the splash is shown once for: the login session, else the day. */
export function splashKey(splash: SplashInfo): string {
  return splash.session ? `session:${splash.session}` : `day:${today()}`;
}

function shownFor(): string | null {
  try { return localStorage.getItem(STORE); } catch { return null; }
}

function remember(key: string) {
  try { localStorage.setItem(STORE, key); } catch { /* not kept: shown again next time */ }
}

export function Splash({ info }: { info: AppInfo }) {
  const splash = info.splash;
  const [key] = useState(() => (splash ? splashKey(splash) : null));
  // blank (the opaque background alone, from the first paint: the app under it never shows through), then the logo
  // and text fade in, stay, and the whole splash fades out to the app
  const [phase, setPhase] = useState<"blank" | "in" | "out" | "gone">(() => (key && shownFor() !== key ? "blank" : "gone"));
  const [logoReady, setLogoReady] = useState(!info.logo);
  const [fontReady, setFontReady] = useState(false);
  useEffect(() => {
    if (phase === "gone") return;
    const done = () => setFontReady(true);
    document.fonts ? document.fonts.ready.then(done, done) : done();
    const t = setTimeout(() => { setLogoReady(true); done(); }, 500);   // not waiting longer for a slow logo or font
    return () => clearTimeout(t);
  }, []);

  useEffect(() => {
    if (!splash || !key || phase === "gone") return;
    remember(key);
    if (phase === "blank") {
      if (!(logoReady && fontReady)) return;
      const f = requestAnimationFrame(() => requestAnimationFrame(() => setPhase("in")));
      return () => cancelAnimationFrame(f);
    }
    const t = setTimeout(() => setPhase(phase === "in" ? "out" : "gone"), phase === "in" ? FADE_IN + splash.duration * 1000 : FADE_OUT);
    return () => clearTimeout(t);
  }, [phase, key, splash, logoReady, fontReady]);

  // the title fitted to 40% of the window's width: measured at 100px, then scaled
  const titleRef = useRef<HTMLSpanElement>(null);
  const [fontSize, setFontSize] = useState<number | null>(null);
  useLayoutEffect(() => {
    const el = titleRef.current;
    if (!el) return;
    if (splash?.font_size) return;   // a size of its own (ui.splash.font_size): not fitted
    const fit = () => {
      const before = el.style.fontSize;   // put back after measuring: the same size again does not re-render
      el.style.fontSize = "100px";
      const width = el.getBoundingClientRect().width || 1;
      setFontSize(Math.min(100 * TITLE_WIDTH * window.innerWidth / width, TITLE_HEIGHT * window.innerHeight));
      el.style.fontSize = before;
    };
    fit();
    document.fonts?.ready.then(fit).catch(() => {});
    window.addEventListener("resize", fit);
    return () => window.removeEventListener("resize", fit);
  }, [phase === "gone", splash?.text, info.title, splash?.font, splash?.font_size]);

  if (!splash || phase === "gone") return null;
  const logo = info.logo ? (/^https?:/.test(info.logo) ? info.logo : url(info.logo)) : null;
  const image = splash.image ? (/^https?:/.test(splash.image) ? splash.image : url(splash.image)) : null;
  // the font and colors of ui.splash: the colors as custom properties, so that the dark theme takes its own
  const look = {
    "--splash-fade-in": `${FADE_IN}ms`,
    "--splash-fade-out": `${FADE_OUT}ms`,
    ...(splash.color ? { "--splash-color": splash.color } : {}),
    ...(splash.color_dark ? { "--splash-color-dark": splash.color_dark } : {}),
  } as CSSProperties;
  return (
    <div className={`splash ${phase}`} style={look}
         onClick={() => setPhase("out")} role="presentation" aria-hidden="true">
      {image ? <img className="splash-image" src={image} alt="" />
        : <div className="splash-brand">{logo && <img src={logo} alt="" onLoad={() => setLogoReady(true)} onError={() => setLogoReady(true)} />}<span ref={titleRef} className="splash-title"
              style={{ fontFamily: splash.font, ...(splash.font_size ? { fontSize: splash.font_size } : fontSize ? { fontSize } : { visibility: "hidden" }) }}>{splash.text ?? info.title}</span></div>}
    </div>
  );
}
