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

// The icons of the top-level tabs, of the subtabs of Datapacks and of a few buttons: line drawings on a 24 px grid, in the text color.

const PATHS: Record<string, string> = {
  runs: "M12 3a9 9 0 1 0 0 18a9 9 0 1 0 0-18zM10 8.5l5.5 3.5l-5.5 3.5z",
  datapacks: "M3 7.5l9-4.5l9 4.5l-9 4.5zM3 7.5v9l9 4.5l9-4.5v-9M12 12v9",
  lab: "M5 2h14a1 1 0 0 1 1 1v16a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V3a1 1 0 0 1 1-1zM4 8h16M4 14h16M7.5 5h.01M7.5 11h.01M7.5 17h.01M11 5h5.5M11 11h5.5M11 17h5.5M7 20v2M17 20v2",   // a rack of computers
  exploit: "M4 20V11M10 20V5M16 20v-6M2.5 20h19",
  config: "M4 6h9M17 6h3M15 4v4M4 12h3M11 12h9M9 10v4M4 18h11M19 18h1M17 16v4",
  // the tabs of the exploit mode (with exploit and config above)
  criteria: "M9 11l2.5 2.5L16 8.5M5 3h14a1 1 0 0 1 1 1v16a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z",   // a ticked box
  "criteria-edit": "M20 12.5V20a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1h7.5M18.4 2.6a2.12 2.12 0 0 1 3 3L12 15l-4 1l1-4z",   // an empty box, a pen on it
  plot: "M3 3v18h18M6.5 15.5l4-5l3.5 3l5.5-7",   // a curve on axes
  tools: "M14.7 6.3a4 4 0 0 0-5.4 5.2L3.5 17.3a1.8 1.8 0 0 0 2.5 2.5l5.8-5.8a4 4 0 0 0 5.2-5.4l-2.6 2.6-2.3-.5-.5-2.3z",   // a wrench
  // the subtabs of Datapacks
  testdefs: "M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8zM14 3v5h5M9 13h6M9 17h6",   // a document
  campaigns: "M8 7V5a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-2M5 8h9a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-9a2 2 0 0 1 2-2zM7 14.5l2 2l3.5-4",   // a stack of documents, run together
  requirements: "M10 6h10M10 12h10M10 18h10M3.5 6l1.5 1.5l3-3M3.5 12l1.5 1.5l3-3M3.5 18l1.5 1.5l3-3",   // a checklist
  issues: "M12 3a9 9 0 1 0 0 18a9 9 0 1 0 0-18zM12 11.5a.5 .5 0 1 0 0 1a.5 .5 0 1 0 0-1z",   // an issue: a circle, a small dot
  // the tools of the Tools tab
  extract: "M4 6a8 3 0 1 0 16 0a8 3 0 1 0-16 0M4 6v6c0 1.66 3.58 3 8 3M20 6v4M16 17h6M19 14l3 3l-3 3",   // a database, an arrow out
  inspect: "M10.5 4a6.5 6.5 0 1 0 0 13a6.5 6.5 0 1 0 0-13zM15.5 15.5L21 21M7.5 12l2-2.5l2 1.5l2-3",   // a magnifier on a curve
  delete: "M4 7h16M10 11v6M14 11v6M5 7l1 12a2 2 0 0 0 2 2h8a2 2 0 0 0 2-2l1-12M9 7V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v3",   // a bin
  // the buttons of the Home page (ui.home.bullets icon)
  home: "M3 11l9-8l9 8M5 9.5V20a1 1 0 0 0 1 1h4v-6h4v6h4a1 1 0 0 0 1-1V9.5",
  chart: "M4 3v17h17M7.5 14l4-4l3 3l5.5-6M15.5 7h4v4",   // a rising curve
  database: "M4 6a8 3 0 1 0 16 0a8 3 0 1 0-16 0M4 6v12c0 1.66 3.58 3 8 3s8-1.34 8-3V6M4 12c0 1.66 3.58 3 8 3s8-1.34 8-3",
  file: "M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8zM14 3v5h5",
  eye: "M2 12s3.5-7 10-7s10 7 10 7s-3.5 7-10 7S2 12 2 12zM12 9a3 3 0 1 0 0 6a3 3 0 1 0 0-6z",
  link: "M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5",   // another app (a new tab)
  book: "M4 4.5A1.5 1.5 0 0 1 5.5 3H20v15H5.5A1.5 1.5 0 0 0 4 19.5zM4 19.5A1.5 1.5 0 0 0 5.5 21H20v-3M8 7h8",
  terminal: "M3 4h18a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1zM6 9l3 3l-3 3M12 15h5",
  gauge: "M3.5 17a9 9 0 1 1 17 0M12 14l4-5M12 13a1 1 0 1 0 0 2a1 1 0 1 0 0-2z",
  // in buttons
  edit: "M4 20h4l10.5-10.5a2.83 2.83 0 0 0-4-4L4 16zM13.5 6.5l4 4",   // a pencil
  // in the pipeline graphs
  subpipeline: "M12 3l9 4.5l-9 4.5l-9-4.5zM3 12l9 4.5l9-4.5M3 16.5l9 4.5l9-4.5",   // layers: steps grouped
};

export function hasNavIcon(name: string): boolean { return name in PATHS; }

export function NavIcon({ name, size = 17, strokeWidth = 1.9 }: { name: string; size?: number; strokeWidth?: number }) {
  const d = PATHS[name];
  if (!d) return null;
  return (
    <svg className="nav-icon" viewBox="0 0 24 24" width={size} height={size} fill="none" stroke="currentColor" strokeWidth={strokeWidth}
      strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={d} /></svg>
  );
}
