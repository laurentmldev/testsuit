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


"""The Grafana datasources of the databases data2db writes ([grafana] of testsuit.toml; the Grafana datasource tool
of the Tools tab, and the Create a Grafana datasource option of Extract).

- **One datasource per database** of a destination: the table is picked in each panel's query.
- **No duplicates**: a datasource gets a uid made from what it reads (its Grafana type, the database server as
  Grafana reaches it, the database): datasource_uid(). Before creating one, that uid is looked up in the
  organization, then its datasources are scanned for one reading the same database (one made by hand): found, it
  is the one to use, nothing is created.
- **Names**: ``<project> - <title>`` with an optional `` - <YYYY_MM_DD>``, read back by parse_name() to offer the
  projects and titles already there.
- **Credentials**: Grafana gets the read-only credential of ``[destinations.<name>.grafana]``; without one, the
  destination's own (declared in testsuit.toml), which may write: the page warns the admins.

The payloads (build_datasource) follow the datasource schema of Grafana's API (POST /api/datasources), per
dbtype of data2db: InfluxDB 2 and 3 through Grafana's InfluxDB plugin (InfluxQL, the token as password),
ClickHouse through grafana-clickhouse-datasource (native protocol). A plugin may add one with
register_datasource_builder.
"""
from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from datetime import date as Date
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from testsuit.credentials import CredentialError, resolve_secret


class GrafanaError(ValueError):
    """Grafana cannot be reached, refuses the call, or a datasource is not valid."""


# ── names ───────────────────────────────────────────────────────────────────────────────────────────────
SEP = " - "
DATE_RE = re.compile(r"\d{4}_\d{2}_\d{2}")
MAX_PART = 64


def check_part(value: Any, what: str) -> str:
    """A project or a title as it goes into a name: trimmed, 1 to 64 characters, without ' - ' nor control
    characters."""
    v = re.sub(r"\s+", " ", str(value or "")).strip()
    if not v:
        raise GrafanaError(f"give the {what}")
    if len(v) > MAX_PART:
        raise GrafanaError(f"the {what} is too long ({len(v)} characters, at most {MAX_PART})")
    if SEP.strip() in v.split() or SEP in v or re.search(r"[\x00-\x1f\x7f]", v):
        raise GrafanaError(f"the {what} cannot hold ' - ' (it separates the parts of the name) nor control characters")
    return v


def check_date(value: Any) -> str | None:
    """The optional date of a name: YYYY_MM_DD (YYYY-MM-DD is taken too), a real date; empty: None."""
    v = str(value or "").strip().replace("-", "_")
    if not v:
        return None
    if not DATE_RE.fullmatch(v):
        raise GrafanaError(f"the date '{value}' is not YYYY_MM_DD")
    try:
        Date(*(int(x) for x in v.split("_")))
    except ValueError:
        raise GrafanaError(f"the date '{value}' does not exist") from None
    return v


def make_name(project: Any, title: Any, date: Any = None) -> str:
    """The normalized name: '<project> - <title>', then ' - <YYYY_MM_DD>' when a date is given."""
    d = check_date(date)
    return SEP.join([check_part(project, "project"), check_part(title, "title")] + ([d] if d else []))


def parse_name(name: str) -> tuple[str, str, str | None] | None:
    """(project, title, date or None) of a normalized name; None for a name that does not follow it."""
    parts = str(name).split(SEP)
    if len(parts) == 3 and not DATE_RE.fullmatch(parts[2]):
        return None
    if len(parts) not in (2, 3) or not all(p.strip() == p and p for p in parts[:2]):
        return None
    return parts[0], parts[1], parts[2] if len(parts) == 3 else None


def projects_of(datasources: list[dict]) -> dict:
    """{projects: [{name, titles: [{name, dates: [...], undated: bool}]}], others: how many names do not follow
    the convention}: what the pickers offer, from the datasources of an organization."""
    tree: dict[str, dict[str, set]] = {}
    others = 0
    for ds in datasources:
        parsed = parse_name(ds.get("name") or "")
        if parsed is None:
            others += 1
            continue
        project, title, date = parsed
        tree.setdefault(project, {}).setdefault(title, set()).add(date or "")
    return {"projects": [{"name": p, "titles": [{"name": t, "dates": sorted(d - {""}, reverse=True), "undated": "" in d}
                                                for t, d in sorted(titles.items(), key=lambda x: x[0].lower())]}
                         for p, titles in sorted(tree.items(), key=lambda x: x[0].lower())],
            "others": others}


