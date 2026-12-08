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

// Runs jq expressions in a Web Worker (src/jq.ts): jq compiled to WebAssembly (jq-wasm), loaded on the first
// expression. In a worker so that an expression that runs long freezes nothing, and can be stopped (terminate).
import { loadJq } from "jq-wasm";
import wasmUrl from "jq-wasm/jq.wasm?url";

type Jq = Awaited<ReturnType<typeof loadJq>>;
let jq: Promise<Jq> | null = null;

/** jq, loaded once: the wasm fetched here (any server's MIME type for .wasm will do), then compiled. */
function load(): Promise<Jq> {
  jq ||= fetch(wasmUrl)
    .then((r) => {
      if (!r.ok) throw new Error(`jq.wasm: ${r.status}`);
      return r.arrayBuffer();
    })
    .then((wasmBinary) => loadJq({ wasmBinary }));
  jq.catch(() => { jq = null; });   // tried again on the next expression
  return jq;
}

self.onmessage = async (e: MessageEvent<{ id: number; text: string; expression: string }>) => {
  const { id, text, expression } = e.data;
  try {
    const { stdout, stderr, exitCode } = (await load()).raw(text, expression);
    self.postMessage({ id, output: stdout, error: exitCode !== 0 && stderr ? stderr.trim() : null });
  } catch (err: any) {
    self.postMessage({ id, output: "", error: err?.message || String(err) });
  }
};
