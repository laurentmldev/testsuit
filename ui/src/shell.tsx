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

// Shell syntax colors for a command typed in a form: a small bash tokenizer (no full parser), with the
// sequencer's {{ key }} and {% tag %} templates set apart, since they are rendered before the shell runs.

import { ReactNode } from "react";

export type ShellToken = { kind: string; text: string };

const KEYWORDS = new Set(["if", "then", "else", "elif", "fi", "for", "while", "until", "do", "done", "case", "esac",
  "in", "function", "select", "time", "!", "[[", "]]", "{", "}"]);
const BUILTINS = new Set(["cd", "echo", "printf", "export", "exec", "exit", "return", "set", "unset", "local", "read",
  "source", ".", "test", "[", "]", "true", "false", "eval", "trap", "wait", "kill", "shift", "sudo", "nohup", "env"]);

/** The tokens of a shell command, in order: their texts joined give it back as typed. Kinds: template, comment,
 * string (quoted, with the variables and templates inside a double-quoted one as their own tokens), variable,
 * keyword, command (the first word of a command), option, number, operator, text. */
export function shellTokens(src: string): ShellToken[] {
  const out: ShellToken[] = [];
  const push = (kind: string, text: string) => {
    if (!text) return;
    const last = out[out.length - 1];
    if (last && last.kind === kind && kind === "text") last.text += text;
    else out.push({ kind, text });
  };
  let i = 0;
  let commandStart = true;                         // the next word names a command
  const template = (at: number): number => {        // the end of a {{ }} / {% %} / {# #} starting at `at`, or -1
    const open = src.slice(at, at + 2);
    const close = open === "{{" ? "}}" : open === "{%" ? "%}" : open === "{#" ? "#}" : "";
    if (!close) return -1;
    const end = src.indexOf(close, at + 2);
    return end < 0 ? src.length : end + 2;
  };
  const variable = (at: number): number => {        // the end of a $NAME, ${...}, $(...), $1, $?, or -1
    if (src[at] !== "$") return -1;
    const next = src[at + 1];
    if (next === "{" || next === "(") {
      const close = next === "{" ? "}" : ")";
      let depth = 0;
      for (let j = at + 1; j < src.length; j++) {
        if (src[j] === next) depth++;
        else if (src[j] === close && --depth === 0) return j + 1;
      }
      return src.length;
    }
    const m = /^[A-Za-z_][A-Za-z0-9_]*|^[0-9?#@*!$-]/.exec(src.slice(at + 1));
    return m ? at + 1 + m[0].length : -1;
  };
  while (i < src.length) {
    const c = src[i];
    const t = template(i);
    if (t > 0) { push("template", src.slice(i, t)); i = t; commandStart = false; continue; }
    if (c === "\n" || c === ";") { push("operator", c === ";" ? c : ""); if (c === "\n") push("text", c); i++; commandStart = true; continue; }
    if (c === " " || c === "\t") { push("text", c); i++; continue; }
    if (c === "\\" && i + 1 < src.length) { push("text", src.slice(i, i + 2)); i += 2; continue; }
    if (c === "#" && (i === 0 || /\s/.test(src[i - 1]))) {
      const end = src.indexOf("\n", i);
      const stop = end < 0 ? src.length : end;
      push("comment", src.slice(i, stop)); i = stop; continue;
    }
    if (c === "'") {
      const end = src.indexOf("'", i + 1);
      const stop = end < 0 ? src.length : end + 1;
      push("string", src.slice(i, stop)); i = stop; commandStart = false; continue;
    }
    if (c === '"') {
      let j = i + 1;
      let chunk = '"';
      while (j < src.length && src[j] !== '"') {
        const tt = template(j), v = variable(j);
        if (tt > 0 || v > 0) {
          push("string", chunk); chunk = "";
          const end = tt > 0 ? tt : v;
          push(tt > 0 ? "template" : "variable", src.slice(j, end)); j = end; continue;
        }
        if (src[j] === "\\" && j + 1 < src.length) { chunk += src.slice(j, j + 2); j += 2; continue; }
        chunk += src[j++];
      }
      if (j < src.length) { chunk += '"'; j++; }
      push("string", chunk); i = j; commandStart = false; continue;
    }
    const v = variable(i);
    if (v > 0) { push("variable", src.slice(i, v)); i = v; commandStart = false; continue; }
    const op = /^(\|\||&&|;;|\|&|\||&|[0-9]*>>|[0-9]*>&[0-9-]?|[0-9]*>|<<<?|<|\(|\))/.exec(src.slice(i));
    if (op) {
      push("operator", op[0]); i += op[0].length;
      commandStart = /^(\|\||&&|;;|\|&|\||&|\()$/.test(op[0]);
      continue;
    }
    const word = /^(?:(?!\{[{%#])[^\s;|&<>()'"$\\])+/.exec(src.slice(i))?.[0] ?? c;   // up to a template too
    const kind = commandStart && KEYWORDS.has(word) ? "keyword"
      : commandStart && /^[A-Za-z_][A-Za-z0-9_]*=/.test(word) ? "variable"
      : commandStart ? (BUILTINS.has(word) ? "builtin" : "command")
      : /^--?[A-Za-z0-9]/.test(word) ? "option"
      : /^[0-9]+(\.[0-9]+)?[a-z]*$/.test(word) ? "number" : "text";
    push(kind, word);
    i += word.length;
    // after a keyword or an assignment, or a command such as sudo, the next word still names a command
    commandStart = kind === "keyword" ? !["in", "case", "for", "select", "function"].includes(word)
      : kind === "variable" || (kind === "builtin" && ["sudo", "nohup", "exec", "time", "env"].includes(word));
  }
  return out;
}

/** A shell command drawn with its colors (the classes sh-<kind>). */
export function ShellCode({ text }: { text: string }): ReactNode {
  return shellTokens(text).map((t, i) => (t.kind === "text" ? t.text : <span key={i} className={`sh-${t.kind}`}>{t.text}</span>));
}

/** A command as it runs, in pieces (each a literal text, or the value of a key: `wrap` draws those), drawn with
 * the shell colors of the whole text: the pieces split where the colors change, each value keeping its frame. */
export function ShellPieces<T extends { text: string }>({ pieces, wrap }: { pieces: T[]; wrap: (piece: T, i: number, children: ReactNode) => ReactNode }): ReactNode {
  const tokens = shellTokens(pieces.map((p) => p.text).join(""));
  const out: ReactNode[] = [];
  let t = 0, inToken = 0;                    // the token, and how far into it the text is
  pieces.forEach((piece, i) => {
    const parts: ReactNode[] = [];
    let left = piece.text.length;
    while (left > 0 && t < tokens.length) {
      const token = tokens[t];
      const take = Math.min(left, token.text.length - inToken);
      const text = token.text.slice(inToken, inToken + take);
      parts.push(token.kind === "text" ? text : <span key={parts.length} className={`sh-${token.kind}`}>{text}</span>);
      left -= take;
      inToken += take;
      if (inToken === token.text.length) { t++; inToken = 0; }
    }
    out.push(wrap(piece, i, parts));
  });
  return out;
}