# ── the datasource of a database ─────────────────────────────────────────────────────────────────────────

def _host_port(url: str, default_port: int | None = None) -> tuple[str, int | None]:
    u = urlsplit(url if "://" in url else "//" + url)
    try:
        port = u.port
    except ValueError:
        raise GrafanaError(f"'{url}': not a valid address") from None
    if not u.hostname:
        raise GrafanaError(f"'{url}': no host in it")
    return u.hostname.lower(), port or default_port


def _base() -> dict:
    """The skeleton of a datasource (POST /api/datasources); readOnly: not editable in Grafana's UI (it does not make
    the database access read-only: the credential does)."""
    return {"name": None, "uid": None, "type": None, "access": "proxy", "url": "", "user": "", "database": "",
            "basicAuth": False, "withCredentials": False, "isDefault": False, "jsonData": {}, "secureJsonData": {},
            "readOnly": True}


def _influx(target: dict) -> dict:
    data = _base()
    data.update(type="influxdb", url=target["url"].rstrip("/"), user=target.get("user") or "")
    data["jsonData"] = {"dbName": target["database"], "httpMode": "POST", "timeInterval": "1ms",
                        "tlsSkipVerify": False}
    if target.get("secret"):
        data["secureJsonData"] = {"password": target["secret"]}
    return data


def _clickhouse(target: dict) -> dict:
    host, port = _host_port(target["url"], 9000)
    data = _base()
    data["type"] = "grafana-clickhouse-datasource"
    data["jsonData"] = {"configMode": "classic", "host": host, "port": port, "protocol": "native", "secure": False,
                        "username": target.get("user") or "default", "defaultDatabase": target["database"],
                        "dialTimeout": "10", "queryTimeout": "60", "validateSql": True}
    if target.get("secret"):
        data["secureJsonData"] = {"password": target["secret"]}
    return data


# dbtype of data2db -> the payload of a datasource reading target {url, user, secret, database}
DATASOURCE_BUILDERS: dict[str, Callable[[dict], dict]] = {"influxdb": _influx, "influxdb3": _influx,
                                                          "clickhouse": _clickhouse}


def register_datasource_builder(dbtype: str, build: Callable[[dict], dict]) -> None:
    DATASOURCE_BUILDERS[dbtype] = build


def reads(ds: dict) -> tuple[str, str, str] | None:
    """(Grafana type, server as host:port, database) a datasource reads (ours or one made by hand), None when it
    cannot be told."""
    j = ds.get("jsonData") or {}
    typ = str(ds.get("type") or "")
    try:
        if typ == "grafana-clickhouse-datasource":
            host, port = (str(j.get("host") or "").lower(), j.get("port") or 9000)
            if not host:
                host, port = _host_port(str(j.get("server") or ds.get("url") or ""), 9000)
            database = j.get("defaultDatabase") or ds.get("database") or ""
        else:
            if not ds.get("url"):
                return None
            host, port = _host_port(str(ds["url"]))
            database = j.get("dbName") or j.get("defaultBucket") or ds.get("database") or ""
    except GrafanaError:
        return None
    if not database:
        return None
    return typ, f"{host}:{port or ''}", str(database)


def datasource_uid(payload: dict) -> str:
    """The uid of the datasource of a payload: the same for the same database read from the same server, whoever
    creates it (Grafana's uids: at most 40 letters, digits, - and _)."""
    key = reads(payload)
    if key is None:
        raise GrafanaError("cannot tell which database the datasource reads")
    return "ts-" + hashlib.sha256("|".join(key).encode()).hexdigest()[:32]


def build_datasource(dbtype: str, target: dict) -> dict:
    """The payload (with its uid, without its name) of a datasource reading target {url, user, secret, database}
    of a destination of that dbtype."""
    build = DATASOURCE_BUILDERS.get(dbtype)
    if build is None:
        raise GrafanaError(f"no Grafana datasource for the databases of type '{dbtype}'")
    payload = build(target)
    payload["uid"] = datasource_uid(payload)
    return payload


# ── Grafana's API ─────────────────────────────────────────────────────────────────────────────────────────

