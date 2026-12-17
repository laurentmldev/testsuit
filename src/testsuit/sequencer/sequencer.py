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

"""The sequencer kernel: intake, queue, scheduling, run lifecycle, abort, recovery (README sections 9 to 11).

One ``Sequencer`` per lab. The daemon (``tsqd``) serves it over the REST API; ``tsq run --local``
uses the same class in the foreground, with the same SQLite store as lock arbiter.
"""
from __future__ import annotations

import asyncio
import graphlib
import logging
import os
import re
import secrets
import shlex
import shutil
import socket
import threading
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from testsuit.datatools.datapack.baseline import NOT_CONFORM_IN_ITSELF, check_baseline, nonconform_reasons, tool_versions
from testsuit.datatools.datapack.templating import TemplateError, expand_dotted_keys, keys_set_by_hand, parse_value, undefined_keys
from testsuit.sequencer.config import Config
from testsuit.sequencer.engine import (DEFAULT_STOP_GRACE, ERROR, FAILED, SKIPPED, SUCCEEDED, BoundSlot, PhaseRunner, RunContext,
                                       StepRecord, StepRunner, worst)
from testsuit.sequencer.intake import Datapack, check_against_lab, load_datapack, unpack
from testsuit.sequencer.lab import UNUSABLE, Lab, checkout, load_lab, pull_lab, unusable_lab
from testsuit.sequencer.cmdparams import default_params
from testsuit.sequencer.library import without_comments
from testsuit.sequencer.model import FlatStep, Step
from testsuit.sequencer.monitor import Monitor, component_keys, selftest_component
from testsuit.sequencer.scheduler import (Availability, Binding, candidate_resources, find_binding, order_queue)
from testsuit.sequencer.store import ACTIVE_STATES, QUEUED_STATES, Store
from testsuit.sequencer.transports import Transport, create_transport, strict, traced
from testsuit.sequencer.results import LAB_DIFF, RESTORED, copy_step_logs, pack_results, unpack_results
from testsuit.sequencer import review as review_mod
from testsuit.sequencer.runlog import RunLog
if TYPE_CHECKING:
    from testsuit.reqs.coverage import Coverage
from testsuit.sequencer.util import (SequencerError, deep_merge, dump_yaml, duration_text, file_sha256, now, parse_duration,
                                     render, wait_event)

log = logging.getLogger("testsuit.sequencer")

EXIT_CODES = {SUCCEEDED: 0, FAILED: 1, ERROR: 2}
DONE_STATES = ("done", "cancelled")


def load_config_plugins(config: Config) -> list[str]:
    """The installed plugins, and the ones testsuit.toml names ([sequencer] plugins) (added to TESTSUIT_PLUGINS, for child processes too)."""
    from testsuit.plugins import ENV_VAR, load_plugins
    if config.plugins:
        current = [p for p in os.environ.get(ENV_VAR, "").split(",") if p.strip()]
        os.environ[ENV_VAR] = ",".join(current + [p for p in config.plugins if p not in current])
    return load_plugins()


OWNER = f"{socket.gethostname()}:{os.getpid()}"


def owner_alive(owner: str | None) -> bool:
    """Whether the process that submitted a local run is still alive (unknown, on another host: yes)."""
    host, _, pid = (owner or "").rpartition(":")
    if host != socket.gethostname() or not pid.isdigit():
        return True
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _export_event(job: dict, *keys: str) -> dict:
    """An export job as an event: what it exports (``of``: campaign or run, ``target``), and those keys."""
    return {"export": job["id"], "of": job["kind"], "target": job["target"], "mode": job["mode"], **{k: job[k] for k in keys}}


def new_run_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(2)


def _event_line(kind: str, data: dict) -> str:
    """An event as one log line: its kind, then its fields that have a value (long ones cut)."""
    import json
    fields = []
    for key, value in data.items():
        if value in (None, "", [], {}):
            continue
        text = value if isinstance(value, str) else json.dumps(value, default=str, separators=(",", ":"))
        fields.append(f"{key}={text if len(text) <= 160 else text[:157] + '...'}")
    return f"{kind}: " + " ".join(fields)


def _manual_defaults(defaults: dict, keys: dict) -> dict:
    """The default values of a command's parameters for a run by hand: rendered with the keys of the lab, or as
    written when they read a key only a run defines."""
    out = {}
    for name, value in defaults.items():
        try:
            out[name] = render(value, keys, name)
        except SequencerError:
            out[name] = value
    return out


