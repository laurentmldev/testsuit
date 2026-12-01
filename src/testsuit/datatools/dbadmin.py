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

"""What the Delete DB data tool lists and deletes in the databases data2db writes (DATA2DB_IMPLEMENTATIONS), one
DbAdmin per type, on the conf["db"] of data2db (url, org, user, database, table...) and its token or password.

Each type says what its database can delete (CAPS), since they differ:

- ClickHouse: everything. A parameter is a column: without a time range it is dropped (ALTER TABLE ... DROP
  COLUMN); within one, its values are set to NULL (the column made Nullable first), then the rows left without
  any value in the range are deleted. A time range of the whole table: DELETE FROM ... WHERE (lightweight delete).
- InfluxDB 2: a bucket, or a measurement (all its data, or within a time range: the delete API, to the
  nanosecond). No single field: its delete predicates refuse _field.
- InfluxDB 3 (Core): a database or a table only; it deletes no points nor columns.

The time range is in nanoseconds since 1970 (processing.parse_instant_ns), both bounds included.
"""
from __future__ import annotations

from abc import ABC
from datetime import datetime, timedelta, timezone

from testsuit.datatools import dblog

# what each kind of deletion is: database, table (all of it), params (all their data), paramsRange (within a time
# range), range (every parameter of a table within a time range)
NO_CAPS = {"database": False, "table": False, "params": False, "paramsRange": False, "range": False}
NS_MIN, NS_MAX = -(2 ** 63) + 1, 2 ** 63 - 2      # InfluxDB's range of times


class DbAdminError(ValueError):
    """A deletion the database cannot make, or that failed."""


class DbAdmin(ABC):
    DB_TYPE = ""
    CAPS: dict = NO_CAPS
    NOTE = ""           # what the page says of the limits of the type

    def __init__(self, conf: dict, token: str | None):
        self.conf, self.token = conf, token
        dblog.hide(token, conf.get("password"))

    def list_databases(self) -> list[str]:
        raise DbAdminError("listing is not available for this type")

    def list_tables(self, database: str) -> list[str]:
        raise DbAdminError("listing is not available for this type")

    def list_params(self, database: str, table: str) -> list[str]:
        return []

    def drop_database(self, database: str) -> str:
        raise DbAdminError("this database cannot drop a database")

    def drop_table(self, database: str, table: str) -> str:
        raise DbAdminError("this database cannot drop a table")

    def delete_params(self, database: str, table: str, params: list[str], lo: int | None, hi: int | None) -> str:
        raise DbAdminError("this database cannot delete single parameters")

    def delete_range(self, database: str, table: str, lo: int | None, hi: int | None) -> str:
        raise DbAdminError("this database cannot delete within a time range")


def rfc3339(ns: int) -> str:
    """A time in nanoseconds since 1970 as RFC 3339 with its nanoseconds, UTC."""
    sec, frac = divmod(int(ns), 1_000_000_000)
    d = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=sec)
    return d.strftime("%Y-%m-%dT%H:%M:%S") + f".{frac:09d}Z"


def describe_range(lo: int | None, hi: int | None) -> str:
    if lo is None and hi is None:
        return "all time"
    return f"from {rfc3339(lo) if lo is not None else 'the start'} to {rfc3339(hi) if hi is not None else 'the end'}"


# ── ClickHouse ──────────────────────────────────────────────────────────

