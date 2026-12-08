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

// The jq cheatsheet of the file viewer (src/files.tsx): the expressions most needed on JSON files and logs, each one
// put in the jq field and run when clicked.
import { Dialog } from "./fields";
import { tr, trx } from "./i18n";

const MANUAL = "https://jqlang.org/manual/";

type Row = [string, string];

function sections(): { title: string; note?: string; rows: Row[] }[] {
  return [
    {
      title: tr("Read a field"),
      note: tr("A field is read with a dot: ._PID. Text in quotes is a value, not a field: \"_PID\" == \"347\" compares two texts and is never true."),
      rows: [
        [".", tr("the whole file, indented")],
        [".MESSAGE", tr("one field")],
        [".meta.run", tr("a field of a field")],
        ['.["_SYSTEMD_UNIT"]', tr("a field whose name has dashes, spaces or starts with a digit")],
        ['{pid: ._PID, msg: .MESSAGE}', tr("only some fields, renamed")],
        ['"\\(._PID) \\(.MESSAGE)"', tr("fields put together in one text")],
        ["del(._EXE)", tr("everything but one field")],
        ["keys", tr("the names of the fields")],
      ],
    },
    {
      title: tr("Keep only some values"),
      rows: [
        ['select(._PID == "347")', tr("the values whose field equals a text (quote it: JSON values of logs are often texts)")],
        ['select(._PID == "347").MESSAGE', tr("one field of the values that match")],
        ['select(._PID != "347")', tr("the others")],
        ['select(._PID == "347" and .PRIORITY == "3")', tr("both conditions (or: either one)")],
        ['select(.MESSAGE | test("error"; "i"))', tr("a field matching a regular expression, case ignored")],
        ['select(.MESSAGE | contains("timeout"))', tr("a field containing a text")],
        ["select((.PRIORITY | tonumber) <= 3)", tr("a number written as a text, compared as a number")],
        ['select(has("ERRNO"))', tr("the values that have a field")],
      ],
    },
    {
      title: tr("Lists"),
      rows: [
        [".items[]", tr("each element, one after the other")],
        [".items[0]", tr("the first element (.items[-1]: the last)")],
        [".items[:10]", tr("the first 10 elements")],
        ['.items[] | select(.status == "failed")', tr("the elements matching a condition")],
        [".items | map(.name)", tr("one field of each element, as a list")],
        [".items | length", tr("how many elements")],
        ['.. | .name? // empty', tr("a field wherever it is, at any depth")],
      ],
    },
    {
      title: tr("A file of one JSON value per line (logs)"),
      note: tr("Each line is filtered on its own. To work on all the lines together (count, sort, group), start with [., inputs]: the list of every line."),
      rows: [
        ["[., inputs] | length", tr("how many lines")],
        ['[., inputs] | map(select(._PID == "347")) | length', tr("how many lines match")],
        ["[., inputs] | map(._EXE) | unique", tr("the different values of a field")],
        ["[., inputs] | group_by(._EXE) | map({exe: .[0]._EXE, count: length})", tr("how many lines for each value of a field")],
        ["[., inputs] | sort_by(.__REALTIME_TIMESTAMP) | .[-10:]", tr("the last 10 lines, sorted by a field")],
      ],
    },
  ];
}

/** The cheatsheet: a click on an expression runs it (use) and closes the dialog. */
export function JqHelp({ use, onClose }: { use: (expression: string) => void; onClose: () => void }) {
  return (
    <Dialog title={tr("jq cheatsheet")} onClose={onClose} wide>
      <p className="muted small">
        {trx("jq filters the file and shows what the expression outputs. Click an expression to run it, then change it in the field. The full language: {0}.",
          <a href={MANUAL} target="_blank" rel="noreferrer">{tr("the jq manual")}</a>)}
      </p>
      {sections().map((s) => (
        <section key={s.title} className="jq-help-section">
          <h4>{s.title}</h4>
          {s.note && <p className="muted small">{s.note}</p>}
          <table className="grid compact jq-help">
            <tbody>
              {s.rows.map(([expression, what]) => (
                <tr key={expression}>
                  <td><button className="link mono" onClick={() => { use(expression); onClose(); }} title={tr("Run it")}>{expression}</button></td>
                  <td>{what}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      ))}
      <p className="muted small">{tr("Combine with | : the output of the left side is the input of the right side. A wrong expression shows jq's message, with a ^ under the place it could not read.")}</p>
    </Dialog>
  );
}
