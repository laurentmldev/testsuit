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

"""What each app role may do, route by route, checked on the server (README, "Login and app roles").

Every route of the testsuit server, of the exploit mode and of tsqd has a line in the tables below: the lowest
role allowed. A route without one is refused (403), whoever asks: a new route is closed until it is classified
(tests/auth_t.py checks that every route has one). On top of the route:

- ``files``: a guest reads the files of a run, a session or a report, but no data file (HDF5, CSV, TDMS, MDF...,
  archives): those are for editors, as is any download (``?download=true``) and a results zip;
- ``lab``: a change in an Editor session of the lab repository needs the admin role (editors edit the tests
  workspaces, not the lab);
- workspaces: adding, removing or downloading one is an editor's route, and the route itself checks the rest
  (testsuit.auth.owner_for, check_manages_workspace): a shared workspace needs the admin role, a personal one is
  its owner's (and the admins'); a personal workspace, and the editing sessions on it, are seen by them only;
- the data sources and destinations check their own ``roles`` (testsuit.datasources), with the user of the
  request (current_user()).
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Awaitable, Callable

from starlette.responses import JSONResponse

from testsuit.auth import ROLES, User, rank, set_current_user

log = logging.getLogger("testsuit.auth")

OPEN = "open"        # no login needed (the login itself, the health of tsqd, the logo)
LOGGED = "login"     # any user logged in, with an app role or not (who am I)
LEVELS = (OPEN, LOGGED, *ROLES)

# ── the routes ──────────────────────────────────────────────────────────
# method(s)  path (FastAPI's, {path} spans several segments)  lowest role  [flags]

# the criteria editor, exploit_runner, Plot and Extract: in the exploit mode (/x) and in tsqd's Editor
CRITERIA = """
GET     /criteria                                   guest
GET     /criteria/describe                          guest
GET     /criteria/files/{path}                      guest
PUT     /criteria/files/{path}                      editor  lab
GET     /criteria/version/{path}                    guest
GET     /criteria/raw/{path}                        guest   files
POST    /criteria/lint                              guest
POST    /criteria/runner/lint                       guest
POST    /criteria/search                            guest
POST    /criteria/keys                              guest
POST    /criteria/params                            guest
POST    /criteria/utests/jobs                       guest
GET     /criteria/utests/jobs/{job}                 guest
POST    /criteria/utests/jobs/{job}/stop            guest
GET     /criteria/utests/jobs/{job}/files/{path}    guest   files
POST    /criteria/utests/last                       guest
"""

EXPLOIT = """
GET     /exploit                                    guest
GET     /exploit/browse                             guest
GET     /exploit/testdef                            guest
GET     /exploit/config                             guest
POST    /exploit/find                               guest
POST    /exploit/keys                               guest
GET     /exploit/runs                               guest
POST    /exploit/runs                               guest
GET     /exploit/runs/{run_id}                      guest
POST    /exploit/runs/{run_id}/stop                 guest
GET     /exploit/runs/{run_id}/files/{path}         guest   files
GET     /exploit/runs/{run_id}/archive              editor
POST    /exploit/runs/{run_id}/open                 guest
GET     /plot/plotly.js                             guest
POST    /plot/sources                               guest
GET     /plot/readable                              guest
POST    /plot/figure                                guest
GET     /plot/live                                  guest
POST    /plot/live                                  guest
POST    /plot/live/detail                           guest
POST    /plot/export/html                           editor
POST    /plot/export/csv                            editor
GET     /extract/info                               guest
GET     /extract/sources                            guest
GET     /extract/outputs                            guest
POST    /extract/database                           editor
POST    /extract/database/list                      editor
GET     /extract/dblog/{trace}                      editor
POST    /extract/check                              guest
POST    /extract/rename                             guest
POST    /extract/inspect                            guest
POST    /extract/start                              editor
POST    /extract/jobfile                            guest
POST    /extract/batch/read                         editor
POST    /extract/batch                              editor
GET     /extract/batch/{batch_id}                   guest
POST    /extract/batch/{batch_id}/stop              guest
POST    /extract/{job_id}/stop                      guest
GET     /extract/{job_id}                           guest
GET     /tools                                      guest
GET     /tools/delete/destinations                  editor
POST    /tools/delete/list                          editor
GET     /tools/dblog/{trace}                        editor
POST    /tools/delete                               editor
GET     /tools/grafana                              editor
POST    /tools/grafana/projects                     editor
POST    /tools/grafana/databases                    editor
POST    /tools/grafana/lookup                       editor
POST    /tools/grafana                              editor
GET     /extract/{job_id}/download                  editor
POST    /extract/{job_id}/reveal                    editor
GET     /sources                                    guest
GET     /sources/{name}/browse                      guest
POST    /sources/{name}/find                        guest
POST    /sources/{name}/sync                        guest
GET     /sources/sync/{job_id}                      guest
"""

def _under(prefix: str, table: str, first: tuple[str, ...]) -> str:
    """The lines of a table whose path starts with one of first, under a prefix."""
    return "\n".join(re.sub(r"^(\S+\s+)/", rf"\1{prefix}/", line) for line in table.strip().splitlines()
                     if line.split() and line.split()[1].startswith(first))


# the exploit mode: its workspaces (POST /workspaces: a shared one needs the admin role, a personal one the editor
# role; DELETE: a shared one, admins; a personal one, its owner and admins; checked by the routes themselves)
# git on a workspace's folder (gitfolder.py): pull and push with the user's own credentials
GIT = """
GET     /git/status                                 guest
GET     /git/diff                                   guest   files
POST    /git/revert                                 editor
POST    /git/pull                                   editor
POST    /git/push                                   editor
"""

EXPLOIT_APP = CRITERIA + EXPLOIT + GIT + _under("/w/{ws}", CRITERIA + EXPLOIT + GIT, ("/criteria", "/exploit", "/git")) + """
GET     /mode                                       guest
GET     /plugins                                    guest
GET     /config                                     guest
GET     /folders                                    guest
POST    /folder                                     admin
GET     /workspaces                                 guest
POST    /workspaces                                 editor
DELETE  /workspaces/{ws_id}                         editor
"""

TSQD = EXPLOIT + """
GET     /health                                     open
GET     /events                                     guest
GET     /docs                                       guest
GET     /openapi.json                               guest
GET     /redoc                                      guest
GET     /docs/oauth2-redirect                       guest
GET     /config                                     editor
GET     /plugins                                    guest
GET     /logs                                       editor
GET     /queue                                      guest
GET     /runs                                       guest
POST    /runs                                       editor
GET     /runs/{run_id}                              guest
PATCH   /runs/{run_id}                              editor
GET     /runs/{run_id}/review                       guest
POST    /runs/{run_id}/review                       editor
GET     /runs/{run_id}/report                       guest
GET     /runs/{run_id}/description                  guest
POST    /runs/{run_id}/export                       editor
GET     /runs/{run_id}/issues                       guest
POST    /runs/{run_id}/issues                       editor
POST    /runs/{run_id}/issues/draft                 editor
GET     /runs/{run_id}/issues/search                guest
GET     /runs/{run_id}/exploit/{step}/report        guest
GET     /runs/{run_id}/requirements                 guest
GET     /runs/{run_id}/requirements/report          guest
GET     /runs/{run_id}/pipeline                     guest
GET     /runs/{run_id}/resources                    guest
GET     /runs/{run_id}/steps/{step}/command         guest
POST    /runs/{run_id}/cancel                       editor
POST    /runs/{run_id}/retry                        editor
POST    /runs/{run_id}/manual/{step}                editor
POST    /runs/{run_id}/control                      editor
POST    /runs/{run_id}/steps/{step}/{action}        editor
POST    /runs/{run_id}/rerun                        editor
POST    /runs/{run_id}/repost                       editor
POST    /runs/{run_id}/kill                         editor
GET     /runs/{run_id}/logs                         guest
GET     /runs/{run_id}/logs/{step}                  guest
GET     /runs/{run_id}/files                        guest   files
GET     /runs/{run_id}/files/{path}                 guest   files
GET     /campaigns                                  guest
POST    /campaigns                                  editor
GET     /campaigns/{campaign_id}                    guest
GET     /campaigns/{campaign_id}/report             guest
GET     /campaigns/{campaign_id}/requirements       guest
GET     /campaigns/{campaign_id}/requirements/report guest
GET     /campaigns/{campaign_id}/review             guest
POST    /campaigns/{campaign_id}/review             editor
POST    /campaigns/{campaign_id}/export             editor
POST    /campaigns/{campaign_id}/{command}          editor
GET     /exports/{job_id}                           editor
POST    /exports/{job_id}/cancel                    editor
GET     /exports/{job_id}/download                  editor
GET     /reports/sections                           guest
GET     /issues/bindings                            guest
POST    /issues/bindings/{binding_id}/unbind        editor
GET     /issues/workspaces                          guest
GET     /issues/search                              guest
GET     /issues/pins                                guest
POST    /issues/pins                                editor
POST    /issues/pins/{pin_id}/unpin                 editor
GET     /stages                                     guest
POST    /stages/{name}/{action}                     editor
GET     /components                                 guest
GET     /components/{name}/probe                    guest
GET     /components/{name}/issues                   guest
GET     /components/{name}/commands                 guest
POST    /components/{name}/commands                 guest
POST    /components/{name}/commands/{command}       editor
POST    /components/{name}/connection               editor
POST    /components/{name}/{action}                 editor
POST    /selftest                                   editor
GET     /lab                                        guest
GET     /lab/changes                                guest
GET     /lab/view                                   guest
GET     /lab/layout                                 guest
PUT     /lab/layout                                 admin
GET     /lab/icons/{name}                           guest
POST    /lab/probe                                  editor
POST    /lab/reload                                 admin
GET     /edit                                       guest
GET     /edit/schemas                               guest
GET     /edit/testplan/sections                     guest
POST    /edit/reachability                          editor
POST    /edit/repositories                          editor
DELETE  /edit/repositories/{repo_id}                editor
GET     /edit/repositories/{repo_id}/status         guest
GET     /edit/repositories/{repo_id}/diff           guest
POST    /edit/repositories/{repo_id}/revert         editor
GET     /edit/repositories/{repo_id}/archive        editor
POST    /edit/repositories/{repo_id}/pull           editor
GET     /edit/runs/{run_id}/testdef                 guest
POST    /edit/sessions                              guest
GET     /edit/sessions/{sid}                        guest
DELETE  /edit/sessions/{sid}                        guest
GET     /edit/sessions/{sid}/files                  guest
GET     /edit/sessions/{sid}/files/{path}           guest
PUT     /edit/sessions/{sid}/files/{path}           editor  lab
DELETE  /edit/sessions/{sid}/files/{path}           editor  lab
GET     /edit/sessions/{sid}/version/{path}         guest
POST    /edit/sessions/{sid}/upload/{path}          editor  lab
GET     /edit/sessions/{sid}/raw/{path}             guest   files
POST    /edit/sessions/{sid}/rename                 editor  lab
POST    /edit/sessions/{sid}/rename_references      editor  lab
GET     /edit/sessions/{sid}/context                guest
GET     /edit/sessions/{sid}/requirements           guest
GET     /edit/sessions/{sid}/requirements/progress  guest
GET     /edit/sessions/{sid}/requirements/search    guest
GET     /edit/sessions/{sid}/requirements/item      guest
GET     /edit/sessions/{sid}/requirements/report    guest
POST    /edit/sessions/{sid}/requirements/test      editor
GET     /edit/sessions/{sid}/issues                 guest
GET     /edit/sessions/{sid}/issues/list            guest
POST    /edit/sessions/{sid}/issues/test            editor
GET     /edit/sessions/{sid}/schemas                guest
POST    /edit/sessions/{sid}/validate               guest
POST    /edit/sessions/{sid}/flatten                guest
POST    /edit/sessions/{sid}/palette                guest
POST    /edit/sessions/{sid}/keys                   guest
POST    /edit/sessions/{sid}/slot_keys              guest
POST    /edit/sessions/{sid}/eval_key               guest
POST    /edit/sessions/{sid}/preview                guest
POST    /edit/sessions/{sid}/synthesis              guest
POST    /edit/sessions/{sid}/description            guest
GET     /edit/sessions/{sid}/testplan               guest
POST    /edit/sessions/{sid}/exploit_keys           guest
POST    /edit/sessions/{sid}/run_problems           guest
POST    /edit/sessions/{sid}/versions               editor
POST    /edit/sessions/{sid}/datasets               guest
POST    /edit/sessions/{sid}/baseline               editor  lab
POST    /edit/sessions/{sid}/datapack               editor
POST    /edit/sessions/{sid}/datapack/jobs          editor
GET     /edit/sessions/{sid}/datapack/jobs/{job}    guest
POST    /edit/sessions/{sid}/datapack/jobs/{job}/stop editor
GET     /edit/sessions/{sid}/datapack/{name}        guest
GET     /edit/sessions/{sid}/datapack/{name}/files/{path} guest files
POST    /edit/sessions/{sid}/datapack/{name}/submit editor
POST    /edit/sessions/{sid}/campaign/synthesis     guest
POST    /edit/sessions/{sid}/campaign/jobs          editor
POST    /edit/sessions/{sid}/campaign/{name}/submit editor
GET     /edit/sessions/{sid}/campaign/{name}/files/{path} guest files
GET     /edit/sessions/{sid}/diff                   guest
POST    /edit/sessions/{sid}/push                   editor  lab
POST    /edit/sessions/{sid}/rebase                 editor  lab
GET     /plot/runs/{run_id}/{path}                  guest
GET     /plot/datapacks/{sid}/{name}/{path}         guest
""" + "\n".join(re.sub(r"^(\S+\s+)/criteria", r"\1/edit/sessions/{sid}/criteria", line)
                for line in CRITERIA.strip().splitlines())

# the testsuit server itself (/x and /seq: the tables above, under their prefix)
APP = """
GET     /                                           open
GET     /ui/{path}                                  open
GET     /ui                                         open
GET     /app/logo{suffix}                           open
GET     /app/splash{suffix}                         open
GET     /app/home/{name}                            login
GET     /app/auth/login                             open
GET     /app/auth/callback                          open
GET,POST /app/auth/logout                           open
GET     /app/auth/me                                login
GET     /app/info                                   login
GET     /app/config                                 editor
GET     /app/config/changed                         editor
POST    /app/config/reload                          admin
GET     /app/plugins                                guest
GET     /app/about                                  guest
POST    /app/stop                                   admin
GET     /app/log                                    admin
GET     /app/sequencer/log                          admin
POST    /app/sequencer/restart                      admin
"""

# files a guest may read (the others, the data files, are for editors): by their suffix
DATA_SUFFIXES = {".zip", ".gz", ".tgz", ".tar", ".7z", ".bz2", ".xz", ".parquet", ".feather", ".arrow", ".pkl",
                 ".pickle", ".npy", ".npz", ".mat", ".xls", ".xlsx", ".db", ".sqlite", ".bin", ".raw"}
TEXT_SUFFIXES = {".txt", ".log"}        # in the CSV format's extensions, but mostly logs: readable by guests


def is_data_file(path: str) -> bool:
    """Whether a file holds test data (a guest gets none): a format of the data loaders, or an archive."""
    from testsuit.datatools.DataFileMgrs import formats
    name = PurePosixPath(path).name
    suffix = PurePosixPath(name).suffix.lower()
    if suffix in TEXT_SUFFIXES:
        return False
    return suffix in DATA_SUFFIXES or formats.find_file_format(name) is not None


@dataclass
class Rule:
    methods: frozenset[str]
    template: str
    level: str
    flags: frozenset[str] = frozenset()
    regex: re.Pattern = field(default=None, repr=False)
    weight: int = 0

    @classmethod
    def of(cls, methods: str, template: str, level: str, flags: frozenset[str]) -> "Rule":
        if level not in LEVELS:
            raise ValueError(f"{template}: unknown level '{level}'")
        parts, pos = [], 0
        for m in re.finditer(r"\{(\w+)\}", template):
            parts.append(re.escape(template[pos:m.start()]))
            parts.append(f"(?P<{m[1]}>.+)" if m[1] == "path" else f"(?P<{m[1]}>[^/]+)")
            pos = m.end()
        parts.append(re.escape(template[pos:]))
        literal = len(re.sub(r"\{\w+\}", "", template))
        ms = frozenset(m.strip().upper() for m in methods.split(","))
        if "GET" in ms:
            ms |= {"HEAD"}
        return cls(ms, template, level, flags, re.compile("".join(parts) + "/?"), literal)


class Table:
    """The rules of one app, under a path prefix."""

    def __init__(self, text: str, prefix: str = "") -> None:
        self.rules: list[Rule] = []
        for line in text.strip().splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            methods, template, level, *flags = line.split()
            self.rules.append(Rule.of(methods, prefix + template, level, frozenset(flags)))

    def find(self, method: str, path: str) -> tuple[Rule, dict] | None:
        best = None
        for rule in self.rules:
            if method not in rule.methods and method != "OPTIONS":
                continue
            m = rule.regex.fullmatch(path)
            if m and (best is None or rule.weight > best[0].weight):
                best = (rule, m.groupdict())
        return best

    def templates(self) -> set[tuple[str, str]]:
        return {(m, r.template) for r in self.rules for m in r.methods if m != "HEAD"}


def _truthy(value: str | None) -> bool:
    return (value or "").lower() in ("1", "true", "yes", "on")


@dataclass
class Decision:
    allowed: bool
    status: int = 200
    detail: str = ""
    needed: str | None = None


def decide(rule: Rule | None, params: dict, query: dict, method: str, user: User | None,
           lab_session: Callable[[str], bool] | None = None) -> Decision:
    """Whether user may make this request (rule: the route's line, None for a route not classified)."""
    if rule is None:
        return Decision(False, 403, "this route has no permission declared (testsuit.auth.guard): refused")
    if rule.level == OPEN:
        return Decision(True)
    if user is None:
        return Decision(False, 401, "log in first")
    if rule.level == LOGGED:
        return Decision(True)
    needed = rule.level
    if _truthy(query.get("download")) and rank(needed) < rank("editor"):
        needed = "editor"
    if "files" in rule.flags and rank(needed) < rank("editor"):
        path = params.get("path") or ""
        if (path and is_data_file(path)) or (_truthy(query.get("results")) and not _truthy(query.get("list"))):
            needed = "editor"
    if "lab" in rule.flags and method not in ("GET", "HEAD") and lab_session and params.get("sid") \
            and lab_session(params["sid"]):
        needed = "admin"
    if user.role is None:
        return Decision(False, 403, f"{user.username} has none of the OIDC roles of testsuit's app roles", needed)
    if not user.can(needed):
        return Decision(False, 403, f"this needs the {needed} role ({user.username} is {user.role})", needed)
    return Decision(True)


Authenticate = Callable[[dict], Awaitable[User | None]]


class Guard:
    """ASGI middleware: the user of each request (authenticate), then its rule; the user set for the route
    (current_user(), scope["state"]["user"]). tables: [(prefix, Table)], the longest prefix first."""

    def __init__(self, app, tables: list[Table], authenticate: Authenticate, route_path: Callable[[dict], str],
                 lab_session: Callable[[str], bool] | None = None, name: str = "testsuit") -> None:
        self.app, self.tables, self.authenticate = app, tables, authenticate
        self.route_path, self.lab_session, self.name = route_path, lab_session, name

    def find(self, method: str, path: str):
        for table in self.tables:
            found = table.find(method, path)
            if found:
                return found
        return None

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        from urllib.parse import parse_qsl
        method = scope.get("method", "GET")
        path = self.route_path(scope)
        found = self.find(method, path)
        rule, params = found if found else (None, {})
        query = dict(parse_qsl(scope.get("query_string", b"").decode("latin-1")))
        try:
            user = await self.authenticate(scope) if rule is None or rule.level != OPEN else None
        except AuthRefused as e:
            return await self.refuse(scope, receive, send, e.status, e.detail, None, method, path)
        decision = decide(rule, params, query, method, user, self.lab_session)
        if not decision.allowed:
            return await self.refuse(scope, receive, send, decision.status, decision.detail, user, method, path)
        if user is not None:
            scope.setdefault("state", {})["user"] = user
            if method not in ("GET", "HEAD", "OPTIONS"):
                log.info(f"{self.name}: {user.username} ({user.role}) {method} {path}")
        token = set_current_user(user)
        try:
            await self.app(scope, receive, send)
        finally:
            from testsuit.auth import _current
            _current.reset(token)

    async def refuse(self, scope, receive, send, status, detail, user, method, path):
        who = f"{user.username} ({user.role})" if user else "anonymous"
        log.warning(f"{self.name}: refused {status} {who} {method} {path}: {detail}")
        headers = {"WWW-Authenticate": 'Bearer realm="testsuit"'} if status == 401 else None
        await JSONResponse({"detail": detail}, status_code=status, headers=headers)(scope, receive, send)


class AuthRefused(Exception):
    """authenticate() refuses the request outright (a bearer token that is not valid, a missing CSRF header)."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status, self.detail = status, detail
