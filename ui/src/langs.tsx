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

import { useEffect, useRef, useState, type ReactNode } from "react";
import { lang, LANGUAGES, setLang, tr, type Lang } from "./i18n";
import { classes } from "./util";

// The language picker of the top bar: the flag of the language of the UI, a menu of the others. The flags are drawn
// here (an emoji flag is two letters on Windows, and Catalonia and Brittany have none).

const FLAGS: Record<Lang, ReactNode> = {
  en: <>
    <rect width="60" height="40" fill="#012169" />
    <path d="M0 0 60 40M60 0 0 40" stroke="#fff" strokeWidth="8" />
    <path d="M0 0 60 40M60 0 0 40" stroke="#c8102e" strokeWidth="3" />
    <path d="M30 0v40M0 20h60" stroke="#fff" strokeWidth="12" />
    <path d="M30 0v40M0 20h60" stroke="#c8102e" strokeWidth="7" />
  </>,
  fr: <><rect width="20" height="40" fill="#002395" /><rect x="20" width="20" height="40" fill="#fff" /><rect x="40" width="20" height="40" fill="#ed2939" /></>,
  it: <><rect width="20" height="40" fill="#009246" /><rect x="20" width="20" height="40" fill="#fff" /><rect x="40" width="20" height="40" fill="#ce2b37" /></>,
  es: <><rect width="60" height="40" fill="#aa151b" /><rect y="10" width="60" height="20" fill="#f1bf00" /></>,
  de: <><rect width="60" height="13.4" fill="#000" /><rect y="13.3" width="60" height="13.4" fill="#dd0000" /><rect y="26.6" width="60" height="13.4" fill="#ffce00" /></>,
  ca: <><rect width="60" height="40" fill="#fcdd09" />{[0, 1, 2, 3].map((i) => <rect key={i} y={4.44 * (2 * i + 1)} width="60" height="4.45" fill="#da121a" />)}</>,
  // the Gwenn-ha-du: nine stripes, black on top, and a white canton of eleven ermine spots (4, 3, 4)
  br: <>
    <rect width="60" height="40" fill="#fff" />
    {[0, 1, 2, 3, 4].map((i) => <rect key={i} y={(80 / 9) * i} width="60" height={40 / 9} fill="#000" />)}
    <rect width="26" height={200 / 9} fill="#fff" />
    {[[3.5, 2.6], [9.8, 2.6], [16.1, 2.6], [22.4, 2.6], [6.6, 9.4], [12.9, 9.4], [19.2, 9.4],
      [3.5, 16.2], [9.8, 16.2], [16.1, 16.2], [22.4, 16.2]].map(([x, y], i) => (
      <path key={`e${i}`} transform={`translate(${x} ${y})`} fill="#000"
            d="M0 0.6a0.9 0.9 0 1 1 0.01 0zM-1.6 1.8a0.75 0.75 0 1 1 0.01 0zM1.6 1.8a0.75 0.75 0 1 1 0.01 0zM0 1.4L1.6 5.2L0 4.4L-1.6 5.2Z" />
    ))}
  </>,
};

export function Flag({ code }: { code: Lang }) {
  return <svg className="flag" viewBox="0 0 60 40" width="21" height="14" aria-hidden="true" preserveAspectRatio="none">{FLAGS[code]}</svg>;
}

export function LanguageMenu() {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);
  const current = LANGUAGES.find((l) => l.code === lang)!;
  return (
    <div className="lang-menu" ref={ref}>
      <button className={classes("lang-button", open && "open")} onClick={() => setOpen(!open)}
              title={tr("Language of the interface: {0} (kept in this browser)", current.name)} aria-label={current.name}>
        <Flag code={current.code} />
      </button>
      {open && (
        <ul className="lang-pop" role="menu">
          {LANGUAGES.map((l) => (
            <li key={l.code}>
              <button role="menuitemradio" aria-checked={l.code === lang} className={classes(l.code === lang && "selected")}
                      onClick={() => { setOpen(false); if (l.code !== lang) setLang(l.code); }}>
                <Flag code={l.code} />{l.name}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