class Sequencer:

    def __init__(self, config: Config, store: Store | None = None, local: bool = False):
        self.config = config
        self.local = local
        from testsuit.sequencer.campaigns import set_report_brand
        set_report_brand(**config.brand)
        for name in ("incoming", "runs", "results"):
            folder = config.storage_path(name)
            try:
                folder.mkdir(parents=True, exist_ok=True)
            except OSError as e:
                where = (f"sequencer.storage.root in {config.file}" if config.file else
                         "no testsuit.toml found (no --config, no $TESTSUIT_CONFIG, no ./testsuit.toml), "
                         "so the default storage.root")
                raise SequencerError(f"cannot create the storage folder '{folder}': {e.strerror} ({where}). "
                                     f"Create it for this user, or point sequencer.storage.root elsewhere.") from e
        self.store = store or Store(config.storage_path("database"))
        try:
            self.lab: Lab = load_lab(config.lab_folder, config.inventory_file, config.lab.require_tag)
        except SequencerError as e:
            # tsqd starts all the same: the UI shows why, the lab is fixed (the Editor) and reloaded meanwhile
            self.lab = unusable_lab(config.lab_folder, config.inventory_file, config.lab.require_tag, str(e))
            log.error(f"tsqd: {UNUSABLE}: {e}")
        self.monitor = Monitor(self.store, config.monitor.interval, self.notify)
        self._transports: dict[str, Transport] = {}
        self._root_lookups: dict[str, tuple[Transport, asyncio.Task]] = {}   # manual_commands: remote root being resolved
        self.monitor.attach(self.lab, self.transport_for)
        if config.selftest.when_idle:
            self.monitor.on_idle = self._selftest_one
        self.executions: dict[str, "RunExecution"] = {}
        self._review_lock = threading.Lock()             # review journals: one writer at a time
        self._restore_lock = threading.Lock()            # run folders unpacked again from their results zip
        self.exports: dict[str, dict] = {}               # export jobs (SPEC §11.2), by id
        self._export_cancel: dict[str, threading.Event] = {}
        from testsuit.sequencer.issues import Issues
        self.issues = Issues(self)                     # issues bound to results (SPEC §11.3)
        self.editor = None                             # the Editor, when the API has it (its workspaces)
        self.subscribers: set[asyncio.Queue] = set()
        self._wake: asyncio.Event | None = None
        self.scheduled_at: str | None = None         # the last walk of the queue
        self.started_at = now()
        # each run's own log in its folder (logs/sequencer.log): its events, and the sequencer's lines about it
        self.run_log = RunLog(self._run_folder)
        logging.getLogger("testsuit").addHandler(self.run_log)

    # ── events ─────────────────────────────────────────────────────────
    def _run_folder(self, run_id: str) -> str | None:
        execution = self.executions.get(run_id)
        if execution is not None:
            return str(execution.datapack.dir)
        run = self.store.get_run(run_id)
        return run["dir"] if run else None

    def notify(self, kind: str, data: dict) -> None:
        self.run_log.event(kind, data)
        if kind not in ("log", "probe", "manual_output", "export_progress"):   # a probe is not an event worth keeping: every few seconds
            self.store.add_event(kind, data)
        if kind not in ("log", "step", "probe", "manual_output", "export_progress"):   # the events in the log of tsqd too (Lab page, Logs)
            log.log(logging.WARNING if kind == "state_mismatch" or str(data.get("verdict", "")).upper() == "ERROR"
                    else logging.INFO, _event_line(kind, data))
        event = {"kind": kind, "ts": now(), **data}
        for queue in list(self.subscribers):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                pass
        if kind in ("component", "run") and self._wake is not None:
            self._wake.set()
        if kind == "run" and data.get("state") in DONE_STATES and data.get("run"):
            try:
                self._campaign_run_ended(data["run"])
            except Exception:                            # never in the way of the run's own end
                log.exception(f"campaign of run {data['run']}")

    def end_streams(self) -> None:
        """End the open event streams (GET /events): the server is stopping, and would otherwise wait
        for these never-ending responses before it exits."""
        for queue in list(self.subscribers):
            while True:
                try:
                    queue.put_nowait(None)
                    break
                except asyncio.QueueFull:
                    queue.get_nowait()                  # the end matters more than an event nobody will read

    def wake(self) -> None:
        if self._wake is not None:
            self._wake.set()

    # ── lab ────────────────────────────────────────────────────────────
    def transport_for(self, comp_id: str) -> Transport:
        if comp_id not in self._transports:
            comp = self.lab.inventory.components[comp_id]
            stage = self.lab.inventory.stages[comp.stages[0]] if comp.stages else None
            resolved = self.lab.resolve(comp, stage)
            transport = create_transport(resolved.transport, comp)
            if comp.ssh_jump:                   # its SSH login goes through another host (checked: no loop)
                transport.jump = self.transport_for(comp.ssh_jump)
            self._transports[comp_id] = transport
        return self._transports[comp_id]

    async def check_connection(self, comp_id: str) -> dict:
        """The SSH connection to a component tested step by step on new connections, through its ``tsq_ssh_jump``
        hosts (``ssh.diagnose``): ``{component, ok, steps, by_hand}``, ``by_hand`` the ssh command that does the same
        with OpenSSH, verbose."""
        from testsuit.sequencer.inventory import ssh_by_hand, ssh_jumps
        from testsuit.sequencer.transports.ssh import SshTransport, diagnose
        components = self.lab.inventory.components
        comp = components[comp_id]
        hops = [self.transport_for(h) for h in [*ssh_jumps(components, comp_id), comp_id]]
        other = [t.component.id for t in hops if not isinstance(t, SshTransport)]
        if other:
            raise SequencerError(f"{', '.join(other)}: not reached with the ssh transport: no SSH connection to test")
        steps = await diagnose(hops)
        login = ssh_by_hand(components, comp_id)["login"]
        return {"component": comp.id, "ok": bool(steps) and all(s["ok"] for s in steps), "steps": steps,
                "by_hand": login.replace("ssh ", "ssh -v ", 1)}

    async def reload_lab(self, pull: bool = False, revision: str | None = None) -> Lab:
        folder = self.config.lab_folder
        previous = pull_lab(folder, revision) if pull else None
        try:
            lab = load_lab(folder, self.config.inventory_file, self.config.lab.require_tag)
        except SequencerError as e:
            if previous:
                checkout(folder, previous)
            if self.lab.error:                  # still unusable: the error shown is the one of this reload
                self.lab = unusable_lab(folder, self.config.inventory_file, self.config.lab.require_tag, str(e))
                self.monitor.attach(self.lab, self.transport_for)
                self.notify("lab", {"git": self.lab.git, "warnings": self.lab.warnings})
            raise
        old = self._transports
        self.lab, self._transports = lab, {}
        self.monitor.attach(lab, self.transport_for)
        for transport in old.values():
            await transport.close()
        self.notify("lab", {"git": lab.git, "warnings": lab.warnings})
        self.wake()
        return lab

    def availability(self) -> Availability:
        resources = self.store.resources()
        return Availability(
            states={rid: r.get("state") or "unknown" for (kind, rid), r in resources.items() if kind == "component"},
            maintenance={key for key, r in resources.items() if r.get("maintenance") or r.get("hold")},
            flags={key: {f for f in ("maintenance", "hold") if r.get(f)} for key, r in resources.items()
                   if r.get("maintenance") or r.get("hold")},
            holders=self.store.holders(), usage=self.store.usage())

    # ── intake ─────────────────────────────────────────────────────────
    def submit(self, zip_path: Path, priority: int | None = None, expected_baseline: dict | None = None,
               routing: dict | None = None) -> dict:
        """Verify, unpack and validate a datapack, and queue it. Non-conform datapacks are accepted, flagged.
        routing: tags its resources must carry over those of its slots (``{stage_tags, component_tags}``)."""
        fields = self._intake(zip_path, priority, expected_baseline, routing)
        return self._queue_run(fields)

    def _intake(self, zip_path: Path, priority: int | None, expected_baseline: dict | None,
                routing: dict | None, campaign_run: str | None = None) -> dict:
        """Unpack and check a datapack; return the fields of its run record (nothing queued yet)."""
        run_id = new_run_id()
        while self.store.get_run(run_id) is not None and self.store.get_run(run_id)["id"] == run_id:
            run_id = new_run_id()                            # several submitted in the same second (a campaign)
        priority = self.config.queue.default_priority if priority is None else int(priority)
        if not 0 <= priority <= 100:
            raise SequencerError("priority must be between 0 and 100")
        routing = routing if routing and (routing.get("stage_tags") or routing.get("component_tags")) else None
        incoming = self.config.storage_path("incoming") / f"{run_id}.zip"
        shutil.copy2(zip_path, incoming)
        run_dir = self.config.storage_path("runs") / run_id
        try:
            bag = unpack(incoming, run_dir)
            datapack = load_datapack(bag, routing)
            problems = check_against_lab(datapack, self.lab)
            if problems:
                raise SequencerError("the lab cannot run this datapack" + (" with the campaign's routing tags" if routing else "")
                                     + ":\n  " + "\n  ".join(problems))
        except Exception:
            shutil.rmtree(run_dir, ignore_errors=True)
            incoming.unlink(missing_ok=True)
            raise
        expected = expected_baseline if expected_baseline is not None else datapack.expected_baseline
        nonconform = []
        if not datapack.conform:
            nonconform += nonconform_reasons(datapack.baseline) or [NOT_CONFORM_IN_ITSELF]
        if datapack.baseline is not None:
            nonconform += check_baseline(datapack.baseline, expected, parts=("datapack", "sources", "tools"))
        elif expected:
            nonconform.append("the datapack has no baseline.yml to check against the expected baseline")
        return dict(id=run_id, name=datapack.name, testdef=datapack.testdef_id, zip=str(incoming),
                    dir=str(bag), priority=priority, conform=not nonconform, nonconform=nonconform,
                    expected_baseline=expected, local=int(self.local), owner=OWNER, routing=routing,
                    campaign_run=campaign_run)

    def _queue_run(self, fields: dict) -> dict:
        self.store.add_run(**fields)
        run = self.store.get_run(fields["id"])
        self.notify("run", {"run": run["id"], "state": "queued", "name": run["name"], "priority": run["priority"],
                            "conform": run["conform"], **({"campaign_run": run["campaign_run"]} if run["campaign_run"] else {})})
        self.wake()
        return run

    # ── campaigns ──────────────────────────────────────────────────────
    def submit_campaign(self, folder: Path, priority: int | None = None) -> dict:
        """Queue every datapack of a generated campaign (``datapack <file>.campaign.yml``), under one campaign run:
        all of them, or none when one is refused. priority: for all its runs, instead of the campaign's."""
        from testsuit.datatools.datapack.campaign import CampaignError, read_manifest
        try:
            manifest = read_manifest(folder)
        except CampaignError as e:
            raise SequencerError(str(e)) from e
        folder = folder if folder.is_dir() else folder.parent
        campaign_id = "c" + new_run_id()
        while self.store.get_campaign_run(campaign_id) is not None:
            campaign_id = "c" + new_run_id()
        routing = manifest.get("routing") or None
        prepared: list[dict] = []
        try:
            for entry in manifest["datapacks"]:
                wanted = priority if priority is not None else entry.get("priority", manifest.get("priority"))
                try:
                    prepared.append(self._intake(folder / entry["zip"], wanted, manifest.get("expected_baseline"),
                                                 routing, campaign_id))
                except SequencerError as e:
                    raise SequencerError(f"campaign '{manifest.get('id')}': {entry.get('testdef')}: {e}") from e
        except Exception:
            for fields in prepared:                          # none of them, then
                shutil.rmtree(self.config.storage_path("runs") / fields["id"], ignore_errors=True)
                Path(fields["zip"]).unlink(missing_ok=True)
            raise
        git = manifest.get("git") or {}
        conform = bool(manifest.get("conform")) and all(f["conform"] for f in prepared)
        entries = [{"testdef": e.get("testdef"), "setup_config": e.get("setup_config"), "datapack": e.get("name"),
                    "run": f["id"]} for e, f in zip(manifest["datapacks"], prepared)]
        self.store.add_campaign_run(
            id=campaign_id, campaign=manifest.get("id"), name=manifest.get("name"), title=manifest.get("title"),
            description=manifest.get("description") or "", file=manifest.get("file"), git=git, conform=conform,
            priority=priority if priority is not None else manifest.get("priority"), routing=routing,
            datasets=manifest.get("datasets") or {}, entries=entries,
            expected_baseline=manifest.get("expected_baseline"), owner=OWNER)
        self.notify("campaign", {"campaign_run": campaign_id, "campaign": manifest.get("id"), "state": "queued",
                                 "runs": len(prepared), "conform": conform})
        for fields in prepared:
            self._queue_run(fields)
        return self.campaign_view(campaign_id)

    def rerun(self, run_id: str) -> dict:
        """Run a datapack of a campaign run again (SPEC section 9.6): a new run of the same datapack zip, unchanged
        (same routing, priority and expected baseline), that takes the place of the ended one in its campaign run.
        The earlier attempt is kept, listed with it; the campaign's verdict is that of each entry's last attempt."""
        run = self.require_run(run_id)
        if not run.get("campaign_run"):
            raise SequencerError(f"run {run['id']} is not part of a campaign run: post it again instead (repost)")
        if run["state"] not in DONE_STATES or run["id"] in self.executions:
            raise SequencerError(f"run {run['id']} is {run['state']}: only an ended run can be run again")
        campaign = self.require_campaign_run(run["campaign_run"])
        entries = campaign.get("entries") or []
        entry = next((e for e in entries if e.get("run") == run["id"]), None)
        if entry is None:
            later = next((e["run"] for e in entries if run["id"] in (e.get("attempts") or [])), None)
            raise SequencerError(f"run {run['id']} is an earlier attempt" + (f": run {later} took its place, run that "
                                 "one again" if later else " of its campaign run"))
        if not Path(run["zip"] or "").is_file():
            raise SequencerError(f"run {run['id']}: its datapack zip is gone, it cannot run again")
        fields = self._intake(Path(run["zip"]), run["priority"], run.get("expected_baseline"), run.get("routing"),
                              campaign["id"])
        fields["rerun_of"] = run["id"]
        entry["attempts"] = [*(entry.get("attempts") or []), run["id"]]
        entry["run"] = fields["id"]
        self.store.update_campaign_run(campaign["id"], entries=entries, ended_at=None, verdict=None)
        new = self._queue_run(fields)
        self.notify("campaign", {"campaign_run": campaign["id"], "campaign": campaign.get("campaign"), "state": "running",
                                 "rerun": {"run": new["id"], "of": run["id"]}})
        return new

    def require_campaign_run(self, campaign_id: str) -> dict:
        campaign = self.store.get_campaign_run(campaign_id)
        if campaign is None:
            raise SequencerError(f"no campaign run '{campaign_id}'")
        return campaign

    def campaign_view(self, campaign_id: str, campaign: dict | None = None) -> dict:
        """A campaign run with its runs and their summary (README, Campaigns), as reviewed (SPEC §11.1)."""
        from testsuit.sequencer.campaigns import summarize
        campaign = campaign or self.require_campaign_run(campaign_id)
        runs = [self.reviewed(r) for r in self.store.campaign_runs_of(campaign["id"])]
        view = summarize(campaign, runs, review=self.campaign_review(campaign["id"]))
        by_id = {r["id"]: r for r in runs}
        for entry in view.get("runs") or []:             # the known issues of its failures (SPEC §11.3), as last seen
            run = by_id.get(entry.get("run"))
            if run is not None and run.get("verdict") not in (None, "succeeded"):
                try:
                    issues = self.issues.known_brief(run)
                except SequencerError:
                    issues = []
                if issues:
                    entry["issues"] = issues
        return view

    def run_requirements(self, run_id: str) -> Coverage:
        """Requirements coverage of a run (SPEC §5.5), from its snapshot; its steps as they are now while it runs."""
        from testsuit.reqs.coverage import coverage_of_runs
        run = self.require_run(run_id)
        execution = self.executions.get(run["id"])
        if execution is not None and execution.ctx is not None:
            run["steps"] = [r.as_dict() for r in execution.ctx.records.values()]
        return coverage_of_runs([self.reviewed(run)])

    def campaign_requirements(self, campaign_id: str) -> Coverage:
        """Requirements coverage of the runs of a campaign run, as reviewed."""
        from testsuit.reqs.coverage import coverage_of_runs
        campaign = self.require_campaign_run(campaign_id)
        return coverage_of_runs([self.reviewed(r) for r in self.store.campaign_runs_of(campaign["id"])])

    # ── reviews of the results (SPEC §11.1) ────────────────────────────
    def review_path(self, run_id: str) -> Path:
        return self.config.storage_path("results") / run_id / review_mod.REVIEW_FILE

    def campaign_review_path(self, campaign_id: str) -> Path:
        return self.config.storage_path("results") / "campaigns" / campaign_id / review_mod.REVIEW_FILE

    def run_review(self, run_id: str) -> dict:
        """The review journal of a run (empty when nobody reviewed it)."""
        return review_mod.load(self.review_path(run_id), {"run": run_id})

    def campaign_review(self, campaign_id: str) -> dict:
        return review_mod.load(self.campaign_review_path(campaign_id), {"campaign_run": campaign_id})

    def reviewed(self, run: dict) -> dict:
        """A run as its review makes it (itself when nobody reviewed it): checks, steps and verdict."""
        if run.get("state") not in review_mod.ENDED or not self.review_path(run["id"]).is_file():
            return run
        try:
            return review_mod.apply_review(run, self.run_review(run["id"]))
        except review_mod.ReviewError as e:
            log.warning(f"run {run['id']}: {e}")
            return run

    def run_review_view(self, run_id: str) -> dict:
        """The review of a run, its results as reviewed, and the reviews of its earlier attempt that fit it."""
        run = self.require_run(run_id)
        review = self.run_review(run["id"])
        view = review_mod.review_view(run, review, self.reviewed(run))
        earlier = self.store.get_run(run["rerun_of"]) if run.get("rerun_of") else None
        view["reapplicable"] = review_mod.reapplicable(run, earlier, self.run_review(earlier["id"]), review) \
            if earlier and review_mod.state(review) != review_mod.SIGNED_OFF else []
        return view

    def review_run(self, run_id: str, body: dict, by: str) -> dict:
        """Add an entry to the review of an ended run: a status or a comment on a target, a revoke, a sign-off, a
        reopening; ``{action: reapply, entries: [ids]}`` takes the reviews of its earlier attempt (rerun_of)."""
        run = self.require_run(run_id)
        with self._review_lock:
            review = self.run_review(run["id"])
            if body.get("action") == "reapply":
                earlier = self.store.get_run(run["rerun_of"]) if run.get("rerun_of") else None
                if earlier is None:
                    raise SequencerError(f"run {run['id']} runs no earlier attempt again: nothing to reapply")
                fits = {e["id"]: e for e in review_mod.reapplicable(run, earlier, self.run_review(earlier["id"]), review)}
                wanted = [int(i) for i in body.get("entries") or fits]
                missing = [i for i in wanted if i not in fits]
                if missing:
                    raise SequencerError(f"entries {missing} of run {earlier['id']} do not fit run {run['id']} "
                                         "(another raw result, or reviewed here already)")
                added = [review_mod.add(review, {"action": "review", "target": fits[i]["target"],
                                                 "status": fits[i].get("status"), "reason": fits[i].get("reason"),
                                                 "comment": fits[i].get("comment"), "ref": fits[i].get("ref"),
                                                 "reapplied_from": {"run": earlier["id"], "entry": i}}, by, run)
                         for i in wanted]
            else:
                added = [review_mod.add(review, body, by, run)]
            review_mod.save(self.review_path(run["id"]), review)
        self._reviewed(run, added)
        return self.run_review_view(run["id"])

    def review_campaign(self, campaign_id: str, body: dict, by: str) -> dict:
        """Add an entry to the review of a campaign run: a comment on it, a sign-off (of every run of it whose
        review is open too), a reopening."""
        campaign = self.require_campaign_run(campaign_id)
        action = body.get("action") or "review"
        with self._review_lock:
            review = self.campaign_review(campaign["id"])
            view = self.campaign_view(campaign["id"], campaign)
            if action == "sign_off" and view["state"] != "done":
                raise SequencerError(f"campaign run {campaign['id']} is {view['state']}: sign it off once its runs ended")
            entry = review_mod.add(review, body, by, campaign=True)
            if action == "sign_off":                           # its runs reviewed and not signed off yet: with it
                for r in view["runs"]:
                    path = self.review_path(r["run"])
                    run_review = review_mod.load(path, {"run": r["run"]})
                    if review_mod.state(run_review) == review_mod.OPEN:
                        review_mod.add(run_review, {"action": "sign_off", "comment": f"with campaign run {campaign['id']}"},
                                       by, self.store.get_run(r["run"]))
                        review_mod.save(path, run_review)
            review_mod.save(self.campaign_review_path(campaign["id"]), review)
        self.notify("review", {"campaign_run": campaign["id"], "action": entry["action"], "by": entry["by"],
                               "state": review_mod.state(review)})
        self._write_campaign_report(campaign["id"])
        return self.campaign_view(campaign["id"])

    def _reviewed(self, run: dict, entries: list[dict]) -> None:
        review = self.run_review(run["id"])
        for entry in entries:
            self.notify("review", {"run": run["id"], "campaign_run": run.get("campaign_run"), "action": entry["action"],
                                   "by": entry["by"], "entry": entry["id"],
                                   **({"target": review_mod.target_label(entry["target"])} if entry.get("target") else {}),
                                   **({"status": entry["status"]} if entry.get("status") else {}),
                                   "state": review_mod.state(review)})
        if run.get("campaign_run"):
            self._write_campaign_report(run["campaign_run"])

    def read_run_file(self, run: dict, rel: str) -> bytes | None:
        """A file of a run, from its run folder while it exists, else from its results zip (None: no such file)."""
        folder = Path(run["dir"]) if run.get("dir") else None
        if folder is not None and folder.is_dir():
            path = (folder / rel).resolve()
            if not path.is_relative_to(folder.resolve()) or not path.is_file():
                return None
            return path.read_bytes()
        if run.get("results") and Path(run["results"]).is_file():
            import zipfile
            with zipfile.ZipFile(run["results"]) as z:
                root = z.namelist()[0].split("/")[0]
                try:
                    return z.read(f"{root}/{rel}")
                except KeyError:
                    return None
        return None

    def live_run(self, run_id: str) -> dict:
        """A run, with its steps as they are now while it runs."""
        run = self.require_run(run_id)
        execution = self.executions.get(run["id"])
        if execution is not None and execution.ctx is not None:
            run["steps"] = [r.as_dict() for r in execution.ctx.records.values()]
        return run

    def exploit_record(self, run: dict, step: str) -> dict:
        """The record of an exploit step of a run, by its key (``<phase>:<step>``) or its id alone when unique."""
        records = [r for r in run.get("steps") or [] if r.get("exploit")]
        found = [r for r in records if review_mod.step_key(r) == step] or [r for r in records if r.get("id") == step]
        if len(found) != 1:
            raise SequencerError(f"run {run['id']} has no single exploit step '{step}'")
        return found[0]

    def exploit_report_html(self, run_id: str, step: str) -> str:
        """The exploit report of an exploit step, its checks shown as reviewed (SPEC §11.1)."""
        run = self.reviewed(self.live_run(run_id))
        record = self.exploit_record(run, step)
        rel = (record.get("exploit") or {}).get("report")
        data = self.read_run_file(run, rel) if rel else None
        if data is None:
            raise SequencerError(f"run {run['id']}: step {step} has no exploit report")
        return review_mod.reviewed_exploit_html(data.decode("utf-8", "replace"), record, run.get("review"))

    def run_report_html(self, run_id: str, links=None, sections=None) -> str:
        """The report of a run (SPEC §11.2), as reviewed, with the sections asked (``reportsections``; None: the
        default ones)."""
        from testsuit.sequencer.export import log_summaries
        from testsuit.sequencer.reportsections import Selection
        from testsuit.sequencer.runreport import run_report_html
        selection = Selection.parse(sections)
        run = self.reviewed(self.live_run(run_id))
        data = self.report_data(run, selection)
        return run_report_html(run, self.run_review(run["id"]).get("entries") or [], links,
                               self.run_requirements(run["id"]), issues=self.issues.known_brief(run),
                               logs=log_summaries(self, run), sections=selection, data=data)

    def report_data(self, run: dict, selection):
        """What the sections of a run report read beside the run record (``runreport.ReportData``): only what the
        sections selected need."""
        from testsuit.sequencer import reportparts as parts
        from testsuit.sequencer.results import LAB_DIFF, WORKSPACE_DIFF
        from testsuit.sequencer.runreport import ReportData
        data = ReportData()
        need_baseline = any(s in selection for s in ("baseline", "configuration", "files"))
        if need_baseline:
            raw = self.read_run_file(run, "baseline.yml")
            try:
                data.baseline = yaml.safe_load(raw) if raw else None
            except yaml.YAMLError:
                data.baseline = None
        if "configuration" in selection:
            conf = ((data.baseline or {}).get("run") or {}).get("configuration")
            if conf is None and run.get("binding"):     # a run recorded before: the lab as it is now
                conf = {**parts.configuration_snapshot(self.lab, run.get("binding")), "source": "lab"}
            data.configuration = conf
        if "baseline" in selection:
            for attr, rel in (("lab_diff", LAB_DIFF), ("workspace_diff", WORKSPACE_DIFF)):
                raw = self.read_run_file(run, rel)
                setattr(data, attr, raw.decode("utf-8", "replace") if raw else None)
        if "files" in selection:
            data.files = parts.run_files(self, run, data.baseline) if (run.get("dir") or run.get("results")) else None
        if "description" in selection:
            data.description = self._report_description(run, selection.has("description", "inline_remote"))
        if "issues" in selection:
            data.component_issues = self._component_issues(run, data.configuration)
        return data

    def _report_description(self, run: dict, inline_remote: bool) -> str | None:
        """The test description as HTML (testsuit.sequencer.description, once there), from the run's datapack."""
        try:
            from testsuit.sequencer.description import render_description
        except ImportError:
            return None
        folder = Path(run["dir"]) if run.get("dir") else None
        try:
            if folder is not None and (folder / "definition").is_dir():
                return render_description(folder, inline_remote)
            if run.get("results") and Path(run["results"]).is_file():
                import tempfile
                import zipfile
                with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(run["results"]) as z:
                    root = z.namelist()[0].split("/")[0]
                    for name in z.namelist():
                        if name.startswith(f"{root}/definition/") and not name.endswith("/"):
                            target = Path(tmp) / name.split("/", 1)[1]
                            target.parent.mkdir(parents=True, exist_ok=True)
                            target.write_bytes(z.read(name))
                    return render_description(Path(tmp), inline_remote)
        except Exception as e:
            log.warning(f"run {run['id']}: its description for the report: {e}")
        return None

    def _component_issues(self, run: dict, configuration: dict | None) -> list[dict]:
        """The issues pinned to the run's components while it ran (once components can have issues pinned)."""
        find = getattr(self.issues, "component_issues", None)
        comps = list(dict.fromkeys((run.get("binding") or {}).get("slots", {}).values()))
        if find is None or not comps:
            return []
        out: dict[str, dict] = {}
        for comp in comps:
            try:
                found = find(comp, start=run.get("activated_at"), end=run.get("ended_at"))
            except Exception as e:
                log.warning(f"run {run['id']}: the issues of component {comp}: {e}")
                continue
            for issue in found or []:
                key = str(issue.get("pin") or f"{issue.get('source')}:{issue.get('id')}")
                entry = out.setdefault(key, {**issue, "run_components": []})
                entry["run_components"].append(comp)
        return list(out.values())

    def has_description(self, run: dict) -> bool:
        """Whether the datapack of a run ships a description document (SPEC §5.2.1): in its folder, else in its
        results zip once retention removed the folder."""
        from testsuit.sequencer.description import DESCRIPTION_DIR, MAIN, description_dir
        if run.get("dir") and Path(run["dir"]).is_dir():
            return (description_dir(Path(run["dir"])) / MAIN).is_file()
        zip_path = Path(run["results"]) if run.get("results") else None
        if zip_path is None or not zip_path.is_file():
            return False
        try:
            with zipfile.ZipFile(zip_path) as archive:
                return any(n.endswith(f"/definition/{DESCRIPTION_DIR}/{MAIN}") for n in archive.namelist())
        except (OSError, zipfile.BadZipFile):
            return False

    def run_description_html(self, run_id: str, inline_remote: bool = False) -> str | None:
        """The description document of a run's test definition as one HTML page (SPEC §5.2.1), its folder unpacked
        again from the results zip when gone; None when it has none."""
        from testsuit.sequencer.description import page, render_description
        run = self.require_run(run_id)
        self.restore_run_folder(run)
        if not run.get("dir") or not Path(run["dir"]).is_dir():
            return None
        fragment = render_description(Path(run["dir"]), inline_remote)
        return page(fragment, f"{run.get('testdef') or run['id']}: description") if fragment else None

    # ── exported reports (SPEC §11.2) ──────────────────────────────────
    def _export_stamp(self, kind: str, target: str) -> str:
        """What an export of a target depends on: its runs' states and ends, their reviews (a change: a new export)."""
        import hashlib
        runs = self.store.campaign_runs_of(target) if kind == "campaign" else [self.require_run(target)]
        paths = [self.review_path(r["id"]) for r in runs] + ([self.campaign_review_path(target)] if kind == "campaign" else [])
        parts = [f"{r['id']}:{r.get('state')}:{r.get('ended_at')}" for r in runs] + \
                [f"{p}:{p.stat().st_mtime_ns if p.is_file() else 0}" for p in paths]
        return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]

    async def start_export(self, kind: str, target: str, mode: str = "complete", include_results: bool = False,
                           sequencer_url: str = "", sections=None) -> dict:
        """Export the report of a campaign run (kind campaign) or of a run, in the background: a job whose progress
        is sent as export_progress events; an export of the same results and reviews is given again, not redone."""
        from testsuit.sequencer import export as ex
        if mode not in (ex.SYNTHETIC, ex.COMPLETE):
            raise SequencerError(f"unknown export mode '{mode}' (synthetic or complete)")
        if sections is not None and kind != "run":
            raise SequencerError("report sections are chosen for the report of a run only")
        if sections is not None:                        # the sections chosen replace the mode
            from testsuit.sequencer.reportsections import Selection
            sections = str(Selection.parse(sections))
            mode = ex.COMPLETE if ex.holds_pages(Selection.parse(sections)) else ex.SYNTHETIC
        if kind == "campaign":
            target = self.require_campaign_run(target)["id"]
        elif kind == "run":
            target = self.require_run(target)["id"]
        else:
            raise SequencerError(f"unknown export kind '{kind}'")
        key = f"{kind}:{target}:{mode}:{sections or ''}:{int(bool(include_results))}:{self._export_stamp(kind, target)}"
        for job in self.exports.values():
            if job["key"] == key and (job["state"] == "running" or (job["state"] == "done" and Path(job["file"]).is_file())):
                return dict(job)
        job = {"id": secrets.token_hex(6), "kind": kind, "target": target, "mode": mode, "sections": sections,
               "include_results": bool(include_results), "state": "running", "stage": "starting", "done": 0,
               "total": 0, "started_at": now(), "ended_at": None, "key": key, "file": None, "name": None,
               "size": None, "sha256": None, "error": None}
        self.exports[job["id"]] = job
        self._export_cancel[job["id"]] = cancel = threading.Event()
        loop = asyncio.get_running_loop()
        self.notify("export", _export_event(job, "state"))
        loop.run_in_executor(None, self._build_export, job, cancel, loop, sequencer_url)
        return dict(job)

    def _build_export(self, job: dict, cancel: threading.Event, loop, sequencer_url: str) -> None:
        from testsuit.sequencer import export as ex
        last = [0.0]

        def progress(stage: str, done: int, total: int) -> None:
            job.update(stage=stage, done=done, total=total)
            if time.monotonic() - last[0] > 0.2 or done == total:      # a few events a second, at most
                last[0] = time.monotonic()
                loop.call_soon_threadsafe(self.notify, "export_progress", _export_event(job, "stage", "done", "total"))
        try:
            if job["kind"] == "campaign":
                export = ex.campaign_export(self, job["target"], job["mode"], sequencer_url, job["include_results"],
                                            progress, cancel.is_set)
            else:
                export = ex.run_export(self, job["target"], job["mode"], sequencer_url, job["include_results"], progress,
                                       cancel.is_set, sections=job.get("sections"))
            folder = self.config.storage_path("results") / "exports"
            folder.mkdir(parents=True, exist_ok=True)
            if job["kind"] == "campaign":
                campaign = self.require_campaign_run(job["target"])
                stem = f"{campaign.get('campaign') or 'campaign'}_{job['target']}"
            else:
                run = self.require_run(job["target"])
                stem = f"{(run.get('name') or 'run')}_{job['target']}"
            stem = re.sub(r"[^\w.@-]+", "_", stem) + ("_report" if job.get("sections") else f"_{job['mode']}_report")
            job.update(stage="writing")
            out = ex.write(export, folder / job["id"] / stem, job["include_results"], synthetic=job["mode"] == ex.SYNTHETIC)
            job.update(stage="checksum")
            job.update(state="done", file=str(out), name=out.name, size=out.stat().st_size, sha256=file_sha256(out))
            for other in list(self.exports.values()):                    # the earlier exports of it: gone
                if other is not job and other["key"].rsplit(":", 1)[0] == job["key"].rsplit(":", 1)[0] \
                        and other["state"] != "running" and other.get("file"):
                    shutil.rmtree(Path(other["file"]).parent, ignore_errors=True)
                    self.exports.pop(other["id"], None)
        except ex.Cancelled:
            job.update(state="cancelled", error="cancelled")
        except Exception as e:
            log.exception(f"export {job['id']} of {job['kind']} {job['target']}")
            job.update(state="failed", error=f"{type(e).__name__}: {e}")
        finally:
            job["ended_at"] = now()
            self._export_cancel.pop(job["id"], None)
            loop.call_soon_threadsafe(self.notify, "export", _export_event(job, "state", "name", "size", "sha256", "error"))

    def export_job(self, job_id: str) -> dict:
        job = self.exports.get(job_id)
        if job is None:
            raise SequencerError(f"no export '{job_id}' (exports are kept until tsqd restarts)")
        return dict(job)

    def cancel_export(self, job_id: str) -> dict:
        job = self.export_job(job_id)
        if job_id in self._export_cancel:
            self._export_cancel[job_id].set()
        return job

    def _archive_review(self, run_id: str) -> None:
        """A run posted again: its review is about results that are gone, kept aside (results/reviews-archive)."""
        path = self.review_path(run_id)
        if path.is_file():
            archive = self.config.storage_path("results") / "reviews-archive"
            archive.mkdir(parents=True, exist_ok=True)
            path.replace(archive / f"{run_id}-{now().replace(':', '')}.yml")

    def campaign_views(self, limit: int = 200) -> list[dict]:
        return [self.campaign_view(c["id"], c) for c in self.store.campaign_runs(limit)]

    def _campaign_run_ended(self, run_id: str) -> None:
        """When the last run of a campaign run ends: its verdict, and its report written with the results."""
        run = self.store.get_run(run_id)
        if not run or not run.get("campaign_run"):
            return
        view = self.campaign_view(run["campaign_run"])
        if view["state"] != "done":
            return
        report = self._write_campaign_report(view["id"], view)
        self.store.update_campaign_run(view["id"], ended_at=now(), verdict=view["verdict"], report=report)
        self.notify("campaign", {"campaign_run": view["id"], "campaign": view["campaign"], "state": "done",
                                 "verdict": view["verdict"]})

    def _write_campaign_report(self, campaign_id: str, view: dict | None = None) -> str | None:
        """The report of a campaign run that ended, in its results folder (again after each review)."""
        from testsuit.sequencer.campaigns import report_html
        view = view or self.campaign_view(campaign_id)
        if view["state"] != "done":
            return None
        folder = self.config.storage_path("results") / "campaigns" / view["id"]
        try:
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "report.html").write_text(report_html(view, base="../", requirements=self.campaign_requirements(view["id"])),
                                                encoding="utf-8")
            return str(folder / "report.html")
        except OSError as e:
            log.warning(f"campaign run {view['id']}: writing its report: {e}")
            return None

    async def abort_campaign(self, campaign_id: str, mode: str) -> dict:
        """Cancel (or kill) every run of a campaign run that has not ended."""
        campaign = self.require_campaign_run(campaign_id)
        for run in self.store.campaign_runs_of(campaign["id"]):
            if run["state"] not in DONE_STATES:
                try:
                    await self.abort(run["id"], mode)
                except SequencerError as e:
                    log.warning(f"campaign run {campaign['id']}: {mode} of run {run['id']}: {e}")
        return self.campaign_view(campaign["id"])

    # ── scheduling ─────────────────────────────────────────────────────
    def schedule(self) -> list[str]:
        """Walk the queue once and activate what can run; return the activated run ids."""
        if self.lab.error:                              # nothing runs on a lab that does not load: the runs wait
            waiting = f"{UNUSABLE}: {self.lab.error}"
            for run in self.store.queue():
                if run["local"] != self.local or run["id"] in self.executions:
                    continue
                if run["waiting_for"] != waiting or run["state"] != "waiting_resources":
                    self.store.update_run(run["id"], state="waiting_resources", waiting_for=waiting)
                    self.notify("run", {"run": run["id"], "state": "waiting_resources", "waiting_for": waiting})
            return []
        avail = self.availability()
        reserved: set[tuple[str, str]] = set()
        started = []
        queue = order_queue(self.store.queue(), self.config.aging(), time.time())
        for run in queue:
            if run["local"] != self.local or (self.local and run["owner"] != OWNER):
                continue                                     # tsq run --local only runs its own datapack, tsqd none of them
            if run["id"] in self.executions:
                continue
            try:
                datapack = load_datapack(Path(run["dir"]), run.get("routing"))
            except SequencerError as e:
                self.finish_without_running(run["id"], f"invalid datapack: {e}")
                continue
            phases = datapack.pipeline.phases if datapack.pipeline.reserve == "all" else datapack.pipeline.phases[:1]
            binding, reasons = find_binding(self.lab, datapack.needs, phases, avail, run["id"], avoid=reserved,
                                            testdef=datapack.testdef_id)
            if binding is not None:
                conflicts = self.store.try_lock(run["id"], binding.locks(self.lab))
                if not conflicts:
                    self.activate(run, datapack, binding)
                    started.append(run["id"])
                    avail = self.availability()
                    continue
                reasons = conflicts
            reserved |= candidate_resources(self.lab, datapack.needs, phases, avail)
            waiting = "; ".join(reasons)
            if run["waiting_for"] != waiting or run["state"] != "waiting_resources":
                self.store.update_run(run["id"], state="waiting_resources", waiting_for=waiting)
                self.notify("run", {"run": run["id"], "state": "waiting_resources", "waiting_for": waiting})
        return started

    def activate(self, run: dict, datapack: Datapack, binding: Binding) -> None:
        self.store.update_run(run["id"], state="reserved", activated_at=now(), waiting_for="",
                              binding=binding.as_dict(), warnings=self.lab.warnings)
        for resource in set(binding.stage_slots.values()) | set(binding.slots.values()):
            self.store.add_usage(resource, datapack.testdef_id)
        self.notify("run", {"run": run["id"], "state": "reserved", "binding": binding.as_dict()})
        execution = RunExecution(self, run["id"], datapack, binding)
        self.executions[run["id"]] = execution
        execution.task = asyncio.ensure_future(execution.run())

    def finish_without_running(self, run_id: str, reason: str, state: str = "done", verdict: str = ERROR) -> None:
        self.store.release(run_id)
        self.store.update_run(run_id, state=state, verdict=verdict, reason=reason, ended_at=now())
        self.notify("run", {"run": run_id, "state": state, "verdict": verdict, "reason": reason})

    SCHEDULE_EVERY = 5.0                         # s: the queue is walked again at least this often (and on any change)

    async def scheduler_loop(self) -> None:
        self._wake = asyncio.Event()
        while True:
            try:
                self.schedule()
            except Exception:
                log.exception("scheduler error")
            self.scheduled_at = now()
            await wait_event(self._wake, self.SCHEDULE_EVERY)
            self._wake.clear()

    def retry_now(self, run_id: str) -> dict:
        """Check again now whether a waiting run, or its waiting phase, can start (instead of at the next check)."""
        run = self.require_run(run_id)
        execution = self.executions.get(run["id"])
        if execution is not None and execution.wait is not None:
            execution.retry.set()
            self.notify("phase", {"run": run["id"], "phase": execution.wait.get("phase"), "state": "retry"})
        elif run["state"] in QUEUED_STATES:
            self.wake()
        else:
            raise SequencerError(f"run {run['id']} is not waiting ({run['state']})")
        return {"run": run["id"], "retry": True}

    def wait_info(self, run: dict) -> dict | None:
        """Why a run, or its next phase, does not start yet, since when, and when it is checked again."""
        execution = self.executions.get(run["id"])
        if execution is not None and execution.wait is not None:
            return dict(execution.wait)
        if run["state"] == "waiting_resources" or (run["state"] == "queued" and run.get("waiting_for")):
            checked = self.scheduled_at
            return {"phase": None, "cause": "requeued" if run["state"] == "queued" else "resources",
                    "reasons": [r for r in (run.get("waiting_for") or "").split("; ") if r],
                    "checked_at": checked, "every": self.SCHEDULE_EVERY, "since": run.get("submitted_at"),
                    "next_check": _later(checked, self.SCHEDULE_EVERY) if checked else None,
                    "attempts": run.get("attempts") or 0, "max_attempts": self.config.selftest.max_attempts}
        return None

    # ── operator actions ───────────────────────────────────────────────
    def set_priority(self, run_id: str, priority: int) -> dict:
        run = self.require_run(run_id)
        if run["state"] not in QUEUED_STATES:
            raise SequencerError(f"run {run['id']} is {run['state']}: only a queued run's priority can change")
        if not 0 <= int(priority) <= 100:
            raise SequencerError("priority must be between 0 and 100")
        self.store.update_run(run["id"], priority=int(priority))
        self.notify("run", {"run": run["id"], "priority": int(priority)})
        self.wake()
        return self.store.get_run(run["id"])

    def repost(self, run_id: str) -> dict:
        """Queue an ended run again, same run id: its outputs (run folder, results) are removed and its
        datapack unpacked afresh from the posted zip."""
        run = self.require_run(run_id)
        if run["state"] not in DONE_STATES or run["id"] in self.executions:
            raise SequencerError(f"run {run['id']} is {run['state']}: only an ended run can be posted again")
        incoming = Path(run["zip"] or "")
        if not incoming.is_file():
            raise SequencerError(f"run {run['id']}: its datapack zip is gone, post the datapack again")
        runs = self.config.storage_path("runs")
        run_dir, fresh = runs / run["id"], runs / f".{run['id']}.repost"
        shutil.rmtree(fresh, ignore_errors=True)
        try:                                                  # unpacked and checked aside: a refusal keeps the old run
            bag = unpack(incoming, fresh)
            problems = check_against_lab(load_datapack(bag, run.get("routing")), self.lab)
            if problems:
                raise SequencerError("the lab cannot run this datapack:\n  " + "\n  ".join(problems))
        except Exception:
            shutil.rmtree(fresh, ignore_errors=True)
            raise
        shutil.rmtree(run_dir, ignore_errors=True)
        self._archive_review(run["id"])
        shutil.rmtree(self.config.storage_path("results") / run["id"], ignore_errors=True)
        fresh.rename(run_dir)
        self.store.release(run["id"])
        self.store.update_run(run["id"], state="queued", verdict=None, reason=None, submitted_at=now(),
                              activated_at=None, ended_at=None, waiting_for=None, attempts=0, binding=None,
                              phase=None, results=None, warnings=None, steps=None, abort=None, interventions=None,
                              # its step mode kept, not what happened at its breakpoints
                              control={k: v for k, v in (run.get("control") or {}).items() if k not in ("paused", "timed_out")},
                              dir=str(run_dir / bag.name), local=int(self.local), owner=OWNER)
        if run.get("campaign_run"):                          # its campaign run is not over any more
            self.store.update_campaign_run(run["campaign_run"], ended_at=None, verdict=None)
        self.notify("run", {"run": run["id"], "state": "queued", "name": run["name"], "priority": run["priority"],
                            "conform": bool(run["conform"]), "reposted": True})
        self.wake()
        return self.store.get_run(run["id"])

    def answer_manual(self, run_id: str, step: str, body: dict, by: str = "") -> dict:
        """The operator's answer to a manual operation a run waits for (SPEC section 6.9): a check ticked or not,
        or the operation done or failed. step: its record key ('<phase>:<step>'), or a unique prefix of it."""
        from testsuit.sequencer.manualstep import acknowledge
        run = self.require_run(run_id)
        execution = self.executions.get(run["id"])
        ctx = execution.ctx if execution is not None else None
        if ctx is None:
            raise SequencerError(f"run {run['id']} is {run['state']}" + (" (run by another process: tsq run --local)"
                                 if run.get("local") and run["state"] not in DONE_STATES else "")
                                 + ": it waits for no manual operation here")
        keys = [k for k in ctx.manual_waits if k == step] or [k for k in ctx.manual_waits if k.startswith(step)]
        if len(keys) != 1:
            waiting = ", ".join(ctx.manual_waits) or "none"
            raise SequencerError(f"run {run['id']}: no single manual operation '{step}' waiting (waiting: {waiting})")
        record, answer = ctx.records[keys[0]], ctx.manual_waits[keys[0]]
        outcome = acknowledge(record.manual, body, by)
        ctx.notify("step", {"run": run["id"], **record.as_dict()})
        if outcome and not answer.done():
            answer.set_result(outcome)
        return record.as_dict()

    # ── operator controls (SPEC section 9.7) ────────────────────────────
    def _live(self, run_id: str):
        run = self.require_run(run_id)
        execution = self.executions.get(run["id"])
        if execution is None or execution.ctx is None:
            raise SequencerError(f"run {run['id']} is {run['state']}" + (" (run by another process: tsq run --local)"
                                 if run.get("local") and run["state"] not in DONE_STATES else "")
                                 + ": no step of it runs here now")
        return run, execution

    def set_control(self, run_id: str, mode: str | None = None, breakpoints: list[str] | None = None,
                    cleared: list[str] | None = None) -> dict:
        """Step-by-step mode of a run, queued or running: 'off', 'each' (pause after every step) or 'breakpoints'
        (after the steps listed, '<phase>:<step>' or '<step>', and those whose pipeline writes a 'breakpoint', but
        the ones in 'cleared'). Turning it off lets paused steps go on."""
        run = self.require_run(run_id)
        if run["state"] in DONE_STATES:
            raise SequencerError(f"run {run['id']} is {run['state']}")
        control = dict(run.get("control") or {})
        if mode is not None:
            if mode not in ("off", "each", "breakpoints"):
                raise SequencerError(f"step mode '{mode}': 'off', 'each' or 'breakpoints'")
            control["mode"] = mode
        if breakpoints is not None:
            control["breakpoints"] = [str(b) for b in breakpoints]
        if cleared is not None:
            control["cleared"] = [str(b) for b in cleared]
        control.setdefault("mode", "off")
        control.setdefault("breakpoints", [])
        control.setdefault("cleared", [])
        execution = self.executions.get(run["id"])
        ctx = execution.ctx if execution is not None else None
        if ctx is not None:
            ctx.step_mode = {"mode": control["mode"], "breakpoints": control["breakpoints"], "cleared": control["cleared"]}
            runner = ctx.phase_runner
            if runner is not None:                       # paused steps the new mode no longer stops at
                for pause in list(ctx.pauses.values()):
                    if not runner.pauses_after(pause["step"], pause.get("ran", pause["verdict"])):
                        runner.resume(pause["step"])
            execution.save_control()
        else:
            self.store.update_run(run["id"], control=control)
        self.notify("run", {"run": run["id"], "state": run["state"], "control": control})
        return self.store.get_run(run["id"])

    async def step_action(self, run_id: str, step: str, action: str, by: str = "", reason: str = "") -> dict:
        """An operator action on a step of the phase running now ('<phase>:<step>' or '<step>'): 'next' lets a
        paused step go on, 'run_again' runs it and the steps that need it again, 'continue' goes on past it (a
        reason is required, and the run is no longer conform)."""
        run, execution = self._live(run_id)
        ctx = execution.ctx
        runner = ctx.phase_runner
        if runner is None:
            raise SequencerError(f"run {run['id']}: no phase is running its steps now")
        phase, _, step_id = step.rpartition(":")
        if phase and phase != runner.id:
            raise SequencerError(f"run {run['id']}: phase '{phase}' is not the one running now ('{runner.id}')")
        step_id = step_id.split("[")[0]
        key = f"{runner.id}:{step_id}"
        if action == "next":
            if not runner.resume(step_id):
                raise SequencerError(f"step {key} is not paused")
            ctx.intervene("next", key, by, reason)
        elif action == "run_again":
            ids = await runner.rewind(step_id)
            ctx.intervene("run_again", key, by, reason, steps=ids)
        elif action == "continue":
            if not reason.strip():
                raise SequencerError("say why the run can go on past this step (reason)")
            await runner.force(step_id, reason.strip())
            ctx.intervene("continue", key, by, reason.strip())
        else:
            raise SequencerError(f"no step action '{action}': next, run_again or continue")
        return self.store.get_run(run["id"])

    async def redo_manual(self, run_id: str, step: str, target: str, by: str = "", note: str = "") -> dict:
        """The answer 'redo from <step>' to a manual operation: run that earlier step (one its 'redo_from' lists)
        and every step after it again, up to the operation, which is asked again."""
        run, execution = self._live(run_id)
        ctx = execution.ctx
        keys = [k for k in ctx.manual_waits if k == step] or [k for k in ctx.manual_waits if k.startswith(step)]
        if len(keys) != 1:
            raise SequencerError(f"run {run['id']}: no single manual operation '{step}' waiting")
        record, runner = ctx.records[keys[0]], ctx.phase_runner
        allowed = record.manual.get("redo_from") or []
        if target not in allowed:
            raise SequencerError(f"'{target}' is not a step this operation can be redone from"
                                 + (f" ({', '.join(allowed)})" if allowed else ": it lists none (redo_from)"))
        if runner is None or runner.id != record.phase:
            raise SequencerError(f"phase '{record.phase}' is not running its steps now")
        namespace = record.id.rpartition(".")[0]
        flat_id = target if any(fs.id == target for fs in runner.flat.steps) else f"{namespace}.{target}"
        if record.id not in runner.dependants(flat_id):
            raise SequencerError(f"step '{target}' does not come before '{record.id}': it cannot be redone from there")
        record.manual.update(outcome="redo", redo_from=allowed, note=note.strip(), by=by, at=now())
        ids = await runner.rewind(flat_id)
        ctx.intervene("redo_from", f"{record.phase}:{record.id}", by, note.strip(), target=f"{record.phase}:{flat_id}",
                      steps=ids)
        return self.store.get_run(run["id"])

    def require_run(self, run_id: str) -> dict:
        run = self.store.get_run(run_id)
        if run is None:
            raise SequencerError(f"no run '{run_id}'")
        return run

    async def abort(self, run_id: str, mode: str) -> dict:
        """cancel: queued runs leave the queue, running ones stop gracefully then get killed; kill: no grace."""
        run = self.require_run(run_id)
        if run["state"] in QUEUED_STATES and run["id"] not in self.executions:
            self.finish_without_running(run["id"], "cancelled while queued" if mode == "cancel" else "killed while queued",
                                        state="cancelled")
            return self.store.get_run(run["id"])
        execution = self.executions.get(run["id"])
        if execution is None:
            if run["state"] in DONE_STATES:
                raise SequencerError(f"run {run['id']} is already {run['state']}")
            ours = run["local"] == self.local and (not run["local"] or run["owner"] == OWNER)
            if ours or (run["local"] and not owner_alive(run["owner"])) or (mode == "kill" and run.get("abort") == "kill"):
                # nothing runs it any more (its execution was lost), or killed twice: ended here, locks released
                why = "its execution was lost" if ours else ("its tsq run --local process ended" if run["local"]
                                                             else "killed again while nothing answered")
                log.warning(f"run {run['id']}: {mode} of a {run['state']} run that nothing runs ({why}): ended")
                self.finish_without_running(run["id"], f"{'killed' if mode == 'kill' else 'cancelled'} ({why})")
                self.wake()
                return self.store.get_run(run["id"])
            self.store.update_run(run["id"], abort=mode)          # a run of another process (tsq run --local)
            return self.store.get_run(run["id"])
        await execution.abort(mode)
        return self.store.get_run(run["id"])

    def _resource(self, name: str) -> tuple[str, str]:
        if name in self.lab.inventory.stages:
            return "stage", name
        if name in self.lab.inventory.components:
            return "component", name
        raise SequencerError(f"no stage or component '{name}' in the lab")

    def set_flag(self, name: str, flag: str, value: bool, note: str = "") -> dict:
        kind, rid = self._resource(name)
        self.store.set_flag(kind, rid, flag, value, note)
        self.notify("resource", {"kind": kind, "id": rid, flag: value, "note": note})
        self.wake()
        return {"kind": kind, "id": rid, flag: value}

    def release(self, name: str) -> dict:
        """Release an operator hold, and any run lock on the resource (audited manual escape hatch)."""
        kind, rid = self._resource(name)
        self.store.set_flag(kind, rid, "hold", False)
        runs = self.store.force_release(kind, rid)
        if kind == "stage":
            for comp in self.lab.inventory.stages[rid].components:
                runs += self.store.force_release("component", comp)
        self.notify("release", {"kind": kind, "id": rid, "runs": sorted(set(runs)), "audit": "manual release"})
        self.wake()
        return {"kind": kind, "id": rid, "released_from": sorted(set(runs))}

    async def selftest(self, name: str | None = None) -> list[dict]:
        """The platform self-test on demand, for one stage, one component or the whole lab."""
        inv = self.lab.inventory
        if name is None:
            targets = list(inv.components)
        else:
            kind, rid = self._resource(name)
            targets = inv.stages[rid].components if kind == "stage" else [rid]
        results = await asyncio.gather(*[self._selftest_one(c) for c in targets])
        self.notify("selftest", {"target": name or "lab", "ok": all(r["ok"] for r in results)})
        return list(results)

    # ── bypassing a self-test check for a while (failed, or passing now but failing once in a while) ──
    MAX_BYPASS_HOURS = 72
    NOT_BYPASSABLE = ("login", "status")              # nothing else can run / the probe keeps it broken anyway

    def bypasses(self, comp_id: str) -> dict:
        """The self-test checks of a component bypassed now (check id -> {until, by, reason, at}); expired ones go."""
        stored = (self.store.resources("component").get(("component", comp_id)) or {}).get("bypass") or {}
        active = {cid: b for cid, b in stored.items() if b.get("until", "") > now()}
        if active != stored:
            self.store.set_bypass(comp_id, active)
        return active

    async def bypass_check(self, comp_id: str, check: str, hours: float | None, reason: str = "", by: str = "") -> dict:
        """Bypass a self-test check of a component for some hours (None or 0: end its bypass), then test it again:
        while bypassed, the check failing does not make the component broken, and every run whose self-test sees
        it fail is not conform, its results saying why. The check may pass now (one that fails once in a while):
        runs that see it pass stay conform. Returns the self-test."""
        if comp_id not in self.lab.inventory.components:
            raise SequencerError(f"no component '{comp_id}'")
        comp = self.lab.inventory.components[comp_id]
        stage = self.lab.inventory.stages[comp.stages[0]] if comp.stages else None
        specs = {c["id"]: c for c in self.lab.resolve(comp, stage).selftest}
        bypass = self.bypasses(comp_id)
        if hours:
            if check not in specs:
                raise SequencerError(f"{comp_id} has no self-test check '{check}' ({', '.join(specs) or 'none'})")
            if check in self.NOT_BYPASSABLE or specs[check].get("builtin") in self.NOT_BYPASSABLE:
                raise SequencerError(f"check '{check}' cannot be bypassed: "
                                     + ("nothing else runs without a login" if "login" in (check, specs[check].get("builtin"))
                                        else "the status probe keeps the component broken anyway"))
            if not 0 < hours <= self.MAX_BYPASS_HOURS:
                raise SequencerError(f"a bypass lasts more than 0 and at most {self.MAX_BYPASS_HOURS} hours, not {hours}")
            if not reason.strip():
                raise SequencerError("say why the check is bypassed (reason): the results of the runs show it")
            until = datetime.fromtimestamp(time.time() + hours * 3600, timezone.utc).replace(microsecond=0).isoformat()
            bypass[check] = {"until": until, "by": by.strip(), "reason": reason.strip(), "at": now()}
            log.warning(f"{comp_id}: self-test check '{check}' bypassed until {until} by {by or '?'}: {reason}")
        elif bypass.pop(check, None) is not None:
            log.info(f"{comp_id}: self-test check '{check}' no longer bypassed")
        self.store.set_bypass(comp_id, bypass)
        self.notify("resource", {"kind": "component", "id": comp_id, "bypass": bypass})
        result = await self._selftest_one(comp_id)
        self.wake()
        return result

    async def _selftest_one(self, comp_id: str) -> dict:
        comp = self.lab.inventory.components[comp_id]
        stage = self.lab.inventory.stages[comp.stages[0]] if comp.stages else None
        resolved = self.lab.resolve(comp, stage)
        via = self.lab.via(comp, stage, resolved.status)     # a probe through another component: its checks too
        result = await selftest_component(comp, resolved, self.transport_for(via.id if via else comp_id), self.monitor,
                                          self.config.selftest.timeout, via, self.bypasses(comp_id))
        specs = {check["id"]: check for check in resolved.selftest}
        for check in result["checks"]:                  # what each check tested, for the Lab page
            if check["id"] in specs:
                check["spec"] = specs[check["id"]]
        self.monitor.selftests[comp_id] = result
        failed = [c for c in result["checks"] if not c["ok"] and not c.get("skipped")]
        if not result["ok"]:
            # kept until a self-test passes: the probes that follow do not turn it back to idle (monitor.probe)
            detail = "; ".join(f"{c['id']}: {c['detail']}" if c["detail"] else c["id"] for c in failed) or "failed"
            self.store.set_selftest_failed(comp_id, {"at": result["at"], "detail": detail, "checks": result["checks"]})
            state = result["state"] or "broken"
            previous = self.store.set_state(comp_id, state, f"self-test failed: {detail}")
            self.notify("component", {"component": comp_id, "state": state, "previous": previous,
                                      "detail": f"self-test failed: {detail}"})
        elif (self.store.resources("component").get(("component", comp_id)) or {}).get("selftest_failed"):
            self.store.set_selftest_failed(comp_id, None)
            self.notify("selftest", {"target": comp_id, "ok": True})
            await self.monitor.probe(comp_id)               # back to its probed state now
        return result

    # ── commands run by hand, on a component in maintenance ─────────────
    MANUAL_KINDS = ("run", "http", "signal", "builtin kill")

    def _in_maintenance(self, comp_id: str) -> bool:
        resources = self.store.resources()
        comp = self.lab.inventory.components[comp_id]
        return any((resources.get(key) or {}).get("maintenance")
                   for key in [("component", comp_id), *[("stage", s) for s in comp.stages]])

    def _manual_keys(self, comp, stage, root: str, via=None, by_hand: dict | None = None,
                     defaults: dict | None = None) -> dict:
        """The keys of a command run by hand: those of the lab, the default values of the command's parameters
        (``params``, rendered with the keys of the lab), then the keys set by hand (dotted name -> value)."""
        keys = component_keys(comp, root, via, self.lab)
        keys["component"].update(name=comp.id, type=comp.role)
        if defaults:
            keys["params"] = _manual_defaults(defaults, keys)
        if by_hand:
            keys = deep_merge(keys, self._by_hand(by_hand)[0])
        return keys

    @staticmethod
    def _by_hand(values: dict | None) -> tuple[dict, dict]:
        """Keys set by hand, as nested keys and as dotted name -> value (text values read as YAML)."""
        flat = {}
        for name, value in (values or {}).items():
            name = str(name).strip()
            if not name or any(not part for part in name.split(".")):
                raise SequencerError(f"'{name}' is not a key name (name, or name.sub for a nested key)")
            flat[name] = parse_value(value)
        try:
            return expand_dotted_keys(flat), flat
        except TemplateError as e:
            raise SequencerError(f"keys set by hand: {e}") from e

    @staticmethod
    def _segments(template: str, keys: dict, where: str) -> list[dict]:
        """A command as it will run, in pieces: the literal text, and each ``{{ expression }}`` with its value
        (or why it cannot be rendered, and the keys it lacks: ``missing``), for the Lab page to show the key
        behind each value."""
        if "{%" in template:                            # control blocks: the whole, rendered at once
            try:
                return [{"text": str(render(template, keys, where)), "key": None}]
            except Exception as e:                      # TemplateError, or one of the expression (1 + 'a')
                return [{"text": template, "key": None, "error": str(e), "missing": undefined_keys(template, keys)}]
        segments = []
        for part in re.split(r"(\{\{.*?\}\})", template, flags=re.DOTALL):
            if not part:
                continue
            if part.startswith("{{"):
                try:
                    segments.append({"text": str(render(part, keys, where)), "key": part[2:-2].strip()})
                except Exception as e:                  # TemplateError, or one of the expression (1 + 'a')
                    segments.append({"text": part, "key": part[2:-2].strip(), "error": str(e).split(": ", 1)[-1],
                                     "missing": undefined_keys(part, keys)})
            else:
                segments.append({"text": part, "key": None})
        return segments

    MANUAL_ROOT_WAIT = 3.0          # seconds the Commands dialog waits for a component's remote root

    def _runs_on_itself(self, comp_id: str) -> bool:
        """Whether a command run by hand reaches the component itself: one of its ``run`` commands has no
        ``via``. Its ``http`` commands are sent from the sequencer host or their ``via``, and ``signal`` and
        ``kill`` reach the processes started by hand where its ``run`` commands started them."""
        comp = self.lab.inventory.components[comp_id]
        stage = self.lab.inventory.stages[comp.stages[0]] if comp.stages else None
        return any(isinstance(spec, dict) and "run" in spec and not spec.get("via")
                   for spec in self.lab.resolve(comp, stage).commands.values())

    async def _manual_root(self, comp_id: str) -> tuple[str, str | None]:
        """The remote root of a component for the commands shown by hand, and a note when it is the root as
        configured because the component does not answer (yet).

        Resolving it can mean an ssh login (a root under ``~``), which can take up to its connect timeout on a
        component that is down, as one in maintenance often is: the dialog waits for it MANUAL_ROOT_WAIT
        seconds at most. The lookup goes on meanwhile (it is not cancelled), and the next call (a key set by
        hand) waits for that same lookup instead of starting a new one.

        A component whose ``run`` commands all go through another component (``via``) is not reached itself
        by what is run by hand: its root is then the one configured, with no lookup and no note."""
        transport = self.transport_for(comp_id)
        if not self._runs_on_itself(comp_id):
            return transport._root, None
        known = self._root_lookups.get(comp_id)
        failed = known is not None and known[1].done() and (known[1].cancelled() or known[1].exception() is not None)
        if known is None or known[0] is not transport or failed:      # none yet, lab reloaded, or it failed: again
            known = (transport, asyncio.ensure_future(transport.resolve_root()))
            self._root_lookups[comp_id] = known
        task = known[1]
        try:
            return await asyncio.wait_for(asyncio.shield(task), self.MANUAL_ROOT_WAIT), None
        except asyncio.TimeoutError:
            return transport._root, (f"{transport.host} does not answer yet: its commands are shown with its remote "
                                     f"root as configured ({transport._root})")
        except Exception as e:
            return transport._root, (f"cannot reach {transport.host} ({e}): its commands are shown with its remote "
                                     f"root as configured ({transport._root})")

    def _step_keys(self, datapack, binding: Binding, run: dict | None, flat, fs, logical: str | None,
                   comp=None, stage=None) -> tuple[dict, bool]:
        """The keys a step of a run sees, before it runs, for one of its slots (``logical``, None for none), and
        whether they are those of the run executing now. Executing (its slots bound): the keys it runs with,
        their remote roots resolved. Not yet: as near as the run's records give them, the slots' remote roots as
        configured (``comp``, ``stage``: the component that would take the slot, the run not bound yet)."""
        execution = self.executions.get(run["id"]) if run else None
        ctx = execution.ctx if execution is not None else None
        if ctx is not None and (logical is None or logical in ctx.bound):
            return ctx.keys(flat.phase.id, fs.params, ctx.bound.get(logical) if logical else None), True
        inv = self.lab.inventory
        run_id = (run or {}).get("id", "")

        def bound_slot(slot_id: str, concrete, where) -> BoundSlot:
            lc = datapack.needs.slots[slot_id]
            bound = BoundSlot(logical=lc, concrete=concrete, stage=where, stage_slot=lc.stage_slot or "",
                              resolved=self.lab.resolve(concrete, where), transport=self.transport_for(concrete.id),
                              root=str(self.transport_for(concrete.id)._root))
            if concrete.lock != "exclusive":
                bound.work = f"{bound.root}/.tsq/{run_id}"
            return bound
        slots: dict = {}
        for slot_id, comp_id in binding.slots.items():
            lc = datapack.needs.slots.get(slot_id)
            if lc is None or comp_id not in inv.components:
                continue
            where = inv.stages.get(binding.stage_slots.get(lc.stage_slot, "")) if lc.stage_slot else None
            slots[slot_id] = bound_slot(slot_id, inv.components[comp_id], where)
        if logical and logical not in slots and comp is not None and logical in datapack.needs.slots:
            slots[logical] = bound_slot(logical, comp, stage)
        slot = slots.get(logical) if logical else None
        keys = dict(datapack.context)
        keys.update({
            "run": {"id": run_id, "dir": str(datapack.dir), "priority": (run or {}).get("priority")},
            "phase": {"id": flat.phase.id},
            "slots": {s.id: s.keys() for s in slots.values()},
            "stage_slots": {r: {"id": r, "stage": s} for r, s in binding.stage_slots.items()},
            "params": fs.params or {},
        })
        keys.update(self.lab.lab_keys(slot.concrete if slot else None, slot.stage if slot else None))
        if slot is not None:
            keys["slot"] = slot.keys()
            keys["component"] = slot.component_keys()
            keys["remote_root"] = slot.root
        return keys, False

    def _slot_component(self, datapack, binding: Binding, logical: str) -> tuple[Any, Any, bool]:
        """(component, stage, bound) of a slot of a run: the component bound to it, else (the run not bound yet)
        the first one of the lab that could take it (None when none can)."""
        needs, inv = datapack.needs, self.lab.inventory
        lc = needs.slots.get(logical)
        if logical in binding.slots and binding.slots[logical] in inv.components:
            stage = None
            if lc is not None and lc.stage_slot and binding.stage_slots.get(lc.stage_slot) in inv.stages:
                stage = inv.stages[binding.stage_slots[lc.stage_slot]]
            return inv.components[binding.slots[logical]], stage, True
        if lc is not None and lc.stage_slot:             # the first stage of its type that has a component for it
            for candidate in inv.stages_of_type(needs.stage_slots.get(lc.stage_slot, "")):
                assigned = self.lab.stage_assignment(candidate, needs.in_stage_slot(lc.stage_slot)) or {}
                if lc.id in assigned:
                    return assigned[lc.id], candidate, False
        elif lc is not None:
            return next((c for c in inv.adhoc if self.lab.fits(c, lc.role, lc.tags)), None), None, False
        return None, None, False

    def step_command(self, datapack, binding: Binding, phase_id: str, step_id: str, run: dict | None = None) -> dict:
        """What a step of a run runs, before it runs: its own script (``run``, ``python``), or for a ``do:`` step
        the lab command of each slot it targets, on the component bound to the slot, else (the run not bound yet)
        on the first one of the lab that could take it (``bound`` false). Nothing runs.

        Each shell script and ``run`` command comes as written (``text``) and with its keys evaluated
        (``segments``: its text, with the key behind each value, or why a key cannot be evaluated yet), with the
        keys of the run executing now (``live``), else as near as the run's records give them (the remote roots
        as configured). A step's own script on several slots is evaluated for each (``slots``: slot -> segments)."""
        from testsuit.sequencer.cmdparams import PARAMS, command_params
        from testsuit.sequencer.model import phase_slots
        flat = next((f for f in datapack.phases if f.phase.id == phase_id), None)
        fs = next((x for x in ([*flat.steps, *flat.finally_] if flat else []) if x.id == step_id), None)
        if fs is None:
            raise SequencerError(f"no step '{phase_id}:{step_id}' in the run's pipeline")
        step = fs.step
        where = f"{phase_id}:{step_id}"
        out: dict = {"step": where, "action": step.action, "live": False}
        needs, inv = datapack.needs, self.lab.inventory
        held = phase_slots(flat.phase, needs)
        if step.slot:
            targets = [step.slot] if "{{" not in str(step.slot) else []
        elif step.for_each is None:
            targets = []
        elif step.for_each == "slots":
            targets = list(held)
        elif isinstance(step.for_each, str):
            targets = [c for c in held if needs.slots[c].role == step.for_each] if "{{" not in step.for_each else []
        else:
            targets = [str(c) for c in step.for_each]
        if step.run is not None:
            out["script"] = {"kind": "run", "text": str(step.run)}
            by_slot = {}
            for logical in targets or [None]:
                comp, stage, _ = self._slot_component(datapack, binding, logical) if logical else (None, None, False)
                keys, live = self._step_keys(datapack, binding, run, flat, fs, logical, comp, stage)
                out["live"] = out["live"] or live
                by_slot[logical or ""] = self._segments(str(step.run), keys, where)
            out["script"]["segments"] = next(iter(by_slot.values()))
            if len(by_slot) > 1:
                out["script"]["slots"] = by_slot
        if step.python:
            py = step.python
            out["script"] = ({"kind": "python", "text": str(py["code"])} if py.get("code")
                             else {"kind": "python script", "text": str(py.get("script", ""))})
        if not step.do:
            return out
        commands = []
        for logical in targets:
            entry: dict = {"slot": logical, "name": step.do, "component": None, "bound": False}
            comp, stage, entry["bound"] = self._slot_component(datapack, binding, logical)
            if comp is None:
                entry["problem"] = "no component of the lab can take this slot"
                commands.append(entry)
                continue
            resolved = self.lab.resolve(comp, stage)
            spec = resolved.commands.get(step.do)
            entry.update(component=comp.id, source=resolved.command_sources.get(step.do, "") if spec is not None else "")
            if spec is None:
                entry["problem"] = f"{comp.id} has no command '{step.do}'"
            else:
                spec = dict(without_comments(spec or {}))
                kind = ("run" if "run" in spec else "http" if "http" in spec else "signal" if "signal" in spec
                        else "builtin" if "builtin" in spec else "wait_for" if "wait_for" in spec
                        else "python" if "python" in spec else next(iter(k for k in spec if k != "params"), "?"))
                entry["kind"] = kind
                if kind == "run":
                    entry["text"] = str(spec["run"])
                    keys, live = self._step_keys(datapack, binding, run, flat, fs, logical, comp, stage)
                    out["live"] = out["live"] or live
                    try:                                # its parameters: its defaults, then the step's with:
                        keys = {**keys, PARAMS: command_params(f"step '{fs.id}'", step.do, step.with_ or {},
                                                               resolved.command_params.get(step.do, {}),
                                                               default_params(spec, step.do), keys)}
                    except SequencerError as e:
                        entry["params_problem"] = str(e)
                    if spec.get("via"):                 # on another component: the via key, as when it runs
                        try:
                            via = self.lab.find_via(comp, stage, str(spec["via"]), f"command '{step.do}' of {comp.id}")
                            keys = {**keys, "via": {"id": via.id, "host": via.host, "host_alias": via.host_alias,
                                                    "role": via.role, "label": via.label, "vars": via.vars}}
                        except SequencerError:
                            pass
                    entry["segments"] = self._segments(entry["text"], keys, f"{comp.id}.{step.do}")
                elif kind == "builtin":
                    entry["text"] = f"built-in {spec['builtin']}"
                else:
                    entry["text"] = yaml.safe_dump({k: v for k, v in spec.items() if k not in ("params",)},
                                                   sort_keys=False, allow_unicode=True).rstrip()
                for key in ("via", "timeout", "detach"):
                    if spec.get(key) is not None:
                        entry[key] = spec[key]
            commands.append(entry)
        out["commands"] = commands
        if step.with_:
            out["with"] = step.with_
        return out

    async def manual_commands(self, comp_id: str, keys: dict | None = None, only: str | None = None) -> dict:
        """The commands of a component (as the lab resolves them), whether each can be run by hand, and each
        run or http command as it would run (``segments``: its text, with the key behind each value).

        keys: keys set by hand (dotted name -> value), over the keys of the lab. ``keys`` of the answer says
        what each does (it sets a key the lab does not define, or overrides one), ``missing`` the keys the
        commands read that are still undefined.

        only: that command alone (to run it). Its component is then looked up (its remote root) only when the
        command runs on it: one through another component never reaches it, whose host may not even be an
        address (a name given to a tool)."""
        by_hand = keys
        nested, flat = self._by_hand(by_hand)
        comp = self.lab.inventory.components[comp_id]
        stage = self.lab.inventory.stages[comp.stages[0]] if comp.stages else None
        resolved = self.lab.resolve(comp, stage)

        scope = ({only: resolved.commands[only]} if only in resolved.commands else resolved.commands)
        if only is None or any(isinstance(spec, dict) and "run" in spec and not spec.get("via")
                               for spec in scope.values()):
            root, root_note = await self._manual_root(comp_id)
        else:
            root, root_note = str(self.transport_for(comp_id)._root), None
        base_keys: dict = {}

        configured = str(self.transport_for(comp_id)._root)

        def lab_keys_for(via, on_itself: bool = True) -> dict:
            """The keys of the lab for a command (through via or not), computed once per via. One that does not run
            on the component (through via, an http request) has its remote root as configured, as when it runs."""
            key = (via.id if via is not None else None, on_itself)
            if key not in base_keys:
                base_keys[key] = self._manual_keys(comp, stage, root if on_itself else configured, via)
            return base_keys[key]                       # never changed: deep_merge makes new dicts
        commands = []
        for name, spec in sorted(scope.items()):
            spec = dict(spec or {})
            kind = ("run" if "run" in spec else "http" if "http" in spec else "signal" if "signal" in spec
                    else f"builtin {spec['builtin']}" if "builtin" in spec else next(iter(k for k in spec if k != "params"), "?"))
            entry = {"name": name, "kind": kind, "spec": spec, "manual": kind in self.MANUAL_KINDS,
                     "source": resolved.command_sources.get(name, ""),     # where it is defined: "class M", "host H"...
                     "params": [{"name": p, "description": d, "default": default_params(spec, name).get(p)}
                                for p, d in resolved.command_params.get(name, {}).items()]}
            if kind in ("run", "http"):
                via = None
                if spec.get("via"):
                    try:
                        via = self.lab.find_via(comp, stage, str(spec["via"]), f"command '{name}' of {comp_id}")
                    except SequencerError as e:
                        entry["via_error"] = str(e)
                if via is not None:                     # shown with the command: it does not run on the component
                    entry["via"] = {"id": via.id, "host": via.host, "host_alias": via.host_alias, "label": via.label}
                if kind == "run":
                    template = str(spec["run"])
                else:                                   # the request line: method and URL
                    http = spec["http"] if isinstance(spec["http"], dict) else {"url": spec["http"]}
                    method = str(http.get("method") or "GET")
                    template = f"{method if '{{' in method else method.upper()} {http.get('url', '')}"
                seen = lab_keys_for(via, kind == "run" and not spec.get("via"))
                defaults = default_params(spec, name)
                if defaults:                            # its parameters' default values, as params.*
                    seen = {**seen, "params": _manual_defaults(defaults, seen)}
                # the keys of the lab this command sees (those of its via included), before any set by hand
                entry["set_by_hand"] = keys_set_by_hand(seen, flat)
                entry["segments"] = self._segments(template, deep_merge(seen, nested) if nested else seen,
                                                   f"{comp_id}.{name}")
            commands.append(entry)
        lab_keys = lab_keys_for(None)
        missing = sorted({m for c in commands for seg in c.get("segments") or [] for m in seg.get("missing") or []})
        return {"component": comp_id, "maintenance": self._in_maintenance(comp_id), "root_note": root_note,
                "held_by": [r for r, _ in self.store.holders().get(("component", comp_id), [])],
                "keys": keys_set_by_hand(lab_keys, flat), "missing": missing,
                "commands": commands}

    async def manual_command(self, comp_id: str, name: str, timeout: float | None = None,
                             keys: dict | None = None, token: str | None = None) -> dict:
        """Run one command of a component by hand (README section 7.7): only in maintenance, and not while a run
        holds it. A ``run`` command runs with the keys of the lab (no datapack: no params, no slot), and with
        the keys set by hand (``keys``: dotted name -> value), which can add a key or override one of the lab:
        both are in the answer (``keys``) and in the ``manual_command`` event kept for audit;
        a detached one is started with its pid file under ``<root>/.tsq/manual/<component>/``, where ``signal``
        commands and the built-in ``kill`` find the processes started by hand.

        A ``run`` command is traced (each line it runs written to its output before what it prints), and its
        output is sent as it comes, in ``manual_output`` events (``token``: the caller's, to tell its run from
        others)."""
        by_hand = keys
        info = await self.manual_commands(comp_id, by_hand, only=name)
        if not info["maintenance"]:
            raise SequencerError(f"component '{comp_id}' is not in maintenance: put it (or its stage) in maintenance "
                                 "to run its commands by hand")
        if info["held_by"]:
            raise SequencerError(f"component '{comp_id}' is held by run(s) {', '.join(info['held_by'])}")
        command = next((c for c in info["commands"] if c["name"] == name), None)
        if command is None:
            raise SequencerError(f"component '{comp_id}' has no command '{name}' "
                                 f"(has: {', '.join(c['name'] for c in info['commands']) or 'none'})")
        if not command["manual"]:
            raise SequencerError(f"'{name}' is a {command['kind']} command: only run, http and signal commands, and "
                                 "the built-in kill, can be run by hand (deploy and collect need a datapack)")
        comp = self.lab.inventory.components[comp_id]
        stage = self.lab.inventory.stages[comp.stages[0]] if comp.stages else None
        spec = without_comments(command["spec"])     # its comments are notes for the people: never run
        transport = self.transport_for(comp_id)
        result: dict = {"component": comp_id, "command": name, "kind": command["kind"], "at": now()}
        vias = self.lab.command_vias(comp, stage)
        # a command that does not run on the component (through another one, or an http request) never reaches
        # it: its host may not even be an address the sequencer can reach (behind its via), or one at all (a name
        # given to a tool). Its remote root, for its keys, is then the one configured, with no ssh lookup and no
        # warning. signal and kill reach what was started through other components even when it does not
        # answer, and warn that what was started on it was not reached
        reached = True
        if command["kind"] == "http" or (command["kind"] == "run" and spec.get("via")):
            root = str(transport._root)
            reached = False
        elif command["kind"] != "run" and vias:
            root, unreached = await self._manual_root(comp_id)
            reached = unreached is None
            if unreached:                           # a warning, not an error: the command still runs
                result["warning"] = unreached
        else:
            try:
                root = await transport.resolve_root()
            except Exception as e:
                return {**result, "ok": False, "error": f"cannot reach {comp.host}: {e}"}
        manual_dir = f"{root}/.tsq/manual/{comp_id}"
        started = time.monotonic()
        if command["kind"] == "http":                  # a REST API call, from here or through its via
            from testsuit.sequencer import httpcall
            via = None
            if spec.get("via"):
                via = self.lab.find_via(comp, stage, str(spec["via"]), f"command '{name}' of {comp_id}")
            keys = self._manual_keys(comp, stage, root, via, by_hand, default_params(spec, name))
            request = httpcall.normalize(render(spec["http"], keys, f"{comp_id}.{name}"), f"command '{name}'")
            if request.get("timeout") is not None:     # the request's own timeout wins over the command's
                limit = httpcall.timeout_of(request)
            else:
                limit = timeout or (parse_duration(render(spec["timeout"], keys, f"{comp_id}.{name}"))
                                    if spec.get("timeout") is not None else httpcall.timeout_of(request))
            answer = await httpcall.request(request, self.transport_for(via.id) if via else None, limit)
            ok, why = httpcall.judge(request, answer)
            result.update(ok=ok, run=httpcall.describe(request), via=via.id if via else None,
                          on=via.host if via else "the sequencer host", exit=answer.status, output=answer.body,
                          error=answer.error or ("" if ok else why))
        elif command["kind"] != "run":                 # signal, kill: the processes started by hand
            sig = "KILL" if command["kind"] == "builtin kill" else str(spec["signal"])
            # on the component (when it answers), and on what its commands run through
            places = [(transport, manual_dir)] if reached and self._runs_on_itself(comp_id) else []
            for via in {v.id: v for v in vias.values()}.values():
                other = self.transport_for(via.id)
                places.append((other, f"{await other.resolve_root()}/.tsq/manual/{comp_id}"))
            alive = []
            for place, folder in places:
                alive += await place.alive_in(folder)
                await place.signal_dir(folder, sig)
            result.update(ok=True, run=f"kill -{sig} on the processes started by hand",
                          output="\n".join(alive) or "no process started by hand is running")
        else:
            via = None
            if spec.get("via"):
                via = self.lab.find_via(comp, stage, str(spec["via"]), f"command '{name}' of {comp_id}")
                transport = self.transport_for(via.id)
                manual_dir = f"{await transport.resolve_root()}/.tsq/manual/{comp_id}"
            keys = self._manual_keys(comp, stage, root, via, by_hand, default_params(spec, name))
            text = str(render(spec["run"], keys, f"{comp_id}.{name}"))
            env = {str(k): str(v) for k, v in (render(spec.get("env") or {}, keys, f"{comp_id}.{name}") or {}).items()}
            if timeout is None and spec.get("timeout") is not None:
                timeout = parse_duration(render(spec["timeout"], keys, f"{comp_id}.{name}"))
            await transport.shell(f"mkdir -p {shlex.quote(manual_dir)}", timeout=15)
            pidfile = f"{manual_dir}/{name}.pid"

            def live(data: bytes) -> None:              # its output as it comes, for the Commands dialog
                self.notify("manual_output", {"component": comp_id, "command": name, "token": token,
                                              "text": data.decode("utf-8", "replace")})
            script = strict(traced(text))
            result.update(run=text, via=via.id if via else None, on=via.host if via else comp.host)
            if spec.get("detach"):
                process = await transport.start(script, env=env, log=live, pidfile=pidfile)
                try:
                    done = await process.wait(2.0)
                    result.update(ok=done.exit_status == 0, exit=done.exit_status, output=done.output, error=done.error)
                except asyncio.TimeoutError:
                    result.update(ok=True, detached=True, output=process.text(),
                                  detail="started, still running (stop it with a signal command or kill)")
            else:
                done = await transport.run(script, env=env, timeout=timeout or 300, log=live, pidfile=pidfile)
                result.update(ok=done.exit_status == 0, exit=done.exit_status, output=done.output, error=done.error)
        result["duration"] = round(time.monotonic() - started, 3)
        used = command.get("set_by_hand") or [] if command["kind"] in ("run", "http") else []
        overridden = [k["key"] for k in used if k["overrides"]]
        audit = "run by hand, in maintenance"
        if used:
            result["keys"] = used
            audit += (f", with {len(used)} key(s) set by hand"
                      + (f" ({len(overridden)} overriding the lab: {', '.join(overridden)})" if overridden else ""))
        self.notify("manual_command", {"component": comp_id, "command": name, "ok": result["ok"], "audit": audit,
                                       **({"keys": used} if used else {})})
        log.info("manual command %s of %s: %s%s", name, comp_id, "ok" if result["ok"] else "failed",
                 "".join(f"; {k['key']}={k['value']!r} set by hand" + (f" (overrides {k['was']!r})" if k["overrides"] else "")
                         for k in used))
        return result

    # ── restart recovery and housekeeping ───────────────────────────────
    async def recover(self, background: bool = False) -> None:
        """Runs found active at startup: back to the queue if not started, else killed, finally run, locks released.
        background (tsqd): returns before their finally steps end, so that the daemon serves meanwhile."""
        started = []
        for run in self.store.runs(ACTIVE_STATES + ("queued",), limit=10000):
            if run["local"] and (run["owner"] == OWNER or owner_alive(run["owner"])):
                continue                                     # a tsq run --local still running
            if not run["local"] and self.local:
                continue                                     # the daemon's runs are the daemon's to recover
            if run["state"] in QUEUED_STATES:
                if run["local"]:                             # nobody else runs a local run
                    self.finish_without_running(run["id"], "its tsq run --local process ended", state="cancelled")
                elif run["state"] == "waiting_resources":
                    self.store.update_run(run["id"], state="queued")
                continue
            log.warning(f"run {run['id']} was {run['state']} when the sequencer stopped: killing it")
            try:
                datapack = load_datapack(Path(run["dir"]), run.get("routing"))
                binding = Binding.from_dict(run["binding"])
                execution = RunExecution(self, run["id"], datapack, binding)
            except Exception as e:
                log.exception(f"recovery of run {run['id']}")
                self.finish_without_running(run["id"], f"sequencer restarted; recovery failed: {e}")
                continue
            # in the background: the daemon serves (UI, API) while finally steps run, and a Kill can end it
            self.executions[run["id"]] = execution
            execution.task = asyncio.ensure_future(execution.recover(run.get("phase") or ""))
            started.append(execution.task)
        if not background:
            await asyncio.gather(*started, return_exceptions=True)

    def cleanup(self) -> None:
        """Remove run folders past storage.retention.runs (the results zips stay): from the end of the run, or
        from when the folder was unpacked again from its results zip (restore_run_folder)."""
        keep = self.config.storage.retention.runs
        if keep is None:
            return
        limit = time.time() - keep
        for run in self.store.runs(DONE_STATES, limit=10000):
            if run.get("ended_at") and datetime.fromisoformat(run["ended_at"]).timestamp() < limit:
                folder = Path(run["dir"]).parent
                if folder.is_dir() and folder.parent == self.config.storage_path("runs"):
                    restored = folder / RESTORED
                    if restored.is_file() and restored.stat().st_mtime >= limit:
                        continue
                    shutil.rmtree(folder, ignore_errors=True)

    def restore_run_folder(self, run: dict) -> bool:
        """The folder of an ended run, unpacked again from its results zip once retention removed it (the Files
        tab opened on it): kept another storage.retention.runs from now. False when there is no zip to unpack,
        or not enough free space (storage.min_free_space): its files are then read from the zip."""
        folder = Path(run["dir"])
        if folder.is_dir():
            return True
        zip_path = Path(run["results"]) if run.get("results") else None
        if run.get("state") not in DONE_STATES or zip_path is None or not zip_path.is_file():
            return False
        if folder.parent.parent != self.config.storage_path("runs"):
            return False
        with self._restore_lock:
            if folder.is_dir():
                return True
            try:
                unpack_results(zip_path, folder, self.config.storage.min_free_space)
            except OSError as e:
                log.warning(f"run {run['id']}: its folder not unpacked from {zip_path.name}: {e}")
                return False
        log.info(f"run {run['id']}: its folder unpacked again from {zip_path.name}")
        return True

    async def close(self) -> None:
        logging.getLogger("testsuit").removeHandler(self.run_log)
        for _, lookup in self._root_lookups.values():
            lookup.cancel()
        for transport in self._transports.values():
            await transport.close()
        self.store.close()


