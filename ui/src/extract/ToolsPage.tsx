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
// (only with [grafana]). With both modes on, the exploit mode's Criteria and Plot pages lead the same row (lead).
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

/** Pages shown as the first subtabs of the Tools tab: [route key ('exploit', 'plot'), label, hint]. */
export type LeadTab = [string, string, string];

function useTools(): [{ name: string; label: string }[] | null, string | null] {
  const [tools, setTools] = useState<{ name: string; label: string }[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { get<{ tools: { name: string; label: string }[] }>("tools").then((r) => setTools(r.tools)).catch((e) => setError(e.message)); }, []);
  return [tools, error];
}

function ToolsRow({ base, tools, tool, lead, page }: { base: string; tools: { name: string; label: string }[]; tool?: string; lead?: LeadTab[]; page?: string }) {
  return (
    <div className="page subtabs-row"><div className="tabs subtabs">
      {(lead || []).map(([key, label, title]) => <a key={key} href={`#/${key}`} title={title} className={classes(page === key && "selected")}>{label}</a>)}
      {tools.map((t) => <a key={t.name} href={`#/${base}/${t.name}`} title={HINTS[t.name]} className={classes(t.name === tool && "selected")}>{tr(t.label)}</a>)}
    </div></div>
  );
}

/** The subtabs row of the Tools tab over a lead page (Criteria, Plot): its tools load in the background. */
export function ToolsSubtabs({ base, lead, page }: { base: string; lead: LeadTab[]; page: string }) {
  const [tools] = useTools();
  return <ToolsRow base={base} tools={tools || []} lead={lead} page={page} />;
}

export function ToolsPage({ base, tool, lead }: { base: string; tool: string; lead?: LeadTab[] }) {
  const [tools, error] = useTools();
  // no tool named, or one turned off: the first one on
  useEffect(() => {
    if (tools?.length && !tools.some((t) => t.name === tool)) window.location.replace(`#/${base}/${tools[0].name}`);
  }, [tools, tool]);
  if (error) return <div className="page"><div className="banner error">{error}</div></div>;
  if (!tools) return null;
  if (!tools.length) return <div className="tools-host">{lead && <ToolsRow base={base} tools={[]} lead={lead} />}<div className="page"><h2>{tr("Tools")}</h2><p className="muted">{trx("No tool is turned on: {0} of testsuit.toml lists none.", <code>[tools] enabled</code>)}</p></div></div>;
  const current = tools.find((t) => t.name === tool);
  return (
    <div className="tools-host">
      <ToolsRow base={base} tools={tools} tool={tool} lead={lead} />
      {current?.name === "extract" && <ExtractPage key="extract" mode="extract" />}
      {current?.name === "inspect" && <ExtractPage key="inspect" mode="inspect" extractAt={tools.some((t) => t.name === "extract") ? `#/${base}/extract` : undefined} />}
      {current?.name === "delete" && <DeletePage />}
      {current?.name === "grafana" && <GrafanaPage />}
    </div>
  );
}
