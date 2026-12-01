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

"""The sources and destinations of testsuit.toml (testsuit.datasources): declared by name, checked against their
type, fixed fields and blank ones, secrets from host files, the registration of new types."""
import pytest

from testsuit.app.config import load_config
from testsuit.datasources import (SOURCE_TYPES, Catalog, EntryType, SourceError, register_source_type)

TOML = '''
[sources.lab]
type = "influxdbV3"
label = "Lab InfluxDB"
url = "http://lab:8181"
token_file = "secrets/influx"
database = "bench"
table = ""
roles = ["lab-readers"]

[sources.any]
type = "clickhouse"

[sources.bad]
type = "influxdbV3"
colour = "red"

[destinations.out]
type = "clickhouse"
url = "ch"
password = "env:CH_PW"
'''


@pytest.fixture
def catalog(tmp_path):
    (tmp_path / "secrets").mkdir()
    (tmp_path / "secrets" / "influx").write_text("tok\n")
    (tmp_path / "testsuit.toml").write_text(TOML)
    return Catalog.from_config(load_config(tmp_path / "testsuit.toml"))


def test_declared_and_listed(catalog):
    names = [(s["name"], s["error"]) for s in catalog.listing("sources")]
    assert names[:2] == [("lab", None), ("any", None)]
    assert "unknown field 'colour'" in names[2][1]
    lab = catalog.entry("sources", "lab")
    assert lab.label == "Lab InfluxDB" and lab.roles == ["lab-readers"]
    assert lab.blank == ["table"] and lab.values["token"].startswith("file:/")
    assert catalog.listing("sources", "files") == []
    with pytest.raises(SourceError, match="unknown field"):
        catalog.entry("sources", "bad")


def test_resolve_reads_secrets_and_fills_blanks(catalog, monkeypatch):
    entry, values = catalog.resolve("sources", "lab", {"table": "t.*", "url": ""})
    assert values == {"url": "http://lab:8181", "token": "tok", "database": "bench", "table": "t.*"}
    with pytest.raises(SourceError, match="'URL' is set in testsuit.toml"):
        catalog.resolve("sources", "lab", {"url": "http://evil:8181"})
    with pytest.raises(SourceError, match="'Host' is needed"):
        catalog.resolve("sources", "any", {})
    with pytest.raises(SourceError, match="CH_PW"):
        catalog.resolve("destinations", "out", {"database": "d", "table": "t"})
    monkeypatch.setenv("CH_PW", "pw")
    assert catalog.resolve("destinations", "out", {"database": "d", "table": "t"})[1]["password"] == "pw"


def test_settings_listed_without_credentials(tmp_path):
    (tmp_path / "testsuit.toml").write_text(TOML.replace('password = "env:CH_PW"', 'password = "literal-pw"'))
    rows = {k: v for k, v, _ in load_config(tmp_path / "testsuit.toml").describe()}
    assert rows["sources"] == "lab (influxdbV3), any (clickhouse), bad (influxdbV3)"
    assert "literal-pw" not in str(rows)


def test_a_new_type_registers(monkeypatch):
    monkeypatch.setitem(SOURCE_TYPES, "s3", None)
    register_source_type(EntryType("s3", "S3", "files", [
        {"key": "endpoint", "label": "Endpoint"}, {"key": "secret_key", "label": "Secret key", "secret": True}],
        ["endpoint"]))
    cat = Catalog({"bucket": {"type": "s3", "endpoint": "https://s3", "secret_key_file": "/run/k"}})
    assert [s["name"] for s in cat.listing("sources", "files")] == ["bucket"]
    assert cat.entry("sources", "bucket").values["secret_key"] == "file:/run/k"


def test_no_file_no_entries(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TESTSUIT_CONFIG", str(tmp_path / "missing.toml"))
    cat = Catalog.load()
    assert cat.listing("sources") == [] and "not found" in cat.error
    with pytest.raises(SourceError, match="none declared"):
        cat.entry("destinations", "x")


def test_the_address_is_url_for_sources_and_destinations_alike():
    """host was the address of the InfluxDB sources only: now url everywhere, and host says so."""
    catalog = Catalog({"s": {"type": "influxdbV3", "host": "http://h:8181"}},
                      {"d": {"type": "influxdbV3", "label": "D", "host": "http://h:8181"},
                       "ok": {"type": "influxdbV3", "url": "http://h:8181", "database": "x", "table": "t"}})
    for what, name in (("sources", "s"), ("destinations", "d")):
        with pytest.raises(SourceError, match="unknown field 'host'.*the address of a database is url"):
            catalog.entry(what, name)
    assert catalog.entry("destinations", "ok").error is None
