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

// The description document of a test definition (sequencer SPEC section 5.2.1): a Markdown file rendered by the
// server as one HTML page, its pictures, PDF pages and Office documents embedded. It is shown in a frame without
// scripts (sandbox), sized to its content: the Datapacks page and the Editor (as the next generation would ship it)
// and the Run page (as its datapack holds it). Remote contents are links, or fetched by the server on demand.
import { useEffect, useRef, useState } from "react";
import { post, url } from "./api";
import { Spinner } from "./util";
import { tr, trx } from "./i18n";

/** Frame that shows a description page (srcdoc or src), as high as its content, in the theme of the UI. */
export function DescriptionFrame({ html, src, maxHeight, onLoaded }: {
  html?: string | null; src?: string; maxHeight?: number; onLoaded?: (doc: Document) => void;
}) {
  const frame = useRef<HTMLIFrameElement>(null);
  const [height, setHeight] = useState(120);
  const fit = () => {
    const doc = frame.current?.contentDocument;
    if (!doc?.documentElement) return;
    const style = getComputedStyle(document.body);
    doc.documentElement.style.colorScheme = getComputedStyle(document.documentElement).colorScheme || "normal";
    doc.body.style.color = style.color;
    doc.body.style.fontFamily = style.fontFamily;
    doc.querySelectorAll("a").forEach((a) => { if (!a.hasAttribute("download")) a.target = "_blank"; });
    // a long document scrolls in its frame when the page has other things to show below it
    const resize = () => setHeight(Math.min(maxHeight || Infinity, Math.max(60, doc.documentElement.scrollHeight + 8)));
    doc.querySelectorAll("img").forEach((img) => { if (!img.complete) img.addEventListener("load", resize); });
    resize();
    onLoaded?.(doc);
  };
  useEffect(() => { setHeight(120); }, [html, src]);
  return (
    <iframe ref={frame} className="description-frame" title={tr("Description")} onLoad={fit} style={{ height }}
      // no script runs in it: the page brings its own pictures and styles only; links open in a new tab
      sandbox="allow-same-origin allow-popups allow-popups-to-escape-sandbox allow-downloads"
      {...(src ? { src } : { srcDoc: html || "" })} />
  );
}

/** The description of a test definition of an Editor session, as the next generation would ship it: its problems
 *  (a content missing fails the generation), then the document. */
export function DescriptionPreview({ sid, testdef, config }: { sid: string; testdef: string; config?: string | null }) {
  const [remote, setRemote] = useState(false);
  const [data, setData] = useState<any>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    setData(null);
    setError(null);
    post(`edit/sessions/${sid}/description`, { testdef, setup_config: config || undefined, inline_remote: remote })
      .then((d) => live && setData(d)).catch((e) => live && setError(e.message));
    return () => { live = false; };
  }, [sid, testdef, config, remote]);
  return (
    <div className="description-preview">
      <RemoteToggle remote={remote} setRemote={setRemote} count={data?.remote?.length || 0} />
      {error && <pre className="error-box">{error}</pre>}
      {!data && !error && <Spinner text={remote ? tr("Rendering the description, fetching its remote contents…") : tr("Rendering the description…")} />}
      {data && [...data.problems.map((p: string) => ["error", p]), ...data.warnings.map((w: string) => ["warning", w])].map(([kind, text]: string[], i: number) => (
        <div key={i} className={kind === "error" ? "error-text small" : "warn-text small"}>{text}</div>
      ))}
      {data?.html && <DescriptionFrame html={data.html} maxHeight={640} />}
    </div>
  );
}

/** The description of a run's test definition, as its datapack holds it. */
export function RunDescription({ runId }: { runId: string }) {
  const [remote, setRemote] = useState(false);
  // whether it names remote contents (links kept as such): only then can they be fetched
  const [hasRemote, setHasRemote] = useState(false);
  const loaded = (doc: Document) => {
    if (doc.querySelector(".tsd-remote, .tsd-description img[src^='http'], .tsd-description object[data^='http']")) setHasRemote(true);
  };
  return (
    <div className="description-preview">
      <RemoteToggle remote={remote} setRemote={setRemote} count={hasRemote || remote ? -1 : 0} />
      <DescriptionFrame src={url(`runs/${runId}/description${remote ? "?inline_remote=true" : ""}`)} onLoaded={loaded} />
    </div>
  );
}

function RemoteToggle({ remote, setRemote, count }: { remote: boolean; setRemote: (v: boolean) => void; count: number }) {
  if (count === 0) return null;
  return (
    <label className="small muted description-remote" title={tr("Remote contents (web addresses) are links; the server can fetch them and show them here instead")}>
      <input type="checkbox" checked={remote} onChange={(e) => setRemote(e.target.checked)} />{" "}
      {count > 0 ? trx("Show the remote contents ({0})", count) : tr("Show the remote contents")}
    </label>
  );
}