class ClickhouseAdmin(DbAdmin):
    DB_TYPE = "clickhouse"
    CAPS = {"database": True, "table": True, "params": True, "paramsRange": True, "range": True}
    NOTE = ("A parameter is a column: deleted without a time range, the column is dropped; within one, its values "
            "are set to NULL (the column becomes Nullable).")
    SYSTEM = {"system", "INFORMATION_SCHEMA", "information_schema"}

    def _client(self):
        from testsuit.datatools.data2db import ClickhouseData2Db
        return ClickhouseData2Db()._createClickhouseClient(self.conf, self.token)

    def _run(self, *queries: tuple[str, dict | None]) -> list:
        client = self._client()
        try:
            out = []
            for q, params in queries:
                dblog.note(f"ClickHouse {self.conf.get('host') or self.conf.get('url')}: {q}" + (f"  {params}" if params else ""))
                out = client.execute(q, params) if params else client.execute(q)
            return out
        except DbAdminError:
            raise
        except Exception as e:     # the server, the network, the credentials, the query
            raise DbAdminError(f"ClickHouse: {e}") from e
        finally:
            client.disconnect()

    @staticmethod
    def ident(name: str) -> str:
        return "`" + str(name).replace("\\", "\\\\").replace("`", "\\`") + "`"

    def _table(self, database: str, table: str) -> str:
        return f"{self.ident(database)}.{self.ident(table)}"

    @property
    def ts(self) -> str:
        return self.conf.get("timestampColumn") or "ts"

    def list_databases(self) -> list[str]:
        return sorted(r[0] for r in self._run(("SELECT name FROM system.databases", None)) if r[0] not in self.SYSTEM)

    def list_tables(self, database: str) -> list[str]:
        return sorted(r[0] for r in self._run(("SELECT name FROM system.tables WHERE database = %(db)s",
                                               {"db": database})))

    def _columns(self, database: str, table: str) -> dict[str, str]:
        rows = self._run(("SELECT name, type FROM system.columns WHERE database = %(db)s AND table = %(t)s "
                          "ORDER BY position", {"db": database, "t": table}))
        return {r[0]: r[1] for r in rows}

    def list_params(self, database: str, table: str) -> list[str]:
        return [c for c in self._columns(database, table) if c != self.ts]

    def _where(self, lo: int | None, hi: int | None) -> tuple[str, dict]:
        parts, params = [], {}
        if lo is not None:
            parts.append(f"{self.ident(self.ts)} >= fromUnixTimestamp64Nano(toInt64(%(lo)s))")
            params["lo"] = int(lo)
        if hi is not None:
            parts.append(f"{self.ident(self.ts)} <= fromUnixTimestamp64Nano(toInt64(%(hi)s))")
            params["hi"] = int(hi)
        return " AND ".join(parts) or "1", params

    def drop_database(self, database: str) -> str:
        self._run((f"DROP DATABASE {self.ident(database)}", None))
        return f"database '{database}' dropped"

    def drop_table(self, database: str, table: str) -> str:
        self._run((f"DROP TABLE {self._table(database, table)}", None))
        return f"table '{database}.{table}' dropped"

    def delete_range(self, database: str, table: str, lo: int | None, hi: int | None) -> str:
        if lo is None and hi is None:
            raise DbAdminError("give a time range (all of the table: drop it)")
        where, params = self._where(lo, hi)
        self._run((f"DELETE FROM {self._table(database, table)} WHERE {where}", params))
        return f"rows of '{database}.{table}' {describe_range(lo, hi)} deleted"

    @staticmethod
    def _nullable(typ: str) -> str:
        if typ.startswith("Nullable("):
            return typ
        if typ.startswith("LowCardinality(") and typ.endswith(")"):
            inner = typ[len("LowCardinality("):-1]
            return f"LowCardinality({ClickhouseAdmin._nullable(inner)})"
        return f"Nullable({typ})"

    def delete_params(self, database: str, table: str, params: list[str], lo: int | None, hi: int | None) -> str:
        cols = self._columns(database, table)
        if not cols:
            raise DbAdminError(f"no table '{database}.{table}'")
        missing = [p for p in params if p not in cols or p == self.ts]
        if missing:
            raise DbAdminError(f"'{missing[0]}' is not a parameter of '{database}.{table}'")
        target = self._table(database, table)
        if lo is None and hi is None:
            if len(params) == len(cols) - 1:
                raise DbAdminError("every parameter of the table: drop the table instead (admin)")
            drops = ", ".join(f"DROP COLUMN {self.ident(p)}" for p in params)
            self._run((f"ALTER TABLE {target} {drops}", None))
            return f"{len(params)} parameter(s) of '{database}.{table}' deleted (columns dropped)"
        queries: list[tuple[str, dict | None]] = []
        for p in params:
            if self._nullable(cols[p]) != cols[p]:
                queries.append((f"ALTER TABLE {target} MODIFY COLUMN {self.ident(p)} {self._nullable(cols[p])} "
                                "SETTINGS mutations_sync = 1", None))
                cols[p] = self._nullable(cols[p])
        where, values = self._where(lo, hi)
        sets = ", ".join(f"{self.ident(p)} = NULL" for p in params)
        queries.append((f"ALTER TABLE {target} UPDATE {sets} WHERE {where} SETTINGS mutations_sync = 1", values))
        fields = [c for c in cols if c != self.ts]
        if all(cols[c].startswith(("Nullable(", "LowCardinality(Nullable(")) for c in fields):
            empty = " AND ".join(f"isNull({self.ident(c)})" for c in fields)
            queries.append((f"DELETE FROM {target} WHERE {where} AND {empty}", values))
        self._run(*queries)
        return f"{len(params)} parameter(s) of '{database}.{table}' deleted {describe_range(lo, hi)}"


