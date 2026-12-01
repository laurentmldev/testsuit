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

// testsuit.toml changed on disk: the page checks every ui.watch_config (/app/info, 5 s by default) and offers to
// reload it. The sources, destinations and Grafana settings apply at once; the other settings at the next start.

import { useEffect, useState } from "react";
import { get, post } from "./api";
import { needs } from "./auth";
import { notify } from "./util";
import { tr } from "./i18n";

export function ConfigWatch({ every }: { every?: number }) {
  const [changed, setChanged] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!every) return;
    let live = true;
    const t = window.setInterval(() => {
      get<{ changed: boolean }>("app/config/changed").then((r) => { if (live) setChanged(r.changed); }).catch(() => { /* not allowed, or the server is away */ });
    }, every * 1000);
    return () => { live = false; window.clearInterval(t); };
  }, [every]);
  if (!changed) return null;
  const reload = () => {
    setBusy(true); setError(null);
    post<{ restart: string[] }>("app/config/reload", {})
      .then((r) => {
        setChanged(false);
        notify(r.restart.length ? tr("testsuit.toml reloaded; applies at the next start: {0}", r.restart.join(", ")) : tr("testsuit.toml reloaded"));
      })
      .catch((e) => setError(String(e.message || e)))
      .finally(() => setBusy(false));
  };
  return (
    <div className="banner info">
      {tr("testsuit.toml changed on disk. Reload it to use its sources and destinations now (its other settings apply at the next start).")}{" "}
      <button className="primary small" disabled={busy} onClick={reload} {...needs("admin")}>{tr("Reload testsuit.toml")}</button>
      {error && <div className="banner error">{error}</div>}
    </div>
  );
}
