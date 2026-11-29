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


"""The Grafana datasource tool (testsuit.datatools.grafana, grafanatool.py) and the Create a Grafana datasource
option of Extract: names, uids and duplicates, credentials (read-only, or the destination's with a warning),
organizations and their roles, [grafana] of testsuit.toml. Grafana is faked (httpx.MockTransport)."""
import json
import time

import httpx
import pytest

from testsuit.app.config import AppConfig
from testsuit.auth import User, set_current_user
from testsuit.datasources import Catalog, SourceAccessError
from testsuit.datatools import grafana as gf
from testsuit.exploit.editor.extract import ExtractJobs
from testsuit.exploit.editor.grafanatool import GrafanaTool
from testsuit.exploit.editor.service import CriteriaError


class FakeGrafana:
    """Grafana's API: organizations, their datasources; who called (auth, X-Grafana-Org-Id)."""

    def __init__(self, token_org: int | None = None):
        self.orgs = {1: "Main Org.", 4: "Lab"}
        self.ds: dict[int, list[dict]] = {1: [], 4: []}
        self.calls: list[tuple[str, str, dict]] = []
        self.token_org = token_org          # a service-account token: its organization
        self.down = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("refused", request=request)
        path = request.url.path
        self.calls.append((request.method, path, dict(request.headers)))
        org = self.token_org or int(request.headers.get("x-grafana-org-id") or 1)
        if path.startswith("/api/orgs/name/"):
            name = httpx.URL(path).path.rsplit("/", 1)[1]
            oid = next((i for i, n in self.orgs.items() if n == name.replace("%20", " ")), None)
            return httpx.Response(200, json={"id": oid, "name": name}) if oid else \
                httpx.Response(404, json={"message": "organization not found"})
        if path == "/api/org":
            return httpx.Response(200, json={"id": org, "name": self.orgs[org]})
        if path == "/api/datasources" and request.method == "GET":
            return httpx.Response(200, json=self.ds[org])
        if path.startswith("/api/datasources/uid/"):
            uid = path.rsplit("/", 1)[1]
            found = next((d for d in self.ds[org] if d["uid"] == uid), None)
            return httpx.Response(200, json=found) if found else httpx.Response(404, json={"message": "not found"})
        if path == "/api/datasources" and request.method == "POST":
            body = json.loads(request.content)
            if any(d["name"] == body["name"] for d in self.ds[org]):
                return httpx.Response(409, json={"message": "data source with the same name already exists"})
            ds = {**{k: v for k, v in body.items() if k != "secureJsonData"}, "id": len(self.ds[org]) + 1, "orgId": org}
            ds["_secret"] = body.get("secureJsonData")
            self.ds[org].append(ds)
            return httpx.Response(200, json={"datasource": ds, "id": ds["id"], "message": "Datasource added"})
        return httpx.Response(404, json={"message": "no route"})


@pytest.fixture(autouse=True)
def anonymous():
    set_current_user(None)
    yield
    set_current_user(None)


def settings(**kw):
    raw = {"url": "http://grafana:3000", "public_url": "https://grafana.example.org", "user": "admin",
           "password": "pw", "orgs": {"lab": {"name": "Lab", "roles": ["lab-data"]}, "main": {"id": 1}}}
    raw.update(kw)
    return AppConfig.model_validate({"grafana": raw}).grafana


DESTS = {
    "ch": {"type": "clickhouse", "url": "clickhouse.lab:9000", "user": "writer", "password": "w-secret",
           "database": "", "table": "", "grafana": {"user": "reader", "password": "r-secret"}},
    "ch-own": {"type": "clickhouse", "url": "clickhouse.lab", "user": "writer", "password": "w-secret",
               "database": "bench", "table": ""},
    "ch-typed": {"type": "clickhouse", "url": "clickhouse.lab", "user": "writer", "database": "", "table": ""},
    "influx": {"type": "influxdbV3", "url": "http://influx:8181", "token": "w-token", "database": "", "table": "",
               "grafana": {"url": "http://influx.internal:8181", "token": "r-token"}},
}