# ── InfluxDB 2 ──────────────────────────────────────────────────────────

def _flux_str(value: str) -> str:
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


class InfluxV2Admin(DbAdmin):
    DB_TYPE = "influxdb"
    CAPS = {"database": True, "table": True, "params": False, "paramsRange": False, "range": True}
    NOTE = ("InfluxDB 2 cannot delete a single field (its delete predicates refuse _field): a whole bucket, a whole "
            "measurement, or a measurement within a time range.")

    def _client(self):
        from influxdb_client import InfluxDBClient
        return InfluxDBClient(url=self.conf["url"], token=self.token, org=self.conf.get("org"), timeout=60_000)

    def _do(self, fn):
        client = self._client()
        try:
            return fn(client)
        except DbAdminError:
            raise
        except Exception as e:
            raise DbAdminError(f"InfluxDB 2: {e}") from e
        finally:
            client.close()

    def list_databases(self) -> list[str]:
        def run(c):
            dblog.note(f"InfluxDB 2 {self.conf['url']}: list the buckets of the organization '{self.conf.get('org')}'")
            return sorted(b.name for b in c.buckets_api().find_buckets_iter(org=self.conf.get("org"))
                          if not b.name.startswith("_"))
        return self._do(run)

    def _query_values(self, flux: str) -> list[str]:
        def run(c):
            dblog.note(f"InfluxDB 2 {self.conf['url']}: Flux  {' '.join(flux.split())}")
            return [str(r.get_value()) for t in c.query_api().query(flux, org=self.conf.get("org")) for r in t.records]
        return sorted(set(self._do(run)))

    def list_tables(self, database: str) -> list[str]:
        return self._query_values(f'import "influxdata/influxdb/schema"\n'
                                  f'schema.measurements(bucket: {_flux_str(database)}, start: {rfc3339(NS_MIN)})')

    def list_params(self, database: str, table: str) -> list[str]:
        return self._query_values(f'import "influxdata/influxdb/schema"\n'
                                  f'schema.measurementFieldKeys(bucket: {_flux_str(database)}, '
                                  f'measurement: {_flux_str(table)}, start: {rfc3339(NS_MIN)})')

    def drop_database(self, database: str) -> str:
        def run(c):
            api = c.buckets_api()
            bucket = api.find_bucket_by_name(database)
            if bucket is None:
                raise DbAdminError(f"no bucket '{database}'")
            api.delete_bucket(bucket)
        self._do(run)
        return f"bucket '{database}' deleted"

    def _delete(self, database: str, table: str, lo: int | None, hi: int | None) -> None:
        predicate = f"_measurement={_flux_str(table)}"
        self._do(lambda c: c.delete_api().delete(rfc3339(NS_MIN if lo is None else lo),
                                                 rfc3339(NS_MAX if hi is None else hi), predicate,
                                                 bucket=database, org=self.conf.get("org")))

    def drop_table(self, database: str, table: str) -> str:
        self._delete(database, table, None, None)
        return f"measurement '{table}' of bucket '{database}' deleted"

    def delete_range(self, database: str, table: str, lo: int | None, hi: int | None) -> str:
        if lo is None and hi is None:
            raise DbAdminError("give a time range (all of the measurement: delete it whole)")
        self._delete(database, table, lo, hi)
        return f"points of measurement '{table}' of bucket '{database}' {describe_range(lo, hi)} deleted"