class Grafana:
    """The Grafana of [grafana] (testsuit.app.config.GrafanaSettings): a server admin (user and password: any
    organization, picked by X-Grafana-Org-Id), else a service-account token (its own organization only)."""

    def __init__(self, settings: Any, base_dir: str | Path | None = None,
                 transport: httpx.BaseTransport | None = None):
        self.settings = settings
        self.base_dir = Path(base_dir) if base_dir else Path.cwd()
        self.admin = bool(settings.user)
        try:
            if self.admin:
                ref = ("file:" + settings.password_file) if settings.password_file else settings.password
                self._auth: Any = (settings.user, resolve_secret(ref, self.base_dir, "grafana.password"))
                self._headers = {}
            else:
                ref = ("file:" + settings.token_file) if settings.token_file else settings.token
                self._auth = None
                self._headers = {"Authorization": f"Bearer {resolve_secret(ref, self.base_dir, 'grafana.token')}"}
        except CredentialError as e:
            raise GrafanaError(str(e)) from e
        ca = None
        if settings.ca_file:
            ca = Path(settings.ca_file).expanduser()
            ca = str(ca if ca.is_absolute() else self.base_dir / ca)
        self._http = httpx.Client(base_url=settings.url, verify=ca or True, timeout=settings.timeout,
                                  transport=transport, auth=self._auth, headers=self._headers)
        self._org_ids: dict[str, int] = {}

    def close(self) -> None:
        self._http.close()

    def _call(self, method: str, path: str, org_id: int | None = None, **kw) -> httpx.Response:
        headers = {"X-Grafana-Org-Id": str(org_id)} if org_id is not None and self.admin else {}
        try:
            r = self._http.request(method, path, headers=headers, **kw)
        except httpx.HTTPError as e:
            raise GrafanaError(f"Grafana ({self.settings.url}) cannot be reached: {e}") from e
        if r.status_code in (401, 403):
            raise GrafanaError(f"Grafana refuses the credential of [grafana] (HTTP {r.status_code}): "
                               f"{self._message(r)}")
        return r

    @staticmethod
    def _message(r: httpx.Response) -> str:
        try:
            return str(r.json().get("message") or r.text)[:300]
        except ValueError:
            return r.text[:300]

    def _json(self, r: httpx.Response, what: str) -> Any:
        if r.status_code >= 400:
            raise GrafanaError(f"Grafana: {what}: HTTP {r.status_code}: {self._message(r)}")
        try:
            return r.json()
        except ValueError as e:
            raise GrafanaError(f"Grafana: {what}: not JSON") from e

    def org_id(self, key: str) -> int:
        """The id of the organization [grafana.orgs.<key>] (its id, else found by its name)."""
        if key in self._org_ids:
            return self._org_ids[key]
        org = self.settings.orgs[key]
        name = org.name or key
        if self.admin:
            oid = org.id if org.id is not None else \
                self._json(self._call("GET", f"/api/orgs/name/{quote(name, safe='')}"), f"organization '{name}'")["id"]
        else:            # a service account: its own organization only
            mine = self._json(self._call("GET", "/api/org"), "the organization of the token")
            if (org.id is not None and mine.get("id") != org.id) or (org.id is None and mine.get("name") != name):
                raise GrafanaError(f"the token of [grafana] is of the organization '{mine.get('name')}' (id "
                                   f"{mine.get('id')}), not '{name}': a service account creates datasources in its "
                                   "own organization only (use a server admin: user and password_file)")
            oid = mine["id"]
        self._org_ids[key] = int(oid)
        return self._org_ids[key]

    def datasources(self, org_id: int) -> list[dict]:
        return list(self._json(self._call("GET", "/api/datasources", org_id), "the datasources") or [])

    def by_uid(self, org_id: int, uid: str) -> dict | None:
        r = self._call("GET", f"/api/datasources/uid/{quote(uid, safe='')}", org_id)
        return None if r.status_code == 404 else self._json(r, f"the datasource {uid}")

    def find(self, org_id: int, payload: dict) -> dict | None:
        """The datasource of the organization reading the database of payload: by its uid, else one made by hand
        reading the same database of the same server."""
        found = self.by_uid(org_id, payload["uid"])
        if found:
            return found
        key = reads(payload)
        return next((ds for ds in self.datasources(org_id) if reads(ds) == key), None)

    def create(self, org_id: int, payload: dict) -> dict:
        r = self._call("POST", "/api/datasources", org_id, json=payload)
        if r.status_code == 409:
            raise GrafanaError(f"Grafana refuses '{payload['name']}': {self._message(r)}")
        out = self._json(r, f"creating '{payload['name']}'")
        return out.get("datasource") or {**payload, "id": out.get("id")}

    def link(self, org_id: int, uid: str) -> str:
        """Where a user opens the datasource in Grafana."""
        return f"{self.settings.public_url or self.settings.url}/connections/datasources/edit/{uid}?orgId={org_id}"
