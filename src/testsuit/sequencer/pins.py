# Copyright (C) 2026 Laurent Millet-Lacombe
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# This file is part of testsuit.
# testsuit is free software: you can redistribute it and/or modify it under the terms of the GNU Affero
# General Public License as published by the Free Software Foundation, either version 3 of the License,
# or (at your option) any later version.
# testsuit is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without even the
# implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU Affero General
# Public License for more details.
# You should have received a copy of the GNU Affero General Public License along with testsuit. If not,
# see <https://www.gnu.org/licenses/>.

"""Issues pinned to lab components (SPEC section 11.3, README section 13.1).

A **pin** ties an issue of an issue source to one or several components of the lab (a board that resets, a power
supply out of calibration): the Infra tab shows the open issues of a component, the report of a run those of the
components it used. The issue sources are those of a tests repository (workspace) of the sequencer: its
``issues.yml``, read where the sequencer has it (credentials read on the sequencer's host). Pins are the sequencer's,
like the bindings of results, kept in ``storage.results/issues/pins.yml``::

    pins:
      - id: 1
        workspace: workspace0            # the tests repository whose issues.yml gives the source
        issue: {source: bench, id: '42', key: 'bench#42', title, state, url, type?, type_color?, type_icon?}
        components:                      # pinned to now
          - {id: board_1, by: ann, at: 2026-12-12T08:00:00Z}
        unpinned:                        # was pinned to, until
          - {id: psu_2, pinned: {by, at}, by, at, reason}
        note: resets when hot            # optional
        by: ann                          # who pinned it first, and when
        at: 2026-12-12T08:00:00Z
        seen_at: ...                     # when its issue was last read from the tool
        removed: {by, at, reason}        # once pinned to no component any more

An issue has at most one pin per workspace (pinning it again adds components). The issue's state and title are kept as
last seen: listing pins calls no tool unless asked (``refresh``), and a tool that cannot be reached leaves them so.
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any

import yaml

from testsuit.issues.model import OPEN, Issue, IssueError
from testsuit.issues.sources import IssueSources, find_issues_file
from testsuit.sequencer.util import SequencerError, now

log = logging.getLogger("testsuit.sequencer")
PINS = "pins.yml"
SEARCH_LIMIT = 30


class Pins:
    """The issues pinned to the lab's components, and the issue sources of the workspaces they come from."""

    def __init__(self, seq, issues) -> None:
        self.seq = seq
        self.issues = issues                      # the sequencer's Issues: its cache of issues and lists
        self._lock = threading.Lock()
        self._sources: dict[str, tuple[tuple, IssueSources | None]] = {}     # workspace id -> (file stamp, sources)

    # ── storage ────────────────────────────────────────────────────────
    @property
    def path(self) -> Path:
        return self.seq.config.storage_path("results") / "issues" / PINS

    def all(self, removed: bool = False) -> list[dict]:
        try:
            data = yaml.safe_load(self.path.read_text(encoding="utf-8")) or {}
        except FileNotFoundError:
            return []
        except (OSError, yaml.YAMLError) as e:
            raise SequencerError(f"cannot read {self.path}: {e}") from e
        out = [p for p in data.get("pins") or [] if isinstance(p, dict)]
        return out if removed else [p for p in out if not p.get("removed")]

    def _save(self, pins: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(yaml.safe_dump({"pins": pins}, sort_keys=False, allow_unicode=True), encoding="utf-8")
        tmp.replace(self.path)

    # ── workspaces and their issue sources ─────────────────────────────
    def _repositories(self, everyone: bool) -> list[dict]:
        """The tests repositories (id, label, folder...): the Editor's when it is on (those added from the UI too),
        else those of server.workspaces."""
        editor = getattr(self.seq, "editor", None)
        if editor is not None:
            return [r for r in editor.repositories(everyone=everyone) if r["kind"] == "workspace"]
        return [{"id": f"workspace{i}", "kind": "workspace", "label": f"Tests: {f.name}", "folder": str(f)}
                for i, f in enumerate(self.seq.config.workspaces)]

    def sources(self, workspace: str) -> IssueSources | None:
        """The issue sources of a workspace (its issues.yml), read again when the file changed; None: it has none."""
        repo = next((r for r in self._repositories(everyone=True) if r["id"] == workspace), None)
        if repo is None:
            raise SequencerError(f"no workspace '{workspace}'")
        file = find_issues_file(Path(repo["folder"])) if Path(repo["folder"]).is_dir() else None
        if file is None:
            self._sources.pop(workspace, None)
            return None
        stat = file.stat()
        stamp = (str(file), stat.st_mtime_ns, stat.st_size)
        hit = self._sources.get(workspace)
        if hit and hit[0] == stamp:
            return hit[1]
        try:
            found = IssueSources.from_file(file)
        except IssueError as e:
            raise SequencerError(f"workspace '{workspace}': {e}") from e
        self._sources[workspace] = (stamp, found)
        return found

    def workspaces(self) -> list[dict]:
        """The workspaces the user sees, each with its issue sources (cards) and default: those an issue is pinned
        from (``error``: its issues.yml does not read)."""
        out = []
        for repo in self._repositories(everyone=False):
            entry: dict[str, Any] = {"id": repo["id"], "label": repo.get("label") or repo["id"],
                                     "personal": bool(repo.get("personal")), "owner": repo.get("owner"),
                                     "sources": [], "default": None}
            try:
                sources = self.sources(repo["id"])
            except SequencerError as e:
                entry["error"] = str(e)
                sources = None
            if sources is not None:
                entry["sources"] = [sources.card(n) for n in sources.names]
                entry["default"] = sources.default
            out.append(entry)
        return out

    def _require_sources(self, workspace: str) -> IssueSources:
        sources = self.sources(workspace)
        if sources is None:
            raise SequencerError(f"workspace '{workspace}' has no issues.yml: no issue source to pin an issue from")
        return sources

    def search(self, workspace: str, source: str | None = None, text: str = "") -> list[dict]:
        """Open issues of a workspace's sources to pick one from: searched by the tools with ``text``, else the
        latest ones."""
        sources = self._require_sources(workspace)
        names = [source] if source else sources.names
        out = []
        for name in names:
            if name not in sources.names:
                raise SequencerError(f"unknown issue source '{name}' (sources: {', '.join(sources.names)})")
            try:
                found = sources.backend(name).search(text=text, state=OPEN, limit=SEARCH_LIMIT) if text else \
                    self.issues.listed(sources, name, OPEN)[:SEARCH_LIMIT]
            except IssueError as e:
                raise SequencerError(str(e)) from e
            out += [_as_source(i, name).as_dict() for i in found]
        return out

    # ── pinning ────────────────────────────────────────────────────────
    def pin(self, body: dict, by: str = "") -> dict:
        """Pin an issue (a reference or its URL) of a workspace's sources to components: {workspace, issue,
        components, note?}. An issue already pinned from that workspace gets the components it lacks."""
        workspace = str(body.get("workspace") or "").strip()
        if not workspace:
            raise SequencerError("say which workspace's issue sources the issue is from (workspace)")
        comps = body.get("components")
        comps = [comps] if isinstance(comps, str) else list(comps or [])
        comps = list(dict.fromkeys(str(c) for c in comps if str(c)))
        if not comps:
            raise SequencerError("pin the issue to one component at least (components)")
        known = self.seq.lab.inventory.components
        unknown = [c for c in comps if c not in known]
        if unknown:
            raise SequencerError(f"no component {', '.join(unknown)} in the lab")
        sources = self._require_sources(workspace)
        try:
            source, id = sources.parse(str(body.get("issue") or ""))
            issue = self.issues.issue(sources, source, id, refresh=True)
        except IssueError as e:
            raise SequencerError(str(e)) from e
        if issue is None:
            raise SequencerError(f"no issue {source}#{id}")
        issue = _as_source(issue, source)
        note = str(body.get("note") or "").strip()
        at = now()
        with self._lock:
            pins = self.all(removed=True)
            found = next((p for p in pins if not p.get("removed") and p.get("workspace") == workspace
                          and (p.get("issue") or {}).get("key") == issue.key), None)
            if found is None:
                found = {"id": max([int(p.get("id") or 0) for p in pins] + [0]) + 1, "workspace": workspace,
                         "issue": issue.brief(), "components": [], **({"note": note} if note else {}),
                         "by": by or "", "at": at, "seen_at": at}
                pins.append(found)
            else:
                found["issue"], found["seen_at"] = issue.brief(), at
                if note:
                    found["note"] = note
            have = {c.get("id") for c in found["components"]}
            added = [c for c in comps if c not in have]
            if not added:
                raise SequencerError(f"{issue.key} is already pinned to {', '.join(comps)}")
            found["components"] += [{"id": c, "by": by or "", "at": at} for c in added]
            self._save(pins)
        self.seq.notify("issue", {"action": "pinned", "issue": issue.key, "pin": found["id"], "components": added,
                                   "by": by or ""})
        return found

    def unpin(self, pin_id: int, component: str | None, reason: str, by: str = "") -> dict:
        """Unpin an issue from a component (None: from all of them), saying why; a pin left on no component is
        removed."""
        if not str(reason or "").strip():
            raise SequencerError("say why the issue is unpinned (reason)")
        at = now()
        with self._lock:
            pins = self.all(removed=True)
            found = next((p for p in pins if p.get("id") == int(pin_id) and not p.get("removed")), None)
            if found is None:
                raise SequencerError(f"no pin {pin_id}")
            gone = [c for c in found.get("components") or [] if component is None or c.get("id") == component]
            if not gone:
                raise SequencerError(f"{(found.get('issue') or {}).get('key')} is not pinned to {component}")
            found["components"] = [c for c in found.get("components") or [] if c not in gone]
            found.setdefault("unpinned", [])
            found["unpinned"] += [{"id": c.get("id"), "pinned": {"by": c.get("by", ""), "at": c.get("at")},
                                   "by": by or "", "at": at, "reason": str(reason)} for c in gone]
            if not found["components"]:
                found["removed"] = {"by": by or "", "at": at, "reason": str(reason)}
            self._save(pins)
        self.seq.notify("issue", {"action": "unpinned", "issue": (found.get("issue") or {}).get("key"),
                                   "pin": found["id"], "components": [c.get("id") for c in gone], "by": by or ""})
        return found

    # ── reading ────────────────────────────────────────────────────────
    def refreshed(self, pin: dict, refresh: bool = False) -> dict:
        """A pin with its issue as the tool gives it now (kept as last seen when it changed); as last seen when the
        tool cannot be reached (``error``) or its workspace or source is gone."""
        brief = pin.get("issue") or {}
        try:
            sources = self.sources(str(pin.get("workspace") or ""))
        except SequencerError as e:
            return {**pin, "error": str(e)}
        if sources is None or brief.get("source") not in sources.names:
            return pin
        try:
            found = self.issues.issue(sources, brief["source"], brief["id"], refresh)
        except IssueError as e:
            return {**pin, "error": str(e)}
        if found is None:
            return {**pin, "issue": {**brief, "state": "missing"}}
        fresh = _as_source(found, brief["source"]).brief()
        if any(fresh.get(k) != brief.get(k) for k in ("state", "title", "url")):
            with self._lock:
                pins = self.all(removed=True)
                for p in pins:
                    if p.get("id") == pin.get("id"):
                        p["issue"], p["seen_at"] = fresh, now()
                self._save(pins)
        return {**pin, "issue": {**fresh, "assignees": found.assignees, "labels": found.labels}}

    def listing(self, component: str | None = None, workspace: str | None = None, closed: bool = False,
                removed: bool = False, refresh: bool = False) -> list[dict]:
        """The pins (of a component, of a workspace), their issues read again when ``refresh`` (else as last seen,
        no call to the tools); only those of open issues unless ``closed``; the removed ones too with ``removed``."""
        pins = [p for p in self.all(removed) if (workspace is None or p.get("workspace") == workspace)
                and (component is None or component in _ids(p, removed))]
        if refresh:
            pins = [self.refreshed(p, True) for p in pins]
        return [p for p in pins if closed or (p.get("issue") or {}).get("state") in (OPEN, None)]

    def counts(self) -> dict[str, int]:
        """The number of open issues pinned to each component, as last seen (no call to the tools)."""
        out: dict[str, int] = {}
        try:
            pins = self.all()
        except SequencerError as e:              # the Infra tab still shows: the pins' own routes say why
            log.warning("issue pins: %s", e)
            return out
        for p in pins:
            if (p.get("issue") or {}).get("state", OPEN) == OPEN:
                for c in _ids(p):
                    out[c] = out.get(c, 0) + 1
        return out

    def of_component(self, component: str, start: str | None = None, end: str | None = None,
                     refresh: bool = False) -> list[dict]:
        """The issues pinned to a component, flat: the issue's brief with ``pin``, ``workspace``, ``pinned`` {by, at},
        ``note`` and ``components`` (every component it is pinned to). Without ``start``/``end``: pinned now, open
        only. With them (ISO times, a run's activated_at and ended_at): pinned to it at some time between them,
        whatever their state."""
        window = start is not None or end is not None
        out = []
        for p in self.all(removed=window):
            spans = _spans(p, component)
            if not spans:
                continue
            if window:
                if not any((end is None or str(s) <= str(end)) and (u is None or start is None or str(u) >= str(start))
                           for s, u in spans):
                    continue
            if refresh:
                p = self.refreshed(p, True)
            issue = p.get("issue") or {}
            if not window and issue.get("state", OPEN) != OPEN:
                continue
            mine = next((c for c in p.get("components") or [] if c.get("id") == component), None) or \
                next((c.get("pinned") or {} for c in reversed(p.get("unpinned") or []) if c.get("id") == component), {})
            out.append({**issue, "pin": p.get("id"), "workspace": p.get("workspace"),
                        "pinned": {"by": mine.get("by", ""), "at": mine.get("at")},
                        **({"note": p["note"]} if p.get("note") else {}),
                        "components": _ids(p), **({"removed": p["removed"]} if p.get("removed") else {})})
        return out


def _ids(pin: dict, unpinned: bool = False) -> list[str]:
    """The components a pin is on now (and those it was on, with ``unpinned``)."""
    ids = [str(c.get("id")) for c in pin.get("components") or []]
    if unpinned:
        ids += [str(c.get("id")) for c in pin.get("unpinned") or [] if str(c.get("id")) not in ids]
    return ids


def _spans(pin: dict, component: str) -> list[tuple[str | None, str | None]]:
    """When a pin was on a component: (from, until) each time, until None while it still is."""
    spans: list[tuple[str | None, str | None]] = [((c.get("pinned") or {}).get("at"), c.get("at"))
                                                  for c in pin.get("unpinned") or [] if c.get("id") == component]
    spans += [(c.get("at"), None) for c in pin.get("components") or [] if c.get("id") == component]
    return spans


def _as_source(issue: Issue, source: str) -> Issue:
    if issue.source == source:
        return issue
    from dataclasses import replace
    return replace(issue, source=source)
