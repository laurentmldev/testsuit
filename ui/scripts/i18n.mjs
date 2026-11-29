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

// The translations of the UI (src/i18n.ts): collects the English texts of tr(), trx() and i18nTexts() in the sources,
// writes src/locales/en.json (the English text of every id, for the translators) and tells, for each other language,
// the texts it does not translate yet and the ids it has that no text has any more.
//   npm run i18n                 the report
//   npm run i18n -- --missing fr  the English texts fr.json lacks, as JSON ({id: text}), to translate
//   npm run i18n -- --prune      removes the ids no text has any more from every locale file
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import ts from "typescript";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../src");
const locales = path.join(root, "locales");

function textId(text) {
  let h = 0x811c9dc5;
  for (let i = 0; i < text.length; i++) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  return (h >>> 0).toString(36);
}

function sources(dir) {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap((e) => {
    const p = path.join(dir, e.name);
    return e.isDirectory() ? sources(p) : /\.tsx?$/.test(e.name) && !e.name.endsWith(".d.ts") ? [p] : [];
  });
}

const texts = new Map();   // id -> text
const problems = [];
for (const file of sources(root)) {
  const src = ts.createSourceFile(file, fs.readFileSync(file, "utf8"), ts.ScriptTarget.Latest, true,
    file.endsWith(".tsx") ? ts.ScriptKind.TSX : ts.ScriptKind.TS);
  const add = (node) => {
    // tr(value) on a text from elsewhere (a state, a label of the server) is translated when one of i18nTexts()
    if (!ts.isStringLiteral(node) && !ts.isNoSubstitutionTemplateLiteral(node)) return;
    const id = textId(node.text);
    if (texts.has(id) && texts.get(id) !== node.text) problems.push(`the texts “${texts.get(id)}” and “${node.text}” have the same id ${id}`);
    texts.set(id, node.text);
  };
  const visit = (node) => {
    if (ts.isCallExpression(node) && ts.isIdentifier(node.expression)) {
      const name = node.expression.text;
      if ((name === "tr" || name === "trx") && node.arguments.length && !file.endsWith("i18n.ts")) add(node.arguments[0]);
      if (name === "trc" && node.arguments.length > 1 && ts.isStringLiteral(node.arguments[0]) && ts.isStringLiteral(node.arguments[1])) {
        const text = node.arguments[1].text, id = textId(`${node.arguments[0].text}|${text}`);
        if (texts.has(id) && texts.get(id) !== text) problems.push(`the texts “${texts.get(id)}” and “${text}” have the same id ${id}`);
        texts.set(id, text);
      }
      if (name === "i18nTexts" && node.arguments[0] && ts.isArrayLiteralExpression(node.arguments[0])) node.arguments[0].elements.forEach(add);
    }
    ts.forEachChild(node, visit);
  };
  visit(src);
}

const sorted = (o) => Object.fromEntries(Object.entries(o).sort(([a], [b]) => a.localeCompare(b)));
const write = (file, o) => fs.writeFileSync(file, JSON.stringify(sorted(o), null, 1) + "\n");
const english = Object.fromEntries(texts);
write(path.join(locales, "en.json"), english);

const args = process.argv.slice(2);
const langs = fs.readdirSync(locales).filter((f) => f.endsWith(".json") && f !== "en.json").map((f) => f.slice(0, -5));
if (args[0] === "--missing") {
  const have = JSON.parse(fs.readFileSync(path.join(locales, `${args[1]}.json`), "utf8"));
  process.stdout.write(JSON.stringify(Object.fromEntries([...texts].filter(([id]) => !(id in have))), null, 1) + "\n");
  process.exit(0);
}
for (const p of problems) console.log(p);
console.log(`${texts.size} texts`);
for (const lang of langs) {
  const file = path.join(locales, `${lang}.json`);
  const have = JSON.parse(fs.readFileSync(file, "utf8"));
  const missing = [...texts.keys()].filter((id) => !(id in have));
  const stale = Object.keys(have).filter((id) => !texts.has(id));
  // the {0}, {1}… of a translation are those of its text (one may be left out: an English plural "s")
  const marks = (s) => new Set(s.match(/\{\d+\}/g) || []);
  const wrong = Object.keys(have).filter((id) => texts.has(id) && [...marks(have[id])].some((m) => !marks(texts.get(id)).has(m)));
  console.log(`${lang}: ${missing.length} missing, ${stale.length} no longer used, ${wrong.length} with a {n} their text has not`);
  for (const id of wrong) console.log(`  ${id}: “${texts.get(id)}” → “${have[id]}”`);
  if (args.includes("--prune") && stale.length) { stale.forEach((id) => delete have[id]); write(file, have); }
}