def tool(fake=None, tools=None, **kw):
    catalog = Catalog(None, DESTS, grafana=settings(**kw))
    return GrafanaTool(catalog, tools=tools, transport=httpx.MockTransport(fake or FakeGrafana()))


BODY = {"org": "lab", "destination": "ch", "database": "bench", "project": "Rail", "title": "Brakes",
        "newProject": True}


# ── names, uids ──────────────────────────────────────────────────────

def test_names():
    assert gf.make_name(" Rail ", "Brakes  test") == "Rail - Brakes test"
    assert gf.make_name("Rail", "Brakes", "2026-11-29") == "Rail - Brakes - 2026_11_29"
    assert gf.parse_name("Rail - Brakes - 2026_11_29") == ("Rail", "Brakes", "2026_11_29")
    assert gf.parse_name("Rail - Brakes") == ("Rail", "Brakes", None)
    assert gf.parse_name("a - b - c") is None and gf.parse_name("influx") is None
    for bad in ("", "a - b", "x" * 65, "a\tb\x01"):
        with pytest.raises(gf.GrafanaError):
            gf.make_name(bad, "t")
    with pytest.raises(gf.GrafanaError, match="YYYY_MM_DD"):
        gf.make_name("p", "t", "29/11/2026")
    with pytest.raises(gf.GrafanaError, match="does not exist"):
        gf.make_name("p", "t", "2026_02_30")
    tree = gf.projects_of([{"name": "Rail - Brakes - 2026_11_29"}, {"name": "Rail - Brakes"},
                           {"name": "Rail - Doors - 2026_11_01"}, {"name": "hand made"}])
    assert tree == {"projects": [{"name": "Rail", "titles": [
        {"name": "Brakes", "dates": ["2026_11_29"], "undated": True},
        {"name": "Doors", "dates": ["2026_11_01"], "undated": False}]}], "others": 1}


def test_one_uid_per_database_and_server():
    a = gf.build_datasource("clickhouse", {"url": "clickhouse.lab", "database": "bench"})
    b = gf.build_datasource("clickhouse", {"url": "http://CLICKHOUSE.lab:9000", "database": "bench", "user": "x"})
    c = gf.build_datasource("clickhouse", {"url": "clickhouse.lab", "database": "other"})
    assert a["uid"] == b["uid"] != c["uid"] and len(a["uid"]) <= 40
    i = gf.build_datasource("influxdb3", {"url": "http://influx:8181/", "database": "bench", "secret": "t"})
    assert i["type"] == "influxdb" and i["jsonData"]["dbName"] == "bench" and i["secureJsonData"] == {"password": "t"}
    # one made by hand reads the same database
    assert gf.reads({"type": "influxdb", "url": "http://influx:8181", "jsonData": {"dbName": "bench"}}) == gf.reads(i)
    with pytest.raises(gf.GrafanaError, match="no Grafana datasource"):
        gf.build_datasource("mongo", {"url": "x", "database": "y"})


def test_config():
    with pytest.raises(Exception, match="server admin"):
        settings(user=None, password=None)
    with pytest.raises(Exception, match="at least one organization"):
        settings(orgs={})
    with pytest.raises(Exception, match="http"):
        settings(url="grafana:3000")
    assert settings(user=None, password=None, token="t").user is None     # a service account
    with pytest.raises(Exception, match="grafana is for destinations only"):
        Catalog({"s": {"type": "clickhouse", "grafana": {}}}).entry("sources", "s")
    with pytest.raises(Exception, match="unknown key 'host'"):
        Catalog(None, {"d": {"type": "clickhouse", "grafana": {"host": "x"}}}).entry("destinations", "d")


# ── the tool ─────────────────────────────────────────────────────────