def _later(iso: str, seconds: float) -> str:
    """An ISO time, some seconds later."""
    return datetime.fromtimestamp(datetime.fromisoformat(iso).timestamp() + seconds, timezone.utc).isoformat(timespec="seconds")


class RunExecution:
    """One activation of a datapack: self-test, phases, results."""

    def __init__(self, seq: Sequencer, run_id: str, datapack: Datapack, binding: Binding):
        self.seq, self.run_id, self.datapack, self.binding = seq, run_id, datapack, binding
        self.store = seq.store
        self.task: asyncio.Task | None = None
        self.ctx: RunContext | None = None
        self.selftests: list[dict] = []
        self.versions: dict[str, dict] = {}
        self.phase_verdicts: dict[str, str] = {}
        self.reason = ""
        self.abort_mode: str | None = None
        # a later phase that cannot start yet: why, since when, when it is checked again (GET /runs/<id>, the UI)
        self.wait: dict | None = None
        self.retry = asyncio.Event()                 # set by retry_now: check again at once
        self._asked = False                          # the last wait ended with retry_now
        self._stopping: asyncio.Task | None = None   # the stop and kill commands of an abort

    # ── helpers ─────────────────────────────────────────────────────────
    def set_state(self, state: str, **fields: Any) -> None:
        self.store.update_run(self.run_id, state=state, **fields)
        self.seq.notify("run", {"run": self.run_id, "state": state, **{k: v for k, v in fields.items() if k != "steps"}})

    async def bind_slots(self, ids: list[str] | None = None) -> None:
        inv = self.seq.lab.inventory
        stage_slot_of = {c.id: c.stage_slot for c in self.datapack.needs.slots.values()}
        for logical, concrete_id in self.binding.slots.items():
            if ids is not None and logical not in ids:
                continue
            if logical in self.ctx.bound and self.ctx.bound[logical].concrete.id == concrete_id:
                continue
            lc = self.datapack.needs.slots[logical]
            concrete = inv.components[concrete_id]
            stage_slot = stage_slot_of.get(logical) or ""
            stage = inv.stages[self.binding.stage_slots[stage_slot]] if stage_slot else None
            resolved = self.seq.lab.resolve(concrete, stage)
            transport = self.seq.transport_for(concrete_id)
            bound = BoundSlot(logical=lc, concrete=concrete, stage=stage, stage_slot=stage_slot,
                                   resolved=resolved, transport=transport)
            for via in self.seq.lab.command_vias(concrete, stage, resolved).values():
                if via.id not in bound.vias:           # commands run through it: where their pid files go
                    via_transport = self.seq.transport_for(via.id)
                    bound.vias[via.id] = (via, via_transport, await via_transport.resolve_root())
            try:
                bound.root = await transport.resolve_root()
            except Exception:
                if not bound.vias:
                    raise
                bound.root = str(transport._root)    # reached through another component only: not needed
            if concrete.lock != "exclusive":
                # Several runs may hold it at once: each gets its own input/output folders.
                bound.work = f"{bound.root}/.tsq/{self.run_id}"
            self.ctx.bound[logical] = bound
        self.ctx.stage_slot_binding = dict(self.binding.stage_slots)
        self.seq.monitor.active |= {b.concrete.id for b in self.ctx.bound.values()}

    def make_context(self) -> RunContext:
        run = self.store.get_run(self.run_id)

        async def state_of(concrete: str) -> str:
            return await self.seq.monitor.probe(concrete)

        def notify(kind: str, data: dict) -> None:
            self.seq.notify(kind, data)
            if kind == "step":                         # live steps for other processes (tsq show on a --local run)
                self.snapshot_steps()
            elif kind == "intervention":               # an operator action: kept with the run (SPEC section 9.7)
                self.record_intervention(data)
            elif kind == "pause":
                self.save_control()
            elif kind == "nonconform":                 # an input modified on its target (SPEC section 9.3)
                self.add_nonconform(data["reason"])
                self.save_inputs()

        control = run.get("control") or {}
        ctx = RunContext(run_id=self.run_id, bag=self.datapack.dir, datapack=self.datapack, bound={},
                          stage_slot_binding={}, priority=run["priority"], notify=notify, state_of=state_of,
                          expect_state=lambda concrete, state: self.store.set_expected(concrete, state),
                          on_state_mismatch=self.datapack.pipeline.on_state_mismatch,
                          max_output=self.seq.config.storage.max_run_output, lab=self.seq.lab)
        # a pipeline that writes breakpoints pauses at them unless an operator turned the step mode off
        written = any(fs.step.breakpoint in ("always", "on_error") for flat in self.datapack.phases for fs in flat.steps)
        ctx.step_mode = {"mode": control.get("mode") or ("breakpoints" if written else "off"),
                         "breakpoints": list(control.get("breakpoints") or []), "cleared": list(control.get("cleared") or [])}
        ctx.breakpoint_timeout = self.seq.config.breakpoints.timeout
        return ctx

    def save_control(self) -> None:
        """The step-by-step mode of the run and the steps paused now, for every process and the runs list."""
        if self.ctx is None:
            return
        paused = [{"step": k, "verdict": p["verdict"], "since": p["since"], **({"until": p["until"]} if p.get("until") else {})}
                  for k, p in self.ctx.pauses.items()]
        self.store.update_run(self.run_id, control={**self.ctx.step_mode, "paused": paused,
                                                    **({"timed_out": self.ctx.timed_out} if self.ctx.timed_out else {})})

    def add_nonconform(self, why: str) -> None:
        known = list(self.store.get_run(self.run_id)["nonconform"] or [])
        if why not in known:
            self.store.update_run(self.run_id, conform=False, nonconform=[*known, why])

    def inputs_summary(self) -> dict:
        """The run's ``inputs`` (SPEC section 9.3): whether the inputs of every slot checked at a collect were found
        unchanged on their target (None: none checked), and each file modified, added or removed there."""
        checks = self.ctx.input_checks if self.ctx is not None else {}
        checked = sorted(slot for slot, c in checks.items() if c.get("checked"))
        modified = [{"slot": slot, "path": e["path"], "state": e["state"], "size": e["size"], "sha256": e["sha256"],
                     "collected_size": e["collected_size"], "collected_sha256": e["collected_sha256"],
                     "collected_path": f"{c['modified_dir']}/{e['path']}" if e["state"] != "removed" else None}
                    for slot in checked for c in [checks[slot]] for e in c["list"] if e["state"] != "unchanged"]
        return {"conform": (not modified) if checked else None, "checked": checked, "modified": modified}

    def save_inputs(self) -> None:
        self.store.update_run(self.run_id, inputs=self.inputs_summary())

    def record_intervention(self, entry: dict) -> None:
        run = self.store.get_run(self.run_id)
        fields: dict = {"interventions": self.ctx.interventions}
        if entry.get("action") == "continue":            # a step's own check overridden: the run is not conform
            why = (f"step {entry['step']} continued anyway by an operator"
                   + (f" ({entry['by']})" if entry.get("by") else "") + f": {entry.get('reason')}")
            known = list(run["nonconform"] or [])
            if why not in known:
                fields.update(conform=False, nonconform=[*known, why])
        if entry.get("action") == "bypass":              # a manual check bypassed, said to make the run non-conform
            why = (f"check '{entry.get('check')}' of manual step {entry['step']} bypassed"
                   + (f" by {entry['by']}" if entry.get("by") else "") + f": {entry.get('reason')}")
            known = list((fields.get("nonconform") or run["nonconform"]) or [])
            if why not in known:
                fields.update(conform=False, nonconform=[*known, why])
        self.store.update_run(self.run_id, **fields)
        log.warning(f"run {self.run_id}: operator {entry.get('action')} on {entry.get('step')}"
                    + (f" by {entry['by']}" if entry.get("by") else "") + (f": {entry['reason']}" if entry.get("reason") else ""))

    def snapshot_steps(self) -> None:
        if self.ctx is not None:
            self.store.update_run(self.run_id, steps=[r.as_dict() for r in self.ctx.records.values()])

    # ── lifecycle ───────────────────────────────────────────────────────
    async def run(self) -> None:
        verdict = ERROR
        watcher = asyncio.ensure_future(self.watch_abort())
        try:
            verdict = await self._run()
        except asyncio.CancelledError:
            self.reason = self.reason or "sequencer stopped"
            raise
        except Exception as e:
            log.exception(f"run {self.run_id}")
            self.reason = f"internal error: {type(e).__name__}: {e}"
            verdict = ERROR
        finally:
            watcher.cancel()
            if self.store.get_run(self.run_id)["state"] not in ("queued",):
                await asyncio.shield(self.finish(verdict))

    async def _run(self) -> str:
        cfg = self.seq.config
        self.ctx = self.make_context()
        await self.bind_slots()

        free = shutil.disk_usage(cfg.storage_path("runs")).free
        if free < cfg.storage.min_free_space:
            self.reason = f"only {free} bytes free in the run storage, storage.min_free_space is {cfg.storage.min_free_space}"
            return ERROR

        if cfg.selftest.before_each_run:
            self.set_state("selftest")
            if not await self.selftest(list(self.ctx.bound)):
                run = self.store.get_run(self.run_id)
                attempts = (run["attempts"] or 0) + 1
                if attempts >= cfg.selftest.max_attempts:
                    self.reason = f"platform self-test failed {attempts} time(s)"
                    return ERROR
                self.store.release(self.run_id)
                self.store.update_run(self.run_id, state="queued", attempts=attempts, binding=None,
                                      waiting_for="self-test failed, requeued")
                self.seq.notify("run", {"run": self.run_id, "state": "queued", "reason": "self-test failed"})
                self.seq.executions.pop(self.run_id, None)
                self.seq.wake()
                return "requeued"

        await self.read_versions(list(self.ctx.bound))
        self.set_state("running")
        return await self.run_phases()

    async def selftest(self, logical_ids: list[str]) -> bool:
        concrete = sorted({self.ctx.bound[l].concrete.id for l in logical_ids if l in self.ctx.bound})
        # every component of a locked stage is checked, used by the datapack or not
        for stage_id in self.binding.stage_slots.values():
            concrete += [c for c in self.seq.lab.inventory.stages[stage_id].components
                         if c not in concrete and c not in self.binding.left_out]
        return not await self.selftest_components(concrete)

    async def selftest_components(self, concrete: list[str]) -> list[str]:
        """Self-test these lab components; return what failed, one line each (empty: all passed)."""
        results = await asyncio.gather(*[self.seq._selftest_one(c) for c in concrete])
        self.selftests += results
        dump_yaml(self.datapack.dir / "selftest.yml", {"attempts": self.selftests})
        # a check that failed but is bypassed: the run goes on, and is not conform
        bypassed = [f"self-test check '{c['id']}' of {r['component']} failed ({c['detail']}) but was bypassed until "
                    f"{c['bypassed'].get('until')} by {c['bypassed'].get('by') or '?'}: {c['bypassed'].get('reason')}"
                    for r in results for c in r["checks"] if c.get("bypassed") and not c["ok"]]
        if bypassed:
            known = list(self.store.get_run(self.run_id)["nonconform"] or [])
            known += [b for b in bypassed if b not in known]
            self.store.update_run(self.run_id, conform=False, nonconform=known)
            for b in bypassed:
                log.warning(f"run {self.run_id}: {b}")
        failed = []
        for r in results:
            if r["ok"]:
                continue
            bad = ", ".join(f"{c['id']}: {c['detail']}" for c in r["checks"] if not c["ok"] and not c.get("bypassed"))
            log.warning(f"run {self.run_id}: self-test of {r['component']} failed ({bad})")
            failed.append(f"{r['component']} ({bad})")
        return failed

    async def read_versions(self, logical_ids: list[str]) -> None:
        async def one(logical: str):
            bound = self.ctx.bound[logical]
            spec = bound.resolved.commands.get("version")
            if not spec or "run" not in spec:
                return
            keys = self.ctx.keys("", None, bound)
            try:
                keys["params"] = render(default_params(spec, "version"), keys)
                result = await bound.transport.run(strict(str(render(spec["run"], keys))), timeout=30)
                text = result.output.strip() if result.completed and result.exit_status == 0 else None
            except Exception:
                text = None
            self.versions[bound.concrete.id] = {"version": text, "slot": logical, "role": bound.concrete.role}
        await asyncio.gather(*[one(l) for l in logical_ids if l in self.ctx.bound])

    def run_baseline(self) -> dict:
        lab = self.seq.lab
        part = {"sequencer": {"version": next((t["version"] for t in tool_versions() if t["name"] == "testsuit"), None),
                              "tools": tool_versions()},
                "lab": {"repo": (lab.git or {}).get("repo"), "commit": (lab.git or {}).get("commit"),
                        "tag": (lab.git or {}).get("tag"), "clean": (lab.git or {}).get("clean"),
                        "path": (lab.git or {}).get("path"), "inventory": lab.inventory.file.name,
                        "warnings": lab.warnings},
                "binding": self.binding.as_dict(),
                "components": self.versions}
        try:                                           # the stages and components used, for the run report
            from testsuit.sequencer.reportparts import configuration_snapshot
            part["configuration"] = configuration_snapshot(lab, part["binding"])
        except Exception:
            log.exception(f"run {self.run_id}: the snapshot of its configuration")
        run = self.store.get_run(self.run_id) or {}
        if run.get("routing"):                         # the tags its campaign added to the slots' own
            part["routing"] = run["routing"]
        if run.get("campaign_run"):
            part["campaign_run"] = run["campaign_run"]
        return part

    async def run_phases(self) -> str:
        phases = {f.phase.id: f for f in self.datapack.phases}
        order = list(graphlib.TopologicalSorter({p.id: set(p.needs) for p in self.datapack.pipeline.phases}).static_order())
        timeout = parse_duration(self.datapack.pipeline.timeout)
        deadline = time.monotonic() + timeout if timeout else None
        for index, phase_id in enumerate(order):
            flat = phases[phase_id]
            if self.ctx.abort_mode:
                self.phase_verdicts[phase_id] = SKIPPED
                continue
            blocked = [n for n in flat.phase.needs if self.phase_verdicts.get(n) != SUCCEEDED]
            if blocked:
                self.phase_verdicts[phase_id] = SKIPPED
                self.seq.notify("phase", {"run": self.run_id, "phase": phase_id, "state": "skipped",
                                          "reason": f"needs {blocked} did not succeed"})
                continue
            if index and not await self.acquire(flat):
                self.phase_verdicts[phase_id] = ERROR
                break
            self.store.update_run(self.run_id, phase=phase_id)
            self.ctx.phase = phase_id
            self.copy_inputs(flat)
            remaining = None
            if deadline is not None:
                remaining = max(1.0, deadline - time.monotonic())
            phase_timeout = parse_duration(flat.phase.timeout)
            limit = min([t for t in (remaining, phase_timeout) if t] or [None]) if (remaining or phase_timeout) else None
            which = (f"its phase timeout ({duration_text(phase_timeout)})" if phase_timeout and limit == phase_timeout
                     else f"the pipeline timeout ({duration_text(timeout)})" if timeout else "")
            verdict = await PhaseRunner(self.ctx, flat).run(limit, which)
            self.phase_verdicts[phase_id] = verdict
            if self.ctx.end_reason and not self.reason:
                self.reason = self.ctx.end_reason
            self.snapshot_steps()
            self.release_after(order[index + 1:])
        verdicts = list(self.phase_verdicts.values())
        if self.ctx.abort_mode:
            self.reason = self.reason or ("killed" if self.ctx.abort_mode == "kill" else "cancelled")
            return ERROR
        return worst(verdicts)

    async def acquire(self, flat) -> bool:
        """Bind and lock what a later phase needs and the run does not hold yet."""
        held = Binding(stage_slots={s: c for s, c in self.binding.stage_slots.items() if s in flat.phase.stage_slots},
                       slots={l: c for l, c in self.binding.slots.items()
                              if self.datapack.needs.slots[l].stage_slot in flat.phase.stage_slots or l in flat.phase.slots},
                       left_out=list(self.binding.left_out))
        missing_stages = [s for s in flat.phase.stage_slots if s not in held.stage_slots]
        missing_comps = [c for c in flat.phase.slots if c not in held.slots]
        if not missing_stages and not missing_comps:
            # still locked? (released after an earlier phase if no phase in between needed it)
            locks = {(l["kind"], l["resource"]) for l in self.store.locks(self.run_id)}
            if all(r in locks for r in {(k, r) for k, r, _ in held.locks(self.seq.lab)}):
                return True
        since, failures, failed_components, asked = now(), 0, [], False
        shown, shown_cause = None, None
        max_attempts = self.seq.config.selftest.max_attempts
        try:
            while not self.ctx.abort_mode:
                if asked and failed_components:
                    # retried by hand after a failed self-test: test those components again (a pass makes them usable)
                    self.wait = {**(self.wait or {}), "cause": "selftest_running"}
                    again = await asyncio.gather(*[self.seq._selftest_one(c) for c in failed_components])
                    if any(not r["ok"] for r in again):
                        failures += 1
                        bad = [f"{r['component']} ({', '.join(c['id'] + ': ' + str(c['detail']) for c in r['checks'] if not c['ok'] and not c.get('bypassed'))})"
                               for r in again if not r["ok"]]
                        if failures >= max_attempts:
                            self.reason = (f"phase {flat.phase.id} could not start: self-test failed {failures} time(s) "
                                           f"({'; '.join(bad)})")
                            return False
                        self.wait = self._wait(flat, since, [f"self-test failed: {b}" for b in bad], "selftest",
                                               self.SELFTEST_RETRY, failures, max_attempts)
                        await self._pause(self.SELFTEST_RETRY)
                        asked = self._asked
                        continue
                    failed_components = []
                binding, reasons = find_binding(self.seq.lab, self.datapack.needs, [flat.phase], self.seq.availability(),
                                                self.run_id, fixed=held, testdef=self.datapack.testdef_id)
                cause, delay = "resources", self.RESOURCES_EVERY
                if binding is not None:
                    before = {(l["kind"], l["resource"]) for l in self.store.locks(self.run_id)}
                    conflicts = self.store.try_lock(self.run_id, binding.locks(self.seq.lab))
                    if not conflicts:
                        new = [l for l in binding.slots if l not in self.ctx.bound]
                        if new and self.seq.config.selftest.before_each_run:
                            # what this phase adds is tested before the run takes it: a failure gives it back
                            self.wait = self._wait(flat, since, ["self-test of what this phase adds"], "selftest_running",
                                                   None, failures, max_attempts)
                            self.seq.notify("phase", {"run": self.run_id, "phase": flat.phase.id, "state": "selftest"})
                            added = self._added(binding, new)
                            failed = await self.selftest_components(added)
                            if failed:
                                failed_components = [c for c in added if any(f.startswith(c + " (") for f in failed)]
                                released = self.store.release(self.run_id, keep=before)
                                if released:
                                    self.seq.notify("release", {"run": self.run_id, "released": released})
                                failures += 1
                                if failures >= max_attempts:
                                    self.reason = (f"phase {flat.phase.id} could not start: self-test failed "
                                                   f"{failures} time(s) ({'; '.join(failed)})")
                                    return False
                                reasons, cause, delay = [f"self-test failed: {f}" for f in failed], "selftest", self.SELFTEST_RETRY
                        if cause == "resources":
                            self.binding.stage_slots.update(binding.stage_slots)
                            self.binding.slots.update(binding.slots)
                            self.binding.left_out += [c for c in binding.left_out if c not in self.binding.left_out]
                            self.store.update_run(self.run_id, binding=self.binding.as_dict(), waiting_for="")
                            await self.bind_slots()
                            await self.read_versions(new)
                            return True
                    else:
                        reasons = conflicts
                if cause == "resources" and failed_components:
                    cause = "selftest"                   # what failed its self-test is out of service until one passes
                self.wait = self._wait(flat, since, reasons, cause, delay, failures, max_attempts)
                waiting = f"phase {flat.phase.id}: " + "; ".join(reasons)
                if waiting != shown or cause != shown_cause:  # told once per change, not at every check
                    self.store.update_run(self.run_id, waiting_for=waiting)
                    self.seq.notify("phase", {"run": self.run_id, "phase": flat.phase.id, "state": "waiting",
                                              "waiting_for": waiting})
                    shown, shown_cause = waiting, cause
                await self._pause(delay)
                asked = self._asked
            return False
        finally:
            self.wait = None

    async def _pause(self, delay: float) -> None:
        """Wait before checking again, or less when retried by hand (self._asked tells which)."""
        self._asked = await wait_event(self.retry, delay)
        self.retry.clear()

    RESOURCES_EVERY = 2.0                        # s: a phase waiting for resources checks them again this often
    SELFTEST_RETRY = 60.0                        # s: after a failed self-test, before a phase tries again

    def _wait(self, flat, since: str, reasons: list[str], cause: str, delay: float | None, failures: int,
              max_attempts: int) -> dict:
        at = datetime.now(timezone.utc)
        return {"phase": flat.phase.id, "since": since, "reasons": list(reasons), "cause": cause,
                "checked_at": at.isoformat(timespec="seconds"), "every": delay,
                "next_check": _later(at.isoformat(), delay) if delay else None,
                "attempts": failures, "max_attempts": max_attempts}

    def _added(self, binding: Binding, new: list[str]) -> list[str]:
        """The lab components a phase adds to the run: its new slots, and every component of a stage it adds."""
        concrete = sorted({binding.slots[l] for l in new})
        for stage_slot, stage_id in binding.stage_slots.items():
            if stage_slot in self.binding.stage_slots:
                continue
            concrete += [c for c in self.seq.lab.inventory.stages[stage_id].components
                         if c not in concrete and c not in binding.left_out]
        return concrete

    def release_after(self, later: list[str]) -> None:
        if self.datapack.pipeline.reserve == "all":
            return
        phases = {p.id: p for p in self.datapack.pipeline.phases}
        keep_binding = Binding()
        for pid in later:
            phase = phases[pid]
            for s in phase.stage_slots:
                if s in self.binding.stage_slots:
                    keep_binding.stage_slots[s] = self.binding.stage_slots[s]
            for l, c in self.binding.slots.items():
                if l in phase.slots or self.datapack.needs.slots[l].stage_slot in phase.stage_slots:
                    keep_binding.slots[l] = c
        keep = {(k, r) for k, r, _ in keep_binding.locks(self.seq.lab)}
        released = self.store.release(self.run_id, keep=keep)
        if released:
            self.seq.notify("release", {"run": self.run_id, "released": released})
            self.seq.wake()

    def copy_inputs(self, flat) -> None:
        """Phase inputs: '<phase>:<component or *>/output/...' -> '<component>/input/...', inside the run folder."""
        data = self.datapack.dir / "data"
        for item in flat.phase.inputs:
            _, _, source = item.from_.partition(":") if ":" in item.from_ else ("", "", item.from_)
            comp, _, rest = source.partition("/")
            sources = [data / c / rest for c in (self.ctx.bound if comp == "*" else [comp])]
            target = data / item.to
            for src in sources:
                if not src.exists():
                    log.warning(f"run {self.run_id}: phase {flat.phase.id}: input {src} not found")
                    continue
                if src.is_dir():
                    shutil.copytree(src, target / src.name if item.to.endswith("/") else target, dirs_exist_ok=True)
                else:
                    dest = target / src.name if item.to.endswith("/") or target.is_dir() else target
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dest)

    ABORT_CHECK = 15.0                       # s: at most, to see whether a component still has processes of the run

    async def abort(self, mode: str) -> None:
        """cancel: no new step starts, components with live processes get their stop command (grace), then
        kill; kill: their kill command at once. The current phase's finally steps run after (a kill also stops
        the finally steps running then). Wherever the run is (steps, finally, waiting for a later phase,
        cleaning), it ends; a kill of a run already killed ends it at once, and a run whose execution died is
        ended here. Returns once the stop and kill commands are started, not when they end."""
        if self.task is None:
            return
        if self.task.done():                     # its execution ended without ending the run (a sequencer bug)
            self._end_now(mode, "its execution had stopped")
            return
        if self.abort_mode == "kill":
            if mode == "kill":                   # killed again: the run does not answer, end it without waiting
                log.warning(f"run {self.run_id}: killed again: its execution is stopped")
                self.reason = self.reason or "killed (forced: the run did not end after a first kill)"
                self.task.cancel()
            return
        if self.abort_mode == mode == "cancel":
            return
        self.abort_mode = mode
        self.store.update_run(self.run_id, abort=mode)
        self.seq.notify("run", {"run": self.run_id, "abort": mode})
        self.retry.set()                         # a later phase waiting to start stops waiting
        if self.ctx is None:                     # not started yet
            self.reason = self.reason or ("killed" if mode == "kill" else "cancelled")
            self.task.cancel()
            return
        self.ctx.abort_mode = mode
        if self._stopping is not None and not self._stopping.done():
            self._stopping.cancel()              # a kill after a cancel: no more grace
        self._stopping = asyncio.ensure_future(self._stop_and_kill(mode))
        await asyncio.sleep(0)                   # started before the answer

    async def _stop_and_kill(self, mode: str) -> None:
        """The stop (cancel) then kill commands of the components with live processes, each one bounded in
        time, then the steps of the current phase are cancelled (and its finally steps, on a kill)."""
        try:
            async def alive(bound: BoundSlot) -> bool:
                for transport, folder in bound.pid_places(self.run_id):
                    try:
                        if await asyncio.wait_for(transport.alive_in(folder), self.ABORT_CHECK):
                            return True
                    except Exception:
                        if transport is bound.transport and bound.vias:
                            continue                       # reached through another component only
                        return True
                return False
            bound = list(self.ctx.bound.values())
            if mode == "cancel":
                live = [b for b, a in zip(bound, await asyncio.gather(*[alive(b) for b in bound])) if a]
                stops = [self._command(b, "stop") for b in live if "stop" in b.resolved.commands]
                if stops:
                    try:
                        await asyncio.wait_for(asyncio.gather(*stops, return_exceptions=True), DEFAULT_STOP_GRACE)
                    except asyncio.TimeoutError:
                        pass
            # kill before the current phase's finally steps run (they start once its steps are cancelled)
            live = [b for b, a in zip(bound, await asyncio.gather(*[alive(b) for b in bound])) if a]
            kills = [self._command(b, "kill") for b in live if "kill" in b.resolved.commands]
            if kills:
                try:
                    await asyncio.wait_for(asyncio.gather(*kills, return_exceptions=True), DEFAULT_STOP_GRACE)
                except asyncio.TimeoutError:
                    log.warning(f"run {self.run_id}: kill commands still running after {DEFAULT_STOP_GRACE:g} s")
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception(f"run {self.run_id}: {mode}")
        finally:
            if self.ctx.main_task is not None:
                self.ctx.main_task.cancel()
            if mode == "kill" and self.ctx.finally_task is not None:
                self.ctx.finally_task.cancel()

    def _end_now(self, mode: str, why: str) -> None:
        """End the run in the store at once (its execution is gone): locks released, state done, error."""
        self.reason = f"{'killed' if mode == 'kill' else 'cancelled'} ({why})"
        log.warning(f"run {self.run_id}: {self.reason}")
        self.store.release(self.run_id)
        if self.ctx is not None:
            self.seq.monitor.active -= {b.concrete.id for b in self.ctx.bound.values()}
        self.store.update_run(self.run_id, state="done", verdict=ERROR, reason=self.reason, ended_at=now(), abort=mode)
        self.seq.notify("run", {"run": self.run_id, "state": "done", "verdict": ERROR, "reason": self.reason})
        self.seq.executions.pop(self.run_id, None)
        self.seq.wake()

    async def watch_abort(self) -> None:
        """An abort written to the store by another process (the daemon, for a tsq run --local run)."""
        while True:
            await asyncio.sleep(1)
            mode = (self.store.get_run(self.run_id) or {}).get("abort")
            if mode and mode != self.abort_mode:
                await self.abort(mode)

    async def _command(self, bound: BoundSlot, name: str) -> None:
        """A component command run by the sequencer itself (stop or kill on abort), recorded as a step."""
        flat = next((f for f in self.datapack.phases if f.phase.id == self.ctx.phase), self.datapack.phases[0])
        fs = FlatStep(id=f"tsq_{name}", step=Step(id=f"tsq_{name}", slot=bound.id, do=name), needs=[], params={})
        record = StepRecord(phase=flat.phase.id, id=fs.id, slot=bound.id, state="running", started=now())
        self.ctx.records[record.key] = record
        runner = StepRunner(self.ctx, flat, fs, bound, record)
        try:
            record.state, record.reason = await runner.execute()
        finally:
            record.ended = now()
            runner.close()

    async def recover(self, phase_id: str) -> None:
        """After a restart: kill what the run started, run its current phase's finally, pack, release."""
        self.ctx = self.make_context()
        self.ctx.abort_mode = self.abort_mode = "kill"     # a Kill now ends it at once
        self.reason = "sequencer restarted during the run"
        try:
            await self.bind_slots()
            for bound in self.ctx.bound.values():
                for transport, folder in bound.pid_places(self.run_id):
                    try:
                        await asyncio.wait_for(transport.signal_dir(folder, "KILL"), self.ABORT_CHECK)
                    except Exception:
                        pass
            flat = next((f for f in self.datapack.phases if f.phase.id == phase_id), None)
            if flat is not None and flat.finally_:
                runner = PhaseRunner(self.ctx, flat)
                limit = parse_duration(flat.phase.timeout) or self.RECOVERY_FINALLY
                try:
                    await asyncio.wait_for(runner.run_dag(flat.finally_, True), limit)
                except asyncio.TimeoutError:
                    log.warning(f"run {self.run_id}: finally after restart still running after {limit:g} s: stopped")
                    self.reason += f"; its finally steps did not end within {limit:g} s"
                except Exception:
                    log.exception(f"run {self.run_id}: finally after restart")
        except asyncio.CancelledError:
            self.reason += "; killed during recovery"
        except Exception:
            log.exception(f"run {self.run_id}: recovery")
        await asyncio.shield(self.finish(ERROR))

    RECOVERY_FINALLY = 600.0                 # s: the finally steps after a restart, when the phase has no timeout

    async def finish(self, verdict: str) -> None:
        if verdict == "requeued":
            return
        run = self.store.get_run(self.run_id)
        try:
            self.set_state("cleaning")
            if self.ctx is not None:
                for process in self.ctx.detached:
                    if not process.done.done():
                        try:
                            await asyncio.wait_for(process.kill(), self.ABORT_CHECK)
                        except Exception as e:
                            log.warning(f"run {self.run_id}: killing a detached process: {e or type(e).__name__}")
                await self.clean_remote()
                try:                             # each step's log next to its slot's outputs too
                    copy_step_logs(self.datapack.dir, list(self.ctx.records.values()))
                except OSError as e:
                    log.warning(f"run {self.run_id}: step logs not copied to the output folders: {e}")
            self.write_records(verdict, run)
            cfg = self.seq.config
            conform = self.store.get_run(self.run_id)["conform"]       # as write_records left it
            name = f"{self.datapack.name}_results" + ("" if conform else "_NONCONFORM")
            results = await asyncio.to_thread(
                pack_results, self.datapack.dir, cfg.storage_path("results") / self.run_id, name, cfg.storage.large_files.threshold,
                cfg.storage.large_files.mode)
            self.store.update_run(self.run_id, results=str(results))
        except Exception as e:
            log.exception(f"run {self.run_id}: packing the results")
            self.reason = self.reason or f"results not packed: {e}"
            verdict = ERROR
        finally:
            self.store.release(self.run_id)
            if self.ctx is not None:
                self.seq.monitor.active -= {b.concrete.id for b in self.ctx.bound.values()}
            try:
                self.snapshot_steps()
            except Exception:                    # the run ends anyway: never left 'running'
                log.exception(f"run {self.run_id}: saving its steps")
            self.store.update_run(self.run_id, state="done", verdict=verdict, reason=self.reason, ended_at=now())
            self.seq.notify("run", {"run": self.run_id, "state": "done", "verdict": verdict, "reason": self.reason})
            self.seq.executions.pop(self.run_id, None)
            self.seq.wake()

    async def clean_remote(self) -> None:
        """Kill what is left of the run's processes, and remove their pid files."""
        for bound in self.ctx.bound.values():
            for transport, folder in bound.pid_places(self.run_id):
                try:
                    await asyncio.wait_for(transport.signal_dir(folder, "KILL"), self.ABORT_CHECK)
                    await transport.shell(f"rm -rf {shlex.quote(folder)}; rmdir {shlex.quote(folder.rsplit('/', 1)[0])} "
                                          "2>/dev/null; true", timeout=20)
                except Exception as e:
                    if not (transport is bound.transport and bound.vias):
                        log.warning(f"run {self.run_id}: cleaning {bound.concrete.id} on {transport.host}: {e}")

    def write_records(self, verdict: str, run: dict) -> None:
        bag = self.datapack.dir
        run_part = self.run_baseline() if self.ctx is not None else {}
        baseline = dict(self.datapack.baseline or {})
        baseline["run"] = run_part
        problems = list(run["nonconform"] or [])
        lab_git = self.seq.lab.git or {}
        if run_part and lab_git and lab_git.get("clean") is False:  # the lab changed by hand: its changes kept, the run not conform
            from testsuit.datatools.datapack.datapack_tools import git_diff
            diff = git_diff(self.seq.lab.folder)       # changes elsewhere in its repository do not count
            if diff:
                (bag / LAB_DIFF).parent.mkdir(parents=True, exist_ok=True)
                (bag / LAB_DIFF).write_text(diff, encoding="utf-8")
                run_part.setdefault("lab", {})["diff"] = LAB_DIFF
                why = f"the lab folder has local changes ({LAB_DIFF})"
                if why not in problems:
                    problems.append(why)
        problems += check_baseline(baseline, run.get("expected_baseline"), parts=("run",))
        run_part["conform"] = not problems
        run_part["mismatches"] = problems
        if problems != (run["nonconform"] or []):
            self.store.update_run(self.run_id, conform=False, nonconform=problems)
        dump_yaml(bag / "baseline.yml", baseline, "# where the contents of this datapack come from, and what it ran on\n")
        current = self.store.get_run(self.run_id)
        dump_yaml(bag / "run.yml", {
            "run": self.run_id, "datapack": self.datapack.name, "verdict": verdict, "reason": self.reason,
            "priority": current["priority"], "submitted_at": current["submitted_at"],
            "activated_at": current["activated_at"], "ended_at": now(), "conform": not problems,
            "nonconform": problems, "inputs": self.inputs_summary(), "binding": self.binding.as_dict(), "phases": self.phase_verdicts,
            "steps": [r.as_dict() for r in (self.ctx.records.values() if self.ctx else [])],
            **({"replaced_steps": self.ctx.history} if self.ctx and self.ctx.history else {}),
            **({"interventions": self.ctx.interventions} if self.ctx and self.ctx.interventions else {}),
            **({"breakpoint_timeout": self.ctx.timed_out} if self.ctx and self.ctx.timed_out else {}),
            "lab_warnings": self.seq.lab.warnings, "abort": self.abort_mode,
            **({"campaign_run": current["campaign_run"]} if current.get("campaign_run") else {}),
            **({"routing": current["routing"]} if current.get("routing") else {})})
        if not (bag / "selftest.yml").exists():
            dump_yaml(bag / "selftest.yml", {"attempts": self.selftests})