# ── InfluxDB 3 ──────────────────────────────────────────────────────────

class InfluxV3Admin(DbAdmin):
    DB_TYPE = "influxdb3"
    CAPS = {"database": True, "table": True, "params": False, "paramsRange": False, "range": False}
    NOTE = "InfluxDB 3 deletes a whole database or a whole table only: no points within a time range, no columns."

    def _w(self):
        from testsuit.datatools.data2db import InfluxdbV3Data2Db
        return InfluxdbV3Data2Db()

    def _do(self, fn):
        try:
            return fn()
        except DbAdminError:
            raise
        except Exception as e:
            raise DbAdminError(f"InfluxDB 3: {e}") from e

    def list_databases(self) -> list[str]:
        return sorted(d for d in self._do(lambda: self._w()._listInflux3Databases(self.conf, self.token))
                      if not d.startswith("_"))

    def list_tables(self, database: str) -> list[str]:
        return sorted(self._do(lambda: self._w()._listInflux3Tables(self.conf, self.token, database)))

    def list_params(self, database: str, table: str) -> list[str]:
        import requests

        def run():
            sql = ("SELECT column_name FROM information_schema.columns WHERE table_schema = 'iox' AND table_name = '"
                   + table.replace("'", "''") + "'")
            dblog.note(f"InfluxDB 3 {self.conf['url']}: POST /api/v3/query_sql  db={database}  {sql}")
            r = requests.post(self.conf["url"].rstrip("/") + "/api/v3/query_sql", json={"db": database, "q": sql},
                              headers=self._w()._influx3Headers(self.token, "application/json"), timeout=60)
            r.raise_for_status()
            rows = r.json()
            return [row.get("column_name") for row in (rows if isinstance(rows, list) else [])
                    if isinstance(row, dict) and row.get("column_name") not in (None, "time")]
        return sorted(self._do(run))

    def _delete(self, path: str, params: dict) -> None:
        import requests

        def run():
            dblog.note(f"InfluxDB 3 {self.conf['url']}: DELETE {path}  {params}")
            r = requests.delete(self.conf["url"].rstrip("/") + path, params=params,
                                headers=self._w()._influx3Headers(self.token), timeout=120)
            if r.status_code >= 400:
                raise DbAdminError(f"InfluxDB 3: {r.status_code} {r.text.strip()[:300]}")
        self._do(run)

    def drop_database(self, database: str) -> str:
        self._delete("/api/v3/configure/database", {"db": database})
        return f"database '{database}' deleted"

    def drop_table(self, database: str, table: str) -> str:
        self._delete("/api/v3/configure/table", {"db": database, "table": table})
        return f"table '{table}' of database '{database}' deleted"


DB_ADMINS: dict[str, type[DbAdmin]] = {a.DB_TYPE: a for a in (ClickhouseAdmin, InfluxV2Admin, InfluxV3Admin)}


def register_db_admin(cls: type[DbAdmin]) -> None:
    """A plugin's DbAdmin, for the dbtype of its Data2Db implementation."""
    DB_ADMINS[cls.DB_TYPE] = cls


def caps_of(dbtype: str | None) -> tuple[dict, str]:
    """(what a type can delete, the note on its limits); a type without a DbAdmin can delete nothing."""
    cls = DB_ADMINS.get(dbtype or "")
    if cls is None:
        return dict(NO_CAPS), "testsuit cannot delete data of this type."
    return dict(cls.CAPS), cls.NOTE
