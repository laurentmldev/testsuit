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

import { tr } from "../i18n";
// JSON Schema of a utests.yml file (testsuit.exploit.mexploit.utest), for completion and hover help.
const STATUS = {
  description: tr("What the check must give on this case: SUCCESS, FAILED (its assertion failed), ERROR (it could not run), or any (not looked at)."),
  anyOf: [
    { enum: ["SUCCESS", "FAILED", "ERROR", "any"] },
    {
      type: "object", additionalProperties: false, required: ["status"],
      properties: {
        status: { enum: ["SUCCESS", "FAILED", "ERROR", "any"], description: tr("The status expected.") },
        message: { type: "string", description: tr("A regular expression searched in the failure message.") },
      },
    },
  ],
};

const PATHS = { anyOf: [{ type: "string" }, { type: "array", items: { type: "string" } }] };

export const UTESTS_SCHEMA = {
  $schema: "http://json-schema.org/draft-07/schema#",
  type: "object",
  additionalProperties: false,
  required: ["scenario", "cases"],
  properties: {
    description: { type: "string", description: tr("What these unit tests are about.") },
    scenario: { type: "string", description: tr("The test run folder (or test suite file) under test, relative to this file.") },
    dictionaries: { ...PATHS, description: tr("Dictionaries of keys rendering the test run, as the datapack tool does (relative to this file).") },
    keys: { type: "object", description: tr("Keys set by hand, overriding the dictionaries (`scenario.duration_s: 30`).") },
    cases: {
      type: "object",
      description: tr("The cases: each runs the test run on its data, in its own mxp process."),
      additionalProperties: {
        type: "object", additionalProperties: false, required: ["data"],
        properties: {
          description: { type: "string", description: tr("What the case shows.") },
          data: { ...PATHS, description: tr("The data folder(s) of the case, relative to this file.") },
          keys: { type: "object", description: tr("Keys of this case only.") },
          dictionaries: { ...PATHS, description: tr("Dictionaries of this case only.") },
          expect: {
            type: "object",
            description: tr("The status expected of each check, by entry name. A check not listed must succeed, unless `\"*\"` says otherwise."),
            additionalProperties: STATUS,
          },
        },
      },
      defaultSnippets: [{ label: "case", body: { "${1:name}": { description: "$2", data: "${1:name}/", expect: { "${3:check}": "FAILED" } } } }],
    },
  },
};
