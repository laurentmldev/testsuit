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

"""REST endpoints of the Editor mode (README section 13.2), added when ``server.editor`` is on.

Git credentials sent to ``push``, ``rebase``, and to add or pull a repository, are used for that request only: they go to the
git process environment, never to a file, the logs or a response.
"""
from __future__ import annotations

import asyncio
import logging
import mimetypes
import os
import socket
import tempfile
import time
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, File, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.background import BackgroundTask

from testsuit.exploit.editor.routes import criteria_routes
from testsuit.sequencer.api import zip_entry
from testsuit.sequencer.editor import EditConflict, Editor
from testsuit.sequencer.editor_schemas import schemas
from testsuit.sequencer.util import SequencerError

log = logging.getLogger("testsuit.sequencer")


def add_editor_routes(app: FastAPI, seq) -> Editor:
    editor = Editor(seq)
    app.state.editor = editor
    seq.editor = editor                          # its repositories: the workspaces issues are pinned from (pins.py)

    def session(session_id: str):
        try:
            return editor.get(session_id)
        except SequencerError as e:
            raise HTTPException(404, str(e)) from e

    def run(fn, *args, **kwargs):
        return asyncio.to_thread(fn, *args, **kwargs)

    @app.get("/edit")
    async def edit_home():
        from testsuit.auth import current_user
        user = current_user()
        return {"enabled": True, "repositories": await run(editor.repositories),
                "sessions": [editor.describe(s) for s in editor.sessions.values() if editor.sees(s)],
                "published": {k: v for k, v in editor.published.items() if k == "lab" or editor.sees_repo(k)},
                # personal workspaces: with login on, an editor adds their own (README, "Workspaces")
                "personal": user is not None,
                "user": user.username if user else None}

    def credentials(body: dict) -> dict:
        return {k: body.get(k) for k in ("username", "password", "passphrase") if body.get(k)}

    @app.post("/edit/repositories", status_code=201)
    async def add_repository(body: dict):
        """Add a tests repository by its git URL ({url, branch, name?, path?, by?, personal?}: only that branch is cloned
        and the user's credentials, used for this clone only): cloned into <storage.root>/workspaces, listed with
        server.workspaces. A shared one needs the admin role; a personal one (login on) the editor role: only its
        owner and the admins see it."""
        from testsuit.auth import current_user, owner_for
        try:
            owner = owner_for(bool(body.get("personal")))
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e
        user = current_user()
        by = user.username if user else body.get("by")
        repo = await run(editor.add_workspace, str(body.get("url") or ""), str(body.get("branch") or ""),
                         body.get("name"), body.get("path"), credentials(body), by, owner)
        log.info(f"editor: {'personal' if owner else 'shared'} tests repository '{repo['id']}' added from {repo['url']}"
                 + (f" by {by}" if by else ""))
        return repo

    @app.delete("/edit/repositories/{repo_id}")
    async def remove_repository(repo_id: str):
        """Only a clean repository (nothing not committed or not pushed) is removed: a shared one by an admin, a
        personal one by its owner or an admin."""
        try:
            await run(editor.remove_workspace, repo_id)
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e
        log.info(f"editor: tests repository '{repo_id}' removed")
        return {"removed": repo_id}

    @app.get("/edit/repositories/{repo_id}/status")
    async def repository_status(repo_id: str):
        """The changes of a tests repository's folder (the Datapacks page asks every few seconds)."""
        return await run(editor.workspace_status, repo_id)

    @app.get("/edit/repositories/{repo_id}/diff")
    async def repository_diff(repo_id: str, download: bool = False):
        """The local changes of a tests repository's folder (files and patch); with download, the patch as a file."""
        diff = await run(editor.workspace_diff, repo_id)
        if not download:
            return diff
        name = f"{repo_id}-{diff['base'][:10]}-local.patch"
        return Response(diff["patch"], media_type="text/x-diff",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @app.post("/edit/repositories/{repo_id}/revert")
    async def revert_repository(repo_id: str, body: dict | None = None):
        """Drop the local changes of the folder ({paths: [...]} relative to it: those files only)."""
        paths = (body or {}).get("paths") or None
        result = await run(editor.revert_workspace, repo_id, [str(p) for p in paths] if paths else None)
        log.info(f"editor: local changes of '{repo_id}' reverted: {', '.join(result['reverted']) or 'none'}")
        return result

    @app.get("/edit/repositories/{repo_id}/archive")
    async def repository_archive(repo_id: str):
        """The folder as it is now, local changes included, as a zip (without .git): a shared one for the admins, a
        personal one for its owner and the admins."""
        from testsuit.auth import check_manages_workspace
        if editor.sees_repo(repo_id):
            try:
                check_manages_workspace(editor.owner_of(repo_id), "downloading the files")
            except PermissionError as e:
                raise HTTPException(403, str(e)) from e
        tmp = tempfile.NamedTemporaryFile(suffix=".zip", delete=False)
        tmp.close()
        try:
            name = await run(editor.workspace_archive, repo_id, Path(tmp.name))
        except Exception:
            os.unlink(tmp.name)
            raise
        return FileResponse(tmp.name, media_type="application/zip", filename=name,
                            background=BackgroundTask(os.unlink, tmp.name))

    @app.post("/edit/repositories/{repo_id}/pull")
    async def pull_repository(repo_id: str, body: dict | None = None):
        result = await run(editor.pull_workspace, repo_id, credentials(body or {}))
        if result.get("ok") and result.get("updated"):
            log.info(f"editor: tests repository '{repo_id}' pulled: {result['commit'][:10]}")
        return result

    @app.post("/edit/sessions", status_code=201)
    async def open_session(body: dict):
        s = await run(editor.open, str(body.get("repo") or "lab"), body.get("branch"), bool(body.get("local")))
        return editor.describe(s)

    @app.get("/edit/sessions/{sid}")
    async def get_session(sid: str):
        return await run(editor.describe, session(sid))

    @app.delete("/edit/sessions/{sid}")
    async def close_session(sid: str):
        session(sid)
        await run(editor.close, sid)
        return {"closed": sid}

    @app.get("/edit/sessions/{sid}/files")
    async def tree(sid: str):
        return await run(editor.tree, session(sid))

    @app.get("/edit/sessions/{sid}/files/{path:path}")
    async def read(sid: str, path: str):
        return await run(editor.read, session(sid), path)

    @app.get("/edit/sessions/{sid}/version/{path:path}")
    async def version(sid: str, path: str):
        """The version of a file (a hash of its content; null: no such file): the Editor asks every 2 s for the
        file it shows, to tell when it changed elsewhere."""
        return {"path": path, "version": await run(editor.version, session(sid), path)}

    @app.put("/edit/sessions/{sid}/files/{path:path}")
    async def write(sid: str, path: str, body: dict):
        """{content: text} replaces the file; {data, at: [path]} merges data onto it, keeping comments. With
        {base: version}, refused (409, with the file as it is now in 'current') when the file is another version."""
        if "content" not in body and "data" not in body:
            raise HTTPException(400, "give 'content' (text) or 'data' (merged, at the optional path 'at')")
        try:
            return await run(editor.write, session(sid), path, body.get("content"), body.get("data"), body.get("at"),
                             body.get("base"))
        except EditConflict as e:
            return JSONResponse(status_code=409, content={"detail": str(e), "current": e.current})

    @app.post("/edit/sessions/{sid}/upload/{path:path}")
    async def upload(sid: str, path: str, file: Annotated[UploadFile, File()]):
        """An image for the session, at path (a component's tsq_icon), written as uploaded."""
        data = await file.read(editor.MAX_UPLOAD + 1)
        return await run(editor.upload, session(sid), path, data)

    @app.get("/edit/sessions/{sid}/raw/{path:path}")
    async def raw(sid: str, path: str):
        """A file of the session as it is (an image to preview); an SVG opened on its own runs no script."""
        try:
            target = await run(editor.raw, session(sid), path)
        except SequencerError as e:
            raise HTTPException(404, str(e)) from e
        return FileResponse(target, media_type=mimetypes.guess_type(target.name)[0] or "application/octet-stream",
                            headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'",
                                     "Cache-Control": "no-cache"})

    @app.delete("/edit/sessions/{sid}/files/{path:path}")
    async def delete(sid: str, path: str):
        await run(editor.delete, session(sid), path)
        return {"deleted": path}

    @app.post("/edit/sessions/{sid}/rename")
    async def rename(sid: str, body: dict):
        await run(editor.rename, session(sid), str(body["from"]), str(body["to"]))
        return {"renamed": body["from"], "to": body["to"]}

    @app.post("/edit/sessions/{sid}/rename_references")
    async def rename_references(sid: str, body: dict):
        """The references to a renamed lab role or library component ({kind: role | component, from, to, skip}),
        in the session's other files."""
        changed = await run(editor.rename_references, session(sid), str(body.get("kind") or ""), str(body["from"]),
                            str(body["to"]), body.get("skip"))
        return {"changed": changed}

    @app.get("/edit/sessions/{sid}/context")
    async def context(sid: str):
        return await run(editor.context, session(sid))

    @app.get("/edit/sessions/{sid}/requirements")
    async def requirements(sid: str, source: str | None = None, campaign: str | None = None, refresh: bool = False):
        """The requirements of a tests repository and their coverage by its test definitions (SPEC §5.5).
        ``refresh``: not from the cache of the rest sources."""
        return await run(editor.requirements, session(sid), source, campaign, refresh)

    @app.get("/edit/sessions/{sid}/requirements/progress")
    async def requirements_progress(sid: str):
        """How the reading of the Requirements view goes (polled while it waits)."""
        return editor.requirements_progress(session(sid))

    @app.get("/edit/sessions/{sid}/requirements/search")
    async def requirements_search(sid: str, path: str | None = None):
        """Every active requirement of every source, by the reference a test definition writes: the quick search of
        the Requirements field of the test definition form."""
        return await run(editor.requirements_search, session(sid), path)

    @app.get("/edit/sessions/{sid}/requirements/item")
    async def requirement_item(sid: str, source: str, id: str):
        """One requirement in full, as generation reads it (the rest backend: with its details calls), or the error:
        a requirement opened in the Requirements tab."""
        return await run(editor.requirement_item, session(sid), source, id)

    @app.get("/edit/sessions/{sid}/issues")
    async def issues(sid: str):
        """The issue sources of a tests repository (issues.yml, SPEC §11.3), and the backends registered."""
        return await run(editor.issues, session(sid))

    @app.get("/edit/sessions/{sid}/issues/list")
    async def issues_list(sid: str, source: str | None = None, state: str = "open", q: str = "", refresh: bool = False,
                          find: str = "", only: str = "", offset: int = 0, limit: int = 100):
        """A page of the issues of its sources (state open, closed or all; q: searched by the tools; find: words of
        their key, title or labels; only: reqs or bound), each with the requirements it names and the results it is
        bound to; the total, and how many name requirements or are bound."""
        return await run(editor.issues_list, session(sid), source, None if state == "all" else state, q, refresh, find,
                         only, offset, limit)

    @app.post("/edit/sessions/{sid}/issues/test")
    async def issues_test(sid: str, body: dict):
        """Read the open issues of one source (`data`: issues.yml as being edited, else as saved): count, first ones,
        time, or the error; each call (credentials masked)."""
        return await run(editor.issues_test, session(sid), str(body.get("source") or ""), body.get("data"))

    @app.post("/edit/sessions/{sid}/requirements/test")
    async def requirements_test(sid: str, body: dict):
        """Read one source of a sources file (`path`, `source`; `spec`: the source as being edited, else as saved):
        count, tree size, first requirements, or the error, and each call to the server (the Test buttons of the
        Editor's requirements form). `upto`: only the calls up to a stage (rest backend: `step:N`, `list`)."""
        spec = body.get("spec")
        return await run(editor.requirements_test, session(sid), str(body.get("path") or "requirements.yml"),
                         str(body.get("source") or ""), spec if isinstance(spec, dict) else None,
                         str(body["upto"]) if body.get("upto") else None,
                         str(body["expr"]) if body.get("expr") else None, str(body.get("on") or "list"),
                         body["classes"] if isinstance(body.get("classes"), dict) else None,
                         str(body["class"]) if body.get("class") else None,
                         body["values"] if isinstance(body.get("values"), dict) else None)

    @app.get("/edit/sessions/{sid}/requirements/report")
    async def requirements_report(sid: str, source: str | None = None, campaign: str | None = None,
                                  node: str = "", children: bool = True, download: bool = False):
        """The same as a self-contained HTML page, with both matrices: what the page shows (source, campaign, node),
        said at its top."""
        from fastapi.responses import HTMLResponse
        from testsuit.reqs.coverage import Coverage
        from testsuit.reqs.render import as_html, scope_text
        out, cov = await run(editor.requirements_coverage, session(sid), source, campaign, node, children)
        cov = cov or Coverage()
        title = f"{Path(campaign).name if campaign else session(sid).repo}: requirements coverage"
        headers = {"Content-Disposition": 'attachment; filename="requirements_coverage.html"'} if download else {}
        return HTMLResponse(as_html(cov, title, "../../../../", scope=scope_text(out.get("scope")), latest=True),
                            headers=headers)

    @app.get("/edit/sessions/{sid}/schemas")
    async def session_schemas(sid: str):
        return schemas(await run(editor.context, session(sid)))

    @app.post("/edit/sessions/{sid}/validate")
    async def validate(sid: str, body: dict | None = None):
        s = session(sid)
        if body and body.get("path"):
            problems = await run(editor.check_file, s, str(body["path"]))
            return {"ok": not any(p["severity"] == "error" for p in problems), "problems": problems}
        return await run(editor.validate, s)

    @app.post("/edit/sessions/{sid}/flatten")
    async def flatten(sid: str, body: dict):
        return await run(editor.flatten, session(sid), str(body["testdef"]), body.get("setup_config"))

    @app.post("/edit/sessions/{sid}/palette")
    async def palette(sid: str, body: dict):
        return await run(editor.palette, session(sid), str(body["testdef"]), body.get("setup_config"))

    @app.post("/edit/sessions/{sid}/keys")
    async def keys(sid: str, body: dict):
        return await run(editor.keys, session(sid), str(body["testdef"]), body.get("setup_config"))

    @app.post("/edit/sessions/{sid}/slot_keys")
    async def slot_keys(sid: str, body: dict):
        """The keys explorer of a slot: its keys at generation and in the commands of its steps."""
        return await run(editor.slot_keys, session(sid), str(body["testdef"]), str(body["slot"]), body.get("setup_config"),
                         body.get("stage"), body.get("component"))

    @app.post("/edit/sessions/{sid}/eval_key")
    async def eval_key(sid: str, body: dict):
        """The keys explorer of a slot: the value of a key expression on its keys."""
        return await run(editor.eval_key, session(sid), str(body["testdef"]), str(body["slot"]), str(body["expression"]),
                         str(body.get("where") or "generation"), body.get("setup_config"),
                         body.get("stage"), body.get("component"))

    @app.post("/edit/sessions/{sid}/preview")
    async def preview(sid: str, body: dict):
        return await run(editor.preview, session(sid), str(body["testdef"]), str(body["source"]), body.get("slot"),
                         body.get("setup_config"))

    @app.post("/edit/sessions/{sid}/synthesis")
    async def synthesis(sid: str, body: dict):
        return await run(editor.synthesis, session(sid), str(body["testdef"]), body.get("setup_config"),
                         bool(body.get("versions", True)), bool(body.get("run_checks", True)))

    @app.post("/edit/sessions/{sid}/description")
    async def description(sid: str, body: dict):
        """The description document of a test definition, rendered as generation would ship it (SPEC 5.2.1):
        {testdef, setup_config?, inline_remote?} gives {file, html, problems, warnings, files, remote, refs}."""
        return await run(editor.description, session(sid), str(body["testdef"]), body.get("setup_config"),
                         bool(body.get("inline_remote")))

    @app.get("/edit/sessions/{sid}/testplan")
    async def test_plan(sid: str, testdef: str, setup_config: str | None = None, sections: str | None = None,
                        download: bool = False):
        """The test plan of a test definition (SPEC 5.2.2): what it will do, as written, before any datapack is
        generated; a self-contained HTML page, sealed. sections: as for a run report, ``id[.option][.collapsed]``
        comma-separated (``GET /edit/testplan/sections``); none: the default ones."""
        from fastapi.responses import HTMLResponse
        s = session(sid)
        page, selection = await run(editor.test_plan, s, testdef, setup_config or None, sections,
                                    seq.reports.integrity_note())
        page = await asyncio.to_thread(seq.reports.seal_plan, page, f"{s.repo}:{testdef}", str(selection))
        name = Path(testdef).parent.name or Path(testdef).stem
        headers = {"Content-Disposition": f'attachment; filename="{name}_test_plan.html"'} if download else {}
        return HTMLResponse(page, headers=headers)

    @app.get("/edit/testplan/sections")
    async def test_plan_sections():
        """The sections a test plan can hold, in their order, with their options and defaults."""
        from testsuit.sequencer.reportsections import describe
        from testsuit.sequencer.testplan import PLAN_SECTIONS
        return describe(PLAN_SECTIONS)

    @app.post("/edit/sessions/{sid}/exploit_keys")
    async def exploit_keys(sid: str, body: dict):
        """The keys the criteria of an exploit step read that nothing defines (the step's ``with:`` gives them)."""
        return await run(editor.exploit_keys, session(sid), str(body["testdef"]), [str(c) for c in body.get("criteria") or []],
                         body.get("with") or {}, body.get("setup_config"))

    @app.post("/edit/sessions/{sid}/run_problems")
    async def run_problems(sid: str, body: dict):
        """The pipeline and lab checks of a test definition (the last of the checks before generating)."""
        return await run(editor.run_checks, session(sid), str(body["testdef"]), body.get("setup_config"), body.get("keys"))

    @app.post("/edit/sessions/{sid}/versions")
    async def versions(sid: str, body: dict):
        """The versions an importer lists at a source (the baseline of the Datapacks page, one source at a time)."""
        session(sid)
        return await run(editor.versions, str(body.get("importer", "")), str(body.get("source", "")))

    @app.post("/edit/sessions/{sid}/datasets")
    async def datasets(sid: str, body: dict):
        return await run(editor.datasets, session(sid), str(body["setup"]), body.get("testdef"))

    @app.post("/edit/sessions/{sid}/baseline")
    async def set_version(sid: str, body: dict):
        return await run(editor.set_version, session(sid), str(body["testdef"]), str(body["dataset"]),
                         str(body.get("version") or ""), body.get("setup_config"))

    @app.post("/edit/sessions/{sid}/datapack/jobs", status_code=201)
    async def start_generate(sid: str, body: dict):
        return await run(editor.start_generate, session(sid), str(body["testdef"]), body.get("setup_config"),
                         bool(body.get("nocheck", True)), bool(body.get("lenient", False)), body.get("keys") or None,
                         body.get("versions") or None)

    @app.post("/edit/sessions/{sid}/campaign/synthesis")
    async def campaign_synthesis(sid: str, body: dict):
        return await run(editor.campaign_synthesis, session(sid), str(body["campaign"]))

    @app.post("/edit/sessions/{sid}/campaign/jobs", status_code=201)
    async def start_generate_campaign(sid: str, body: dict):
        """Generate every datapack of a campaign (datapack <file>.campaign.yml), in the background: its log and result
        read as a datapack generation's (/datapack/jobs/{job})."""
        return await run(editor.start_generate, session(sid), str(body["campaign"]), None,
                         bool(body.get("nocheck", True)), bool(body.get("lenient", False)), body.get("keys") or None,
                         None, True)

    @app.post("/edit/sessions/{sid}/campaign/{name}/submit", status_code=201)
    async def submit_campaign(sid: str, name: str, body: dict | None = None):
        priority = (body or {}).get("priority")
        return await run(seq.submit_campaign, editor.generated_campaign(session(sid), name),
                         int(priority) if priority not in (None, "") else None)

    @app.get("/edit/sessions/{sid}/campaign/{name}/files/{path:path}")
    async def campaign_file(sid: str, name: str, path: str):
        folder = editor.generated_campaign(session(sid), name)
        target = (folder / path).resolve()
        if not target.is_relative_to(folder.resolve()) or not target.is_file():
            raise HTTPException(404, f"no '{path}' in campaign {name}")
        return FileResponse(target, filename=target.name)

    @app.get("/edit/sessions/{sid}/datapack/jobs/{job}")
    async def generation_job(sid: str, job: str, since: int = 0):
        return await run(editor.generation_job, session(sid), job, since)

    @app.post("/edit/sessions/{sid}/datapack/jobs/{job}/stop")
    async def stop_generation(sid: str, job: str):
        return await run(editor.stop_generation, session(sid), job)

    @app.post("/edit/sessions/{sid}/datapack")
    async def generate(sid: str, body: dict):
        return await run(editor.generate, session(sid), str(body["testdef"]), body.get("setup_config"),
                         bool(body.get("nocheck", True)), False, body.get("keys") or None)

    @app.get("/edit/sessions/{sid}/datapack/{name}")
    async def download(sid: str, name: str):
        path = editor.generated(session(sid), name)
        return FileResponse(path, media_type="application/zip", filename=path.name)

    @app.get("/edit/sessions/{sid}/datapack/{name}/files/{path:path}")
    async def datapack_file(sid: str, name: str, path: str,
                            range_header: Annotated[str | None, Header(alias="range")] = None):
        return zip_entry(editor.generated(session(sid), name), path, range_header)

    @app.post("/edit/sessions/{sid}/datapack/{name}/submit", status_code=201)
    async def submit(sid: str, name: str, body: dict | None = None):
        priority = (body or {}).get("priority")
        return await run(seq.submit, editor.generated(session(sid), name), int(priority) if priority is not None else None)

    @app.get("/edit/sessions/{sid}/diff")
    async def diff(sid: str):
        return await run(editor.diff, session(sid))

    @app.post("/edit/sessions/{sid}/push")
    async def push(sid: str, body: dict):
        s = session(sid)
        result = await run(editor.push, s, str(body.get("message") or ""), str(body.get("author_name") or ""),
                           str(body.get("author_email") or ""), body.get("tag") or None, credentials(body))
        if result.get("ok"):
            log.info(f"editor: {s.repo} pushed by {body.get('author_name')}: {result.get('commit', '')[:10]}"
                     + (f" tag {body.get('tag')}" if body.get("tag") else ""))
        else:
            log.warning(f"editor: push of {s.repo} by {body.get('author_name')} refused: {result.get('error') or result.get('message')}")
        return result

    @app.post("/edit/sessions/{sid}/rebase")
    async def rebase(sid: str, body: dict | None = None):
        return await run(editor.rebase, session(sid), credentials(body or {}))

    @app.post("/edit/reachability")
    async def reachability(body: dict):
        """Whether a host answers: local is always reachable, SSH needs its port open (a TCP connection)."""
        if body.get("transport") == "local":
            return {"ok": True, "detail": "local transport: commands run on the sequencer host"}
        host, port = str(body.get("host") or ""), int(body.get("port") or 22)
        if not host:
            raise HTTPException(400, "give a 'host'")
        start = time.monotonic()
        try:
            _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), 3)
            writer.close()
            return {"ok": True, "detail": f"{host}:{port} answers ({(time.monotonic() - start) * 1000:.0f} ms)"}
        except (OSError, asyncio.TimeoutError, socket.gaierror) as e:
            return {"ok": False, "detail": f"{host}:{port}: {e or 'timeout'}"}

    def session_criteria(sid: str):
        return editor.criteria(session(sid))

    # the criteria editor (testsuit.exploit.editor), on the session's folder
    app.include_router(criteria_routes(session_criteria), prefix="/edit/sessions/{sid}/criteria")

    # the exploit_runner page: scenarios of the workspaces, data collected by the runs (storage.runs)
    from testsuit.exploit.editor.routes import exploit_routes
    from testsuit.exploit.editor.runs import ExploitRuns, Root
    def workspace_roots() -> list[Root]:
        # named as on the Datapacks tab: workspace<i> (server.workspaces), the id of those added from the UI
        from testsuit.auth import sees_workspace     # the personal workspaces of others left out
        named = [*((f"workspace{i}", f) for i, f in enumerate(seq.config.workspaces)),
                 *((e["id"], editor._added_folder(e)) for e in editor._added() if sees_workspace(e.get("owner")))]
        return [Root(f"{wid}: {folder.name}", Path(folder).resolve(), "tests") for wid, folder in named]

    # the file sources of testsuit.toml (S3, Nextcloud): what the pickers sync of them into its [cache] folder
    from testsuit.remotefiles import RemoteFiles
    remote_files = RemoteFiles.load()
    exploit = ExploitRuns([*workspace_roots(), Root("Runs", seq.config.storage_path("runs"), "data")],
                          seq.config.root / "exploit", files=remote_files)
    app.state.exploit = exploit

    def exploit_runs():
        # workspaces added or removed from the UI meanwhile
        exploit.roots = [*workspace_roots(), *(r for r in exploit.roots if r.kind != "tests")]
        return exploit

    app.include_router(exploit_routes(exploit_runs), prefix="/exploit")

    # the Plot page (the Exploit tab's other subtab): data of the same folders only, the runs' among them
    from testsuit.exploit.editor.plots import PlotData
    from testsuit.exploit.editor.routes import plot_routes
    # the data files of a generated datapack, extracted from its zip when the Plot page opens one of them
    extracted = (seq.config.root / "plot" / "datapacks").resolve()

    def plot_allowed(path: str) -> Path:
        p = Path(os.path.expanduser(str(path))).resolve()
        if p.is_relative_to(extracted) or p.is_relative_to(extracts.connections):    # the Extract tab's databases
            return p
        p = exploit_runs().allowed(path)
        remote_files.touch(p)       # a file of a source, cached: kept for its retention from now on
        return p

    # the Live mode of the Plot page: [plot] of the same testsuit.toml as [tools] below
    from testsuit.app.config import ConfigError as _ConfigError, load_config as _load_config
    try:
        plot_live = _load_config().plot.live_settings()
    except _ConfigError:
        plot_live = None
    plots = PlotData(plot_allowed, live=plot_live)
    app.include_router(plot_routes(lambda: plots), prefix="/plot")

    # the Extract page: parameters of the same data written to HDF5 files in <root>/extract, downloaded from there
    from testsuit.exploit.editor.extract import ExtractJobs
    from testsuit.exploit.editor.routes import extract_routes
    # the databases of the Extract tab: the sources and destinations of testsuit.toml ($TESTSUIT_CONFIG, set by
    # the testsuit that started this tsqd, else ./testsuit.toml or the user's)
    # the tools turned on: [tools] enabled of the same testsuit.toml
    from testsuit.app.config import TOOLS, ConfigError, load_config
    try:
        tool_settings = load_config().tools
        tools = tool_settings.enabled
        limits = {"max_jobs": tool_settings.max_jobs, "memory_reserve": tool_settings.memory_reserve}
    except ConfigError:
        tools, limits = list(TOOLS), {}
    extracts = ExtractJobs(plots, seq.config.root / "extract", remote_files.catalog, tools=tools, **limits)
    app.include_router(extract_routes(lambda: extracts), prefix="/extract")
    from testsuit.exploit.editor.dbdelete import DeleteTool
    from testsuit.exploit.editor.routes import tool_routes
    from testsuit.exploit.editor.grafanatool import GrafanaTool
    deleter = DeleteTool(remote_files.catalog, served=True, tools=tools)
    grafana = GrafanaTool(remote_files.catalog, served=True, tools=tools)
    app.include_router(tool_routes(tools, lambda: deleter, lambda: grafana), prefix="/tools")
    from testsuit.exploit.editor.routes import source_routes
    app.include_router(source_routes(lambda: remote_files), prefix="/sources")

    @app.get("/edit/runs/{run_id}/testdef")
    async def run_testdef(run_id: str):
        """Where the test definition of a run is now, in a tests repository the user sees (the Run page's Edit):
        {repo, file, label, match}, or {repo: null} when none has it any more."""
        record = seq.store.get_run(run_id)
        if record is None:
            raise HTTPException(404, f"no run '{run_id}'")

        def manifest() -> dict:
            import yaml
            import zipfile
            path = Path(record["dir"] or "") / "datapack.yml" if record.get("dir") else None
            if path is not None and path.is_file():
                return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            if record.get("zip") and Path(record["zip"]).is_file():      # its folder gone: the datapack zip
                with zipfile.ZipFile(record["zip"]) as archive:
                    name = next((n for n in archive.namelist() if n.count("/") == 1 and n.endswith("/datapack.yml")), None)
                    if name:
                        return yaml.safe_load(archive.read(name)) or {}
            return {}
        return await run(lambda: editor.run_testdef(manifest(), record.get("testdef") or ""))

    @app.get("/plot/runs/{run_id}/{path:path}")
    async def run_data_file(run_id: str, path: str):
        """A file of a run (its Files tab) the Plot page can open: {path (on this host), format, fields}; 404
        when no data loader reads it, or the run's folder is gone (only its results zip left: the Files tab
        unpacks it again)."""
        run = seq.store.get_run(run_id)
        if run is None:
            raise HTTPException(404, f"no run '{run_id}'")
        folder = Path(run["dir"]).resolve()
        target = (folder / path).resolve()
        if not folder.is_dir() or not target.is_relative_to(folder) or not target.is_file():
            raise HTTPException(404, f"no '{path}' in the folder of run {run_id}")
        from testsuit.exploit.editor.routes import _guarded
        return await asyncio.to_thread(_guarded, plots.readable, str(target))

    @app.get("/plot/datapacks/{sid}/{name}/{path:path}")
    async def generated_data_file(sid: str, name: str, path: str):
        """A file of a datapack generated in an editing session (the Generate dialog) the Plot page can open,
        as for a run's: the file is extracted from the zip first, under <storage.root>/plot/datapacks (kept a
        day), when a data loader's format names it."""
        from testsuit.datatools.DataFileMgrs import formats
        from testsuit.exploit.editor.routes import _guarded
        zip_path = editor.generated(session(sid), name)
        if formats.find_file_format(Path(path).name) is None:
            raise HTTPException(404, f"no data loader reads '{Path(path).name}'")
        target = await asyncio.to_thread(extract_generated, zip_path, path)
        return await asyncio.to_thread(_guarded, plots.readable, str(target))

    def extract_generated(zip_path: Path, path: str) -> Path:
        """The file path of the generated datapack zip_path, extracted (once per version of the zip)."""
        import shutil
        import zipfile
        stamp = zip_path.stat().st_mtime_ns
        folder = extracted / f"{zip_path.parent.parent.name}-{zip_path.stem}-{stamp}"
        target = (folder / path).resolve()
        if not target.is_relative_to(folder):
            raise HTTPException(404, f"no '{path}' in datapack {zip_path.stem}")
        if not target.is_file():
            with zipfile.ZipFile(zip_path) as archive:
                root = archive.namelist()[0].split("/")[0]
                try:
                    info = archive.getinfo(f"{root}/{path}")
                except KeyError:
                    raise HTTPException(404, f"no '{path}' in datapack {zip_path.stem}") from None
                target.parent.mkdir(parents=True, exist_ok=True)
                partial = target.with_name(target.name + ".part")
                with archive.open(info) as src, open(partial, "wb") as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)
                partial.replace(target)
        os.utime(folder)           # in use: kept another day
        # the copies of other datapacks, a day old: gone
        for old in extracted.iterdir():
            if old != folder and old.is_dir() and time.time() - old.stat().st_mtime > 86400:
                shutil.rmtree(old, ignore_errors=True)
        return target

    @app.get("/edit/schemas")
    async def lab_schemas():
        lab = {"lab": Editor.describe_lab(seq.lab)}
        return schemas(lab)

    return editor