def test_create_with_the_read_only_credential_then_found():
    fake = FakeGrafana()
    t = tool(fake)
    out = t.create(BODY)
    assert out["state"] == "created" and out["name"] == "Rail - Brakes" and not out["fallback"] and not out["warning"]
    assert out["url"] == f"https://grafana.example.org/connections/datasources/edit/{out['uid']}?orgId=4"
    ds = fake.ds[4][0]
    assert ds["jsonData"]["username"] == "reader" and ds["_secret"] == {"password": "r-secret"}
    assert ds["jsonData"]["defaultDatabase"] == "bench" and ds["jsonData"]["host"] == "clickhouse.lab"
    posted = next(h for m, p, h in fake.calls if m == "POST")
    assert posted["x-grafana-org-id"] == "4" and posted["authorization"].startswith("Basic ")
    # the same database again, by another name: the one there, nothing created
    again = t.create({**BODY, "project": "Other", "title": "x"})
    assert again["state"] == "exists" and again["name"] == "Rail - Brakes" and len(fake.ds[4]) == 1
    assert t.lookup({"org": "lab", "destination": "ch", "database": "bench"})["existing"]["uid"] == out["uid"]
    assert t.lookup({"org": "lab", "destination": "ch", "database": "other"})["existing"] is None
    # another organization: its own
    assert t.create({**BODY, "org": "main"})["state"] == "created" and len(fake.ds[1]) == 1
    assert t.projects({"org": "lab"})["projects"][0]["name"] == "Rail"


def test_a_new_project_is_confirmed():
    fake = FakeGrafana()
    t = tool(fake)
    with pytest.raises(CriteriaError, match="'Rail' is new"):
        t.create({**BODY, "newProject": False})
    t.create(BODY)
    out = t.create({**BODY, "database": "other", "title": "Doors", "date": "2026_11_29", "newProject": False})
    assert out["state"] == "created" and out["name"] == "Rail - Doors - 2026_11_29"


def test_one_made_by_hand_is_found():
    fake = FakeGrafana()
    fake.ds[4].append({"uid": "abc", "name": "my clickhouse", "type": "grafana-clickhouse-datasource",
                       "jsonData": {"host": "clickhouse.lab", "port": 9000, "defaultDatabase": "bench"}})
    out = tool(fake).create(BODY)
    assert out["state"] == "exists" and out["uid"] == "abc" and len(fake.ds[4]) == 1


def test_the_destination_credential_with_a_warning_for_admins():
    fake = FakeGrafana()
    t = tool(fake)
    info = t.info()
    cred = {d["name"]: d["grafana"] for d in info["destinations"]}
    assert cred["ch"] == {"ok": True, "fallback": False, "why": ""}
    assert cred["ch-own"]["ok"] and cred["ch-own"]["fallback"]
    assert not cred["ch-typed"]["ok"] and "never given to Grafana" in cred["ch-typed"]["why"]
    out = t.create({**BODY, "destination": "ch-own", "database": ""})      # its database: the one declared
    assert out["fallback"] and "[destinations.ch-own.grafana]" in out["warning"]
    assert fake.ds[4][0]["_secret"] == {"password": "w-secret"} and fake.ds[4][0]["jsonData"]["username"] == "writer"
    with pytest.raises(CriteriaError, match="set in testsuit.toml"):
        t.plan({**BODY, "destination": "ch-own", "database": "other"})
    set_current_user(User("e", "E", ["lab-data"], "editor"))
    out = t.create({**BODY, "destination": "ch-own", "database": ""})
    assert out["state"] == "exists" and out["fallback"] and out["warning"] == ""     # editors: no warning
    with pytest.raises(CriteriaError, match="never given to Grafana"):
        t.plan({**BODY, "destination": "ch-typed", "db": {"password": "typed"}})


def test_influx_url_for_grafana():
    fake = FakeGrafana()
    tool(fake).create({**BODY, "destination": "influx"})
    ds = fake.ds[4][0]
    assert ds["url"] == "http://influx.internal:8181" and ds["_secret"] == {"password": "r-token"}


def test_organizations_and_their_roles():
    set_current_user(User("e", "E", ["other"], "editor"))
    t = tool()
    assert [o["key"] for o in t.info()["orgs"]] == ["main"]
    with pytest.raises(SourceAccessError, match="lab"):
        t.create(BODY)
    with pytest.raises(CriteriaError, match="no Grafana organization 'nope'"):
        t.create({**BODY, "org": "nope"})


