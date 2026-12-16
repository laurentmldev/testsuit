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

"""The data sources and destinations declared in ``testsuit.toml``: where the Extract page reads parameters from and
writes them to, by name, with what is preconfigured and what the user fills in::

    [sources.lab-influx]               # a stable name: what the page, the API and access rules refer to
    type = "influxdbV3"                # a registered source type (SOURCE_TYPES)
    label = "Lab InfluxDB"             # shown in the page (default: the name)
    url = "http://influx:8181"         # a field given: fixed, not shown when secret, never sent by the browser
    token_file = "/run/secrets/influx" # a secret read from a file of the host (<field>_file), or token = "env:VAR"
    database = "bench"
    table = ""                         # left blank (or not given): the user fills it in
    roles = ["zoneL-data"]             # with login on ([auth]): the OIDC roles that may use it (empty: everybody)

    [destinations.lab-clickhouse]      # the same, for the outputs (DESTINATION_TYPES: the databases of data2db)
    type = "clickhouse"
    url = "clickhouse:9000"
    password_file = "secrets/ch"       # relative paths are relative to testsuit.toml
    roles_delete = ["lab-data-admin"]  # Delete DB data on it: the OIDC roles that may (not given: nobody may;
                                       # empty: whoever may use it); dropping a database or a table also needs
                                       # the admin app role, deleting parameters the editor one
    [destinations.lab-clickhouse.grafana]   # what a Grafana datasource of it gets (the Grafana tool, [grafana])
    url = "clickhouse.lab:9000"        # how Grafana reaches the database (default: the destination's url)
    user = "grafana_ro"                # a read-only user (default: the destination's)
    password_file = "secrets/ch_ro"    # its secret (token for InfluxDB; default: the destination's, with a warning)

A source or destination is only ever resolved here, by its name (resolve()): the browser sends the name and the
values of the fields left blank, never the fields declared. The listing for the page (public()) shows the fixed
fields (secrets as set or not) and the blank ones to fill. A new type registers itself with
register_source_type / register_destination_type: its kind ("database": the Database form of Extract; "files": the
file pickers), its fields, and what it needs.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from testsuit.credentials import CredentialError, resolve_secret


class SourceError(ValueError):
    """A source or destination that is not declared, wrongly declared, or not filled in enough."""


class SourceAccessError(SourceError):
    """A source or destination the user may not use (its roles, with login on)."""


@dataclass
class EntryType:
    """A type of source or destination: its fields ({key, label, hint, default, secret, list, regex, pattern}), the
    keys that must have a value (needs), and its kind."""
    type: str
    label: str
    kind: str                                   # "database" | "files"
    fields: list[dict]
    needs: list[str] = field(default_factory=list)
    extra: dict = field(default_factory=dict)   # what the type's user needs (suffix of a loader file, dbtype...)


SOURCE_TYPES: dict[str, EntryType] = {}
DESTINATION_TYPES: dict[str, EntryType] = {}


def register_source_type(entry: EntryType) -> None:
    SOURCE_TYPES[entry.type] = entry


def register_destination_type(entry: EntryType) -> None:
    DESTINATION_TYPES[entry.type] = entry


_RESERVED = {"type", "label", "roles", "roles_delete", "grafana"}
# [destinations.<name>.grafana]: what a Grafana datasource of the destination gets (testsuit.datatools.grafana)
GRAFANA_KEYS = {"url", "user", "password", "token"}       # password and token: secrets (<key>_file, env:VAR)


@dataclass
class Entry:
    """A declared source or destination, checked against its type."""
    name: str
    type: str
    label: str
    roles: list[str]
    values: dict[str, str]        # the fields declared with a value (secrets resolved later, when used)
    blank: list[str]              # the fields the user fills in
    spec: EntryType | None
    error: str | None = None
    roles_delete: list[str] | None = None   # a destination: who may delete its data (None: nobody, not declared)
    grafana: dict[str, str] = field(default_factory=dict)   # a destination: [.grafana] (secrets as file:/env:)

    def public(self) -> dict:
        """What the page shows: the fields, fixed (secrets: only whether set) or to fill."""
        fields = []
        for f in (self.spec.fields if self.spec else []):
            k = f["key"]
            item = {**f, "fixed": k in self.values}
            if k in self.values:
                item["value"] = "" if f.get("secret") else self.values[k]
            fields.append(item)
        return {"name": self.name, "label": self.label, "type": self.type, "kind": self.spec.kind if self.spec else None,
                "typeLabel": self.spec.label if self.spec else self.type, "fields": fields,
                "needs": [k for k in (self.spec.needs if self.spec else []) if k in self.blank], "error": self.error}


class Catalog:
    """The sources and destinations of one testsuit.toml (base_dir: where its relative paths start)."""

    def __init__(self, sources: dict | None = None, destinations: dict | None = None,
                 base_dir: str | os.PathLike | None = None, error: str | None = None, grafana: Any = None):
        """:param grafana: the [grafana] section (testsuit.app.config.GrafanaSettings), None: no Grafana"""
        self.base_dir = Path(base_dir) if base_dir else Path.cwd()
        self.error = error
        self.grafana = grafana
        self._raw = {"sources": dict(sources or {}), "destinations": dict(destinations or {})}

    def replace(self, other: "Catalog") -> None:
        """Take the declarations of another catalog, in place (a reloaded testsuit.toml: what holds this one follows)."""
        self.base_dir, self.error, self.grafana, self._raw = other.base_dir, other.error, other.grafana, other._raw

    @classmethod
    def from_config(cls, config) -> "Catalog":
        """The catalog of an AppConfig (testsuit.app.config)."""
        return cls(config.sources, config.destinations, config.base_dir, grafana=config.grafana)

    @classmethod
    def load(cls, path: str | os.PathLike | None = None) -> "Catalog":
        """The catalog of testsuit.toml (--config, $TESTSUIT_CONFIG, ./testsuit.toml, the user's): for a process
        without the AppConfig at hand, such as tsqd (testsuit passes it its file in $TESTSUIT_CONFIG). An invalid
        file gives an empty catalog with its error."""
        from testsuit.app.config import ConfigError, load_config
        try:
            return cls.from_config(load_config(path))
        except ConfigError as e:
            return cls(error=str(e))

    @staticmethod
    def _types(kind: str) -> dict[str, EntryType]:
        _builtins()
        return SOURCE_TYPES if kind == "sources" else DESTINATION_TYPES

    def _entry(self, kind: str, name: str, raw: Any) -> Entry:
        what = "source" if kind == "sources" else "destination"
        if not isinstance(raw, dict):
            return Entry(name, "", name, [], {}, [], None, f"{what} '{name}': a table is expected")
        typ = str(raw.get("type") or "")
        spec = self._types(kind).get(typ)
        label = str(raw.get("label") or name)
        roles = [str(r) for r in raw.get("roles") or []]
        if spec is None:
            known = ", ".join(self._types(kind)) or "none"
            return Entry(name, typ, label, roles, {}, [], None, f"{what} '{name}': unknown type '{typ}' (known: {known})")
        keys = {f["key"]: f for f in spec.fields}
        values, error = {}, None
        for k, v in raw.items():
            if k in _RESERVED or k in spec.extra.get("ignored", ()):    # org of InfluxDB 3: given before, not used
                continue
            base = k[:-5] if k.endswith("_file") else k
            if base not in keys or (k != base and not keys[base].get("secret")):
                error = f"{what} '{name}': unknown field '{k}' for type '{typ}' (fields: {', '.join(keys)})" + \
                    (": the address of a database is url, for sources and destinations alike" if k == "host" and "url" in keys else "")
                continue
            v = "" if v is None else str(v).strip()
            if not v:
                continue
            if k != base:       # <secret>_file: a file of the host, relative to testsuit.toml
                v = "file:" + str((self.base_dir / os.path.expanduser(v)).resolve())
            values[base] = v
        for k, v in values.items():
            pattern = keys[k].get("pattern")
            if pattern and not keys[k].get("secret") and not re.fullmatch(pattern, v):
                error = f"{what} '{name}': {keys[k]['label']}: {keys[k].get('hint', 'not valid')}"
        blank = [k for k in keys if k not in values]
        roles_delete = raw.get("roles_delete")
        if roles_delete is not None:
            if kind == "sources":
                error, roles_delete = f"{what} '{name}': roles_delete is for destinations only", None
            elif not isinstance(roles_delete, list):
                error, roles_delete = f"{what} '{name}': roles_delete: a list of OIDC roles is expected", None
            else:
                roles_delete = [str(r) for r in roles_delete]
        grafana: dict[str, str] = {}
        raw_grafana = raw.get("grafana")
        if raw_grafana is not None:
            if kind == "sources":
                error = f"{what} '{name}': grafana is for destinations only"
            elif not isinstance(raw_grafana, dict):
                error = f"{what} '{name}': grafana: a table is expected ([destinations.{name}.grafana])"
            else:
                for k, v in raw_grafana.items():
                    base = k[:-5] if k.endswith("_file") else k
                    if base not in GRAFANA_KEYS or (k != base and base not in ("password", "token")):
                        error = (f"{what} '{name}': grafana: unknown key '{k}' (keys: url, user, password, token, "
                                 "password_file, token_file)")
                        continue
                    v = "" if v is None else str(v).strip()
                    if v:
                        grafana[base] = "file:" + str((self.base_dir / os.path.expanduser(v)).resolve()) \
                            if k != base else v
        return Entry(name, typ, label, roles, values, blank, spec, error, roles_delete, grafana)

    def entries(self, kind: str) -> list[Entry]:
        """Every source ("sources") or destination ("destinations") declared, in the order of the file."""
        return [self._entry(kind, n, r) for n, r in self._raw[kind].items()]

    @staticmethod
    def allowed(entry: Entry, user: Any = None) -> bool:
        """Whether a user may use a source or destination (plot or extract from it, write to it): one of its roles
        (testsuit.auth: the user's OIDC roles), or no roles given. user None: the user of the request being served
        (none when login is off: everything is open)."""
        if user is None:
            try:
                from testsuit.auth import current_user
            except ImportError:     # the small edition (tsdata, no pydantic): no login, everything is open
                return True
            user = current_user()
        return not entry.roles or user is None or user.has_any(entry.roles)

    @classmethod
    def can_delete(cls, entry: Entry, user: Any = None) -> bool:
        """Whether a user may delete data of a destination (Delete DB data): it declares roles_delete, the user may
        use it (roles), and has one of the roles_delete (an empty list: anyone who may use it). Without login, a
        destination declaring roles_delete is open, as everything is. The app role needed on top (editor to delete
        parameters, admin to drop a database or a table) is checked by the tool."""
        if entry.roles_delete is None or not cls.allowed(entry, user):
            return False
        if user is None:
            from testsuit.auth import current_user
            user = current_user()
        return not entry.roles_delete or user is None or user.has_any(entry.roles_delete)

    def listing(self, kind: str, of: str | None = None, user: Any = None) -> list[dict]:
        """The sources or destinations a user may use (of: only those of that kind of type, "database" or
        "files"), as the page shows them (a destination: with deletable, whether the user may delete its data).
        The one place where access to them is filtered."""
        out = []
        for e in self.entries(kind):
            if (of is None or (e.spec and e.spec.kind == of)) and self.allowed(e, user):
                item = e.public()
                if kind == "destinations":
                    item["deletable"] = self.can_delete(e, user)
                out.append(item)
        return out

    def entry(self, kind: str, name: str, user: Any = None) -> Entry:
        """The source or destination of that name (the one lookup of a declared one)."""
        what = "source" if kind == "sources" else "destination"
        if name not in self._raw[kind]:
            names = ", ".join(self._raw[kind]) or "none declared in testsuit.toml"
            raise SourceError(f"no {what} '{name}' (known: {names})")
        e = self._entry(kind, name, self._raw[kind][name])
        if not self.allowed(e, user):
            raise SourceAccessError(f"{what} '{name}' is not open to you (it needs one of the roles "
                                    f"{', '.join(e.roles)})")
        if e.error:
            raise SourceError(e.error)
        return e

    def resolve(self, kind: str, name: str, given: dict | None = None, served: bool = False,
                needs: list[str] | None = None, user: Any = None, keep_refs: bool = False) -> tuple[Entry, dict]:
        """(the entry, its fields: those declared, then the values given for the blank ones; secrets read). A value
        given for a declared field is refused, so that nobody sets more than the declaration leaves open.
        served: in a server (tsqd), a secret given by the user as an env:/file: reference is refused (it would
        read the server's environment or files); a declared one is read. needs: the keys that must have a
        value (default: the type's). keep_refs: a secret declared as a reference (env:, file: with its absolute
        path) is returned as it is, for a loader that reads references itself."""
        e = self.entry(kind, name, user)
        keys = {f["key"]: f for f in e.spec.fields}
        given = {k: ("" if v is None else str(v).strip()) for k, v in (given or {}).items() if k in keys}
        for k, v in given.items():
            if v and k in e.values:
                raise SourceError(f"'{keys[k]['label']}' is set in testsuit.toml for '{e.label}': it cannot be changed")
        out: dict[str, Any] = {}
        for k, f in keys.items():
            v = e.values.get(k) or given.get(k) or ""
            if not v:
                continue
            if f.get("pattern") and not f.get("secret") and not re.fullmatch(f["pattern"], v):
                raise SourceError(f"{f['label']}: {f.get('hint', 'not valid')}")
            if f.get("secret"):
                from testsuit.credentials import is_reference
                if k not in e.values and served and is_reference(v):
                    raise SourceError(f"give the {f['label'].lower()} itself here (env: and file: references are "
                                      "not read in the server)")
                if keep_refs and k in e.values and is_reference(v):
                    out[k] = v
                    continue
                try:
                    v = resolve_secret(v, self.base_dir, f"{e.label}: {f['label']}")
                except CredentialError as err:
                    raise SourceError(str(err)) from err
            out[k] = v
        for k in (e.spec.needs if needs is None else needs):
            if not out.get(k):
                raise SourceError(f"'{keys[k]['label']}' is needed")
        return e, out


# ── the built-in types: the databases read by the data loaders, and those data2db writes ────────────────────

_HTTP = {"pattern": r"https?://\S+", "hint": "an address like http://localhost:8181"}
_loaded = False


def _builtins() -> None:
    """Registers the built-in types once (sources: the database loaders; destinations: DATA2DB_IMPLEMENTATIONS,
    an implementation added by a plugin with a generic form)."""
    global _loaded
    if _loaded:
        return
    _loaded = True
    for t, e in BUILTIN_SOURCES.items():
        SOURCE_TYPES.setdefault(t, e)
    from testsuit import remotefiles      # the file sources: s3, nextcloud
    remotefiles.register()
    from testsuit.datatools.data2db import DATA2DB_IMPLEMENTATIONS
    for t, e in BUILTIN_DESTINATIONS.items():
        DESTINATION_TYPES.setdefault(t, e)
    for dbtype in DATA2DB_IMPLEMENTATIONS:
        if not any(d.extra.get("dbtype") == dbtype for d in DESTINATION_TYPES.values()):
            DESTINATION_TYPES.setdefault(dbtype, EntryType(dbtype, dbtype, "database", [
                {"key": "url", "label": "URL", **_HTTP},
                {"key": "token", "label": "Token or password", "secret": True},
                {"key": "org", "label": "Organization"},
                {"key": "database", "label": "Database"},
                {"key": "table", "label": "Table"},
            ], ["url", "database", "table"], {"dbtype": dbtype}))


# the databases of the Database form of Extract, each read by the data loader (an ADatabaseFileMgr of DataFileMgrs)
# of the description files ending with its suffix (formats.py). list: "databases" or "tables", what a List button
# next to it fills it with; regex: empty means all, written '.*'. needs: to add it to the inputs; databases, tables:
# what listing the databases, and the tables of one, needs.
BUILTIN_SOURCES: dict[str, EntryType] = {
    "influxdbV3": EntryType("influxdbV3", "InfluxDB 3", "database", [
        {"key": "url", "label": "URL", "default": "http://localhost:8181", **_HTTP},
        {"key": "token", "label": "Token", "secret": True},
        {"key": "database", "label": "Database", "list": "databases"},
        {"key": "table", "label": "Table", "hint": "a regex, empty: all", "list": "tables", "regex": True},
    ], ["url", "database"], {"suffix": "influxdbV3.yml", "databases": ["url"], "tables": ["url", "database"],
                             "ignored": ["org"], "filekeys": {"url": "host"}}),
    "influxdbV2": EntryType("influxdbV2", "InfluxDB 2", "database", [
        {"key": "url", "label": "URL", "default": "http://localhost:8086", **_HTTP,
         "hint": "an address like http://localhost:8086"},
        {"key": "token", "label": "Token", "secret": True},
        {"key": "org", "label": "Organization"},
        {"key": "bucket", "label": "Bucket", "list": "databases"},
        {"key": "measurement", "label": "Measurement", "list": "tables"},
    ], ["url", "org", "bucket", "measurement"], {"suffix": "influxdbV2.yml", "databases": ["url"],
                                                 "tables": ["url", "org", "bucket"], "filekeys": {"url": "host"}}),
    "clickhouse": EntryType("clickhouse", "ClickHouse", "database", [
        # written as 'url', which may hold the port of the native protocol (9000 when not given)
        {"key": "url", "label": "Host", "default": "localhost", "pattern": r"(?:\w+://)?[^:/\s]+(?::\d+)?/?",
         "hint": "a host name, with its port when not 9000 (localhost:9000)"},
        {"key": "user", "label": "User", "default": "default"},
        {"key": "password", "label": "Password", "secret": True},
        {"key": "database", "label": "Database", "list": "databases"},
        {"key": "table", "label": "Table", "hint": "a regex, empty: all", "list": "tables", "regex": True},
    ], ["url", "database"], {"suffix": "clickhouse.yml", "databases": ["url"], "tables": ["url", "database"]}),
}

# the databases an extraction writes to: the Data2Db implementations of data2db.py (extra dbtype: its DB_TYPE; lists:
# the source type whose data loader lists its databases and tables, listkeys: its keys there where they differ), each
# field written as the key of its conf["db"], but the secret field: the token of inject_to_db. ClickHouse's 'url' may
# be host[:port]: written http://host:port (9000 when not given), as ClickhouseData2Db reads it.
BUILTIN_DESTINATIONS: dict[str, EntryType] = {
    "influxdbV3": EntryType("influxdbV3", "InfluxDB 3", "database", [
        {"key": "url", "label": "URL", "default": "http://localhost:8181", **_HTTP},
        {"key": "token", "label": "Token", "secret": True},
        {"key": "database", "label": "Database", "hint": "created when missing", "list": "databases"},
        {"key": "table", "label": "Table", "hint": "created when missing", "list": "tables"},
    ], ["url", "database", "table"], {"dbtype": "influxdb3", "lists": "influxdbV3"}),
    "influxdbV2": EntryType("influxdbV2", "InfluxDB 2", "database", [
        {"key": "url", "label": "URL", "default": "http://localhost:8086", **_HTTP,
         "hint": "an address like http://localhost:8086"},
        {"key": "token", "label": "Token", "secret": True},
        {"key": "org", "label": "Organization"},
        {"key": "database", "label": "Bucket", "hint": "created when missing", "list": "databases"},
        {"key": "table", "label": "Measurement", "list": "tables"},
    ], ["url", "org", "database", "table"], {"dbtype": "influxdb", "lists": "influxdbV2",
                                             "listkeys": {"database": "bucket", "table": "measurement"}}),
    "clickhouse": EntryType("clickhouse", "ClickHouse", "database", [
        {"key": "url", "label": "Host", "default": "localhost", "pattern": r"(?:https?://)?[^:/\s]+(?::\d+)?/?",
         "hint": "a host name, with its port when not 9000 (localhost:9000)"},
        {"key": "user", "label": "User", "default": "default"},
        {"key": "password", "label": "Password", "secret": True},
        {"key": "database", "label": "Database", "hint": "created when missing", "list": "databases"},
        {"key": "table", "label": "Table", "hint": "created when missing, its missing columns added", "list": "tables"},
        {"key": "timestampColumn", "label": "Timestamp column", "default": "ts"},
    ], ["url", "database", "table"], {"dbtype": "clickhouse", "lists": "clickhouse"}),
}

