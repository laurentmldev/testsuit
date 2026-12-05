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

import { createElement, Fragment, type ReactNode } from "react";

// The languages of the UI (README, "Languages and color themes"). Each user picks one with the flag of the top bar;
// it is kept in this browser only (no user profile), and the page reloads on it. The texts of the code are English:
// tr("English text") gives the text in the language picked, else the English one. The translations are in
// locales/<lang>.json, by the id of their English text (textId below); `npm run i18n` lists what is missing in
// each of them and writes locales/en.json, the English text of every id. Only the tool itself is translated:
// what comes from testsuit.toml, the lab, the datapacks or the server is shown as it is.

export const LANGUAGES = [
  { code: "en", name: "English" },
  { code: "fr", name: "Français" },
  { code: "it", name: "Italiano" },
  { code: "es", name: "Español" },
  { code: "de", name: "Deutsch" },
  { code: "ca", name: "Català" },
  { code: "br", name: "Brezhoneg" },
] as const;
export type Lang = (typeof LANGUAGES)[number]["code"];

const STORE = "testsuit.lang";

function initialLang(): Lang {
  const known = (l: string | null | undefined): Lang | null =>
    LANGUAGES.find((x) => x.code === l?.slice(0, 2).toLowerCase())?.code ?? null;
  let stored: string | null = null;
  try { stored = localStorage.getItem(STORE); } catch { /* no storage: the browser's language */ }
  return known(stored) ?? (navigator.languages || [navigator.language]).map(known).find(Boolean) ?? "en";
}

/** The id of an English text in the translation files: a 32-bit FNV-1a hash, in base 36. */
export function textId(text: string): string {
  let h = 0x811c9dc5;
  for (let i = 0; i < text.length; i++) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  return (h >>> 0).toString(36);
}

export const lang: Lang = initialLang();
document.documentElement.lang = lang;

// the translations of the language picked, loaded before any module that calls tr() at its start
const catalogs = import.meta.glob<{ default: Record<string, string> }>(["./locales/*.json", "!./locales/en.json"]);
const loader = catalogs[`./locales/${lang}.json`];
const catalog: Record<string, string> = loader ? (await loader().catch(() => ({ default: {} }))).default : {};

/** The text in the language of the UI, its {0}, {1}… replaced by the values given. */
export function tr(text: string, ...values: unknown[]): string {
  const s = (lang !== "en" && catalog[textId(text)]) || text;
  return values.length ? s.replace(/\{(\d+)\}/g, (m, i) => (Number(i) < values.length ? String(values[Number(i)] ?? "") : m)) : s;
}

/** tr() for a text that translates otherwise in another place (a verb on a button, the noun in a column):
 *  its translation is by the id of "context|text" (en.json holds the text alone). */
export function trc(context: string, text: string, ...values: unknown[]): string {
  const s = (lang !== "en" && catalog[textId(`${context}|${text}`)]) || text;
  return values.length ? tr(s, ...values) : s;
}

/** tr() for a sentence holding elements: its {0}, {1}… are the elements (or any values) given, in the order the
 *  translation puts them. */
export function trx(text: string, ...values: ReactNode[]): ReactNode {
  const parts = tr(text).split(/\{(\d+)\}/);
  return createElement(Fragment, null, ...parts.map((p, i) =>
    createElement(Fragment, { key: i }, i % 2 ? (Number(p) < values.length ? values[Number(p)] : `{${p}}`) : p)));
}

/** Marks texts to translate that are not in a tr() call (states sent by the server, shown as they are when not
 *  translated): `npm run i18n` collects them. Returns them as they are. */
export function i18nTexts<T extends string[]>(texts: T): T {
  return texts;
}

/** Keeps the language for the next pages of this browser, and reloads on it. */
export function setLang(code: Lang) {
  try { localStorage.setItem(STORE, code); } catch { /* not kept: only this page */ }
  window.location.reload();
}