def test_a_service_account_creates_in_its_own_organization_only():
    fake = FakeGrafana(token_org=4)
    t = tool(fake, user=None, password=None, token="sa-token")
    assert t.create(BODY)["state"] == "created"
    posted = next(h for m, p, h in fake.calls if m == "POST")
    assert posted["authorization"] == "Bearer sa-token" and "x-grafana-org-id" not in posted
    with pytest.raises(CriteriaError, match="own organization only"):
        t.create({**BODY, "org": "main"})


def test_grafana_down_and_turned_off():
    fake = FakeGrafana()
    fake.down = True
    with pytest.raises(CriteriaError, match="cannot be reached"):
        tool(fake).create(BODY)
    assert not tool(tools=["extract"]).available() and not tool(tools=["extract"]).info()["available"]
    with pytest.raises(CriteriaError, match="turned off"):
        tool(tools=["extract"]).create(BODY)
    assert not GrafanaTool(Catalog(None, DESTS)).available()      # no [grafana]


# ── Extract: Create a Grafana datasource ──────────────────────────────

def run_job(jobs, after, writes=True):
    def target(job, *args):
        if writes:
            job["done"] = 1
    job = jobs._launch("database", "x", ["a"], target, None, {}, after=after)
    for _ in range(200):
        j = jobs.get(job["id"])
        if j["state"] != "running":
            return j
        time.sleep(0.01)
    raise AssertionError("the job did not end")


def test_extract_creates_the_datasource_once_written():
    fake = FakeGrafana()
    t = tool(fake)
    jobs = ExtractJobs(None, catalog=t.catalog)
    jobs_tool = GrafanaTool(t.catalog, transport=t.transport)
    plan = jobs_tool.plan(BODY)
    j = run_job(jobs, {"name": plan["name"], "org": "lab", "run": lambda: jobs_tool.create_planned(plan)})
    assert j["state"] == "done" and j["grafana"]["state"] == "created" and j["grafana"]["url"].endswith("orgId=4")
    fake.down = True        # Grafana down: the data is written, the extraction done, the datasource failed
    j = run_job(jobs, {"name": plan["name"], "org": "lab", "run": lambda: jobs_tool.create_planned(plan)})
    assert j["state"] == "done" and j["grafana"]["state"] == "failed" and "cannot be reached" in j["grafana"]["error"]
    j = run_job(jobs, {"name": plan["name"], "org": "lab", "run": lambda: 1 / 0}, writes=False)
    assert j["state"] == "failed" and j["grafana"]["state"] == "skipped"


def test_extract_checks_the_option_before_starting():
    jobs = ExtractJobs(None, catalog=tool().catalog)
    with pytest.raises(CriteriaError, match="give the title"):
        jobs._grafana_step({"destination": "ch", "grafana": {"org": "lab", "project": "p"}}, {"database": "bench"})
    step = jobs._grafana_step({"destination": "ch", "grafana": {"org": "lab", "project": "p", "title": "t"}},
                              {"database": "bench"})
    assert step["name"] == "p - t" and step["org"] == "lab"


def test_the_tools_tab_offers_it_only_with_grafana():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from testsuit.app.config import TOOLS
    from testsuit.exploit.editor.dbdelete import DeleteTool
    from testsuit.exploit.editor.routes import tool_routes
    fake = FakeGrafana()
    for t, offered in ((tool(fake), True), (GrafanaTool(Catalog(None, DESTS)), False)):
        app = FastAPI()
        app.include_router(tool_routes(list(TOOLS), lambda t=t: DeleteTool(t.catalog), lambda t=t: t), prefix="/tools")
        client = TestClient(app)
        names = [x["name"] for x in client.get("/tools").json()["tools"]]
        assert ("grafana" in names) is offered
        if offered:
            r = client.post("/tools/grafana", json=BODY)
            assert r.status_code == 200 and r.json()["state"] == "created"
            assert client.post("/tools/grafana", json={**BODY, "title": ""}).status_code == 400
