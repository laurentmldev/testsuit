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

// The Tools tab (#/tools/<tool> in the exploit mode, #/exploit/tools/<tool> in the sequencer): the tools turned on in
// testsuit.toml ([tools] enabled; route /tools), as subtabs: Extract, Inspect, Delete DB data, Grafana datasource
// (only with [grafana]).
import { useEffect, useState } from "react";
import { get } from "../api";
import { classes } from "../util";
import { DeletePage } from "./DeletePage";
import { ExtractPage } from "./ExtractPage";
import { GrafanaPage } from "./GrafanaPage";
import { i18nTexts, tr, trx } from "../i18n";

// the labels of the tools, as app/info gives them (TOOLS of testsuit.app.config)
i18nTexts(["Extract", "Inspect", "Delete DB data", "Grafana datasource"]);

const HINTS: Record<string, string> = {
  extract: tr("Write parameters to an HDF5 or CSV file, or into a database: within a time range, through a chain of steps, renamed"),
  inspect: tr("The rows, times, sample rate, gaps and values of parameters"),
  delete: tr("Delete data of a destination of testsuit.toml (its roles_delete)"),
  grafana: tr("Create the Grafana datasource of a database of a destination of testsuit.toml (its [grafana])"),
};

export function ToolsPage({ base, tool }: { base: string; tool: string }) {
  const [tools, setTools] = useState<{ name: string; label: string }[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { get<{ tools: { name: string; label: string }[] }>("tools").then((r) => setTools(r.tools)).catch((e) => setError(e.message)); }, []);
  // no tool named, or one turned off: the first one on
  useEffect(() => {
    if (tools?.length && !tools.some((t) => t.name === tool)) window.location.replace(`#/${base}/${tools[0].name}`);
  }, [tools, tool]);
  if (error) return <div className="page"><div className="banner error">{error}</div></div>;
  if (!tools) return null;
  if (!tools.length) return <div className="page"><h2>{tr("Tools")}</h2><p className="muted">{trx("No tool is turned on: {0} of testsuit.toml lists none.", <code>[tools] enabled</code>)}</p></div>;
  const current = tools.find((t) => t.name === tool);
  return (
    <div className="tools-host">
      <div className="page subtabs-row"><div className="tabs subtabs">
        {tools.map((t) => <a key={t.name} href={`#/${base}/${t.name}`} title={HINTS[t.name]} className={classes(t.name === tool && "selected")}>{tr(t.label)}</a>)}
      </div></div>
      {current?.name === "extract" && <ExtractPage key="extract" mode="extract" />}
      {current?.name === "inspect" && <ExtractPage key="inspect" mode="inspect" extractAt={tools.some((t) => t.name === "extract") ? `#/${base}/extract` : undefined} />}
      {current?.name === "delete" && <DeletePage />}
      {current?.name === "grafana" && <GrafanaPage />}
    </div>
  );
}
