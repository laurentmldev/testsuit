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

"""Login and app roles (testsuit.auth): the OIDC tokens checked, the roles mapped, every route of the testsuit
server, the exploit mode and tsqd classified and checked, the login flow of the testsuit server, the data sources'
roles. A fake provider (tests/fake_oidc.py) stands for Keycloak."""
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from fake_oidc import CLIENT_ID, CLIENT_SECRET, FakeIssuer  # noqa: E402

from testsuit.auth import AuthSettings, User, user_of  # noqa: E402
from testsuit.auth import guard  # noqa: E402
from testsuit.auth.oidc import Provider, TokenError  # noqa: E402

ROLES = {"guest": ["lab-viewer"], "editor": ["lab-editor"], "admin": ["lab-admin"]}


@pytest.fixture
def fake():
    return FakeIssuer()


@pytest.fixture
def settings(fake):
    return AuthSettings(issuer=fake.issuer, client_id=CLIENT_ID, client_secret=CLIENT_SECRET, roles=ROLES)


@pytest.fixture
def provider(fake, settings):
    return Provider(settings, CLIENT_SECRET, transport=fake.transport())


def bearer(fake, user, **kw):
    return {"Authorization": f"Bearer {fake.access_token(user, **kw)}"}


# ── tokens and roles ────────────────────────────────────────────────────

def test_roles_mapped_to_the_highest_app_role(fake, provider, settings):
    ada = user_of(provider.verify(fake.access_token("ada")), settings)
    assert ada.role == "admin" and ada.matched == ["lab-admin"] and "lab-editor" in ada.oidc_roles
    assert ada.name == "Ada Admin" and ada.can("guest") and ada.can("admin")
    gina = user_of(provider.verify(fake.access_token("gina")), settings)
    assert gina.role == "guest" and not gina.can("editor")
    nora = user_of(provider.verify(fake.access_token("nora")), settings)
    assert nora.role is None and not nora.can("guest")
    # realm roles count too, and another claim can be named
    s = AuthSettings(**{**settings.model_dump(), "roles_claims": ["realm_access.roles"], "roles": {"guest": ["offline_access"]}})
    assert user_of(provider.verify(fake.access_token("nora")), s).role == "guest"


def test_tokens_checked_locally(fake, provider):
    assert provider.verify(fake.access_token("eddy"))["preferred_username"] == "eddy"
    calls = len(fake.calls)
    provider.verify(fake.access_token("ada"))
    assert len(fake.calls) == calls                 # keys cached: no call to the provider per token
    with pytest.raises(TokenError, match="(?i)audience"):
        provider.verify(fake.access_token("eddy", audience="another-app"))
    with pytest.raises(TokenError, match="expired"):
        provider.verify(fake.access_token("eddy", lifetime=-120))
    with pytest.raises(TokenError, match="issuer"):
        provider.verify(fake.sign({"iss": "https://evil", "aud": CLIENT_ID, "exp": time.time() + 60, "iat": time.time()}))
    from cryptography.hazmat.primitives.asymmetric import rsa
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with pytest.raises(TokenError):
        provider.verify(fake.sign({"iss": fake.issuer, "aud": CLIENT_ID, "exp": time.time() + 60, "iat": time.time()},
                                  key=other))
    with pytest.raises(TokenError, match="key the provider does not publish"):
        provider.verify(fake.sign({"iss": fake.issuer, "aud": CLIENT_ID, "exp": time.time() + 60, "iat": time.time()},
                                  key=other, kid="k2"))
    import jwt
    with pytest.raises(TokenError, match="refused"):
        provider.verify(jwt.encode({"iss": fake.issuer, "aud": CLIENT_ID}, None, algorithm="none"))


def test_provider_tls_and_issuer_checks(fake, settings):
    wrong = AuthSettings(**{**settings.model_dump(), "issuer": "https://sso.test/realms/other"})
    from testsuit.auth.oidc import ProviderError
    with pytest.raises(ProviderError):
        Provider(wrong, transport=fake.transport()).discovery()


# ── the rules of the routes ─────────────────────────────────────────────

def openapi_routes(app) -> set[tuple[str, str]]:
    return {(m.upper(), p) for p, ops in app.openapi()["paths"].items() for m in ops}


def unclassified(table: guard.Table, routes, prefix=""):
    missing = []
    for method, path in routes:
        concrete = path.replace("{path}", "a/b.yml")
        for name in ("run_id", "sid", "job", "job_id", "name", "step", "action", "command", "campaign_id",
                     "binding_id", "repo_id", "suffix", "ws", "ws_id"):
            concrete = concrete.replace("{" + name + "}", "x1")
        found = table.find(method, prefix + concrete)
        if found is None or found[0].template.replace(prefix, "", 1) != path.replace("{path:path}", "{path}"):
            missing.append((method, path, found[0].template if found else None))
    return missing


def test_every_route_has_a_rule(tmp_path, monkeypatch):
    sys.path.insert(0, str(Path(__file__).parent))
    from sequencer_t import Bench
    from testsuit.datatools.datapack import datapack_tools
    monkeypatch.setattr(datapack_tools, "git_state", lambda folder: {"commit": "0" * 40, "tag": None, "clean": False})
    from testsuit.exploit.editor import standalone
    from testsuit.sequencer.api import create_app
    bench = Bench(tmp_path / "seq")
    bench.config.server.editor = True
    tsqd = create_app(bench.sequencer())
    assert not unclassified(guard.Table(guard.TSQD), openapi_routes(tsqd))
    exploit = standalone.create_app(tmp_path)
    assert not unclassified(guard.Table(guard.EXPLOIT_APP), openapi_routes(exploit))
    from testsuit.app.config import AppConfig
    from testsuit.app.server import create_app as app_create
    app = app_create(AppConfig(modes=["exploit"]), folder=tmp_path, plugins=False)
    routes = {(m, p) for m, p in openapi_routes(app)}
    assert not unclassified(guard.Table(guard.APP), routes)


def test_decisions():
    t = guard.Table(guard.TSQD)
    guest = User("gina", "Gina", ["lab-viewer"], "guest")
    editor = User("eddy", "Eddy", ["lab-editor"], "editor")
    admin = User("ada", "Ada", ["lab-admin"], "admin")
    nobody = User("nora", "Nora", [], None)

    def ok(method, path, user, query=None, lab=False):
        rule, params = t.find(method, path) or (None, {})
        return guard.decide(rule, params, query or {}, method, user, lambda sid: lab).allowed

    assert ok("GET", "/runs", guest) and not ok("POST", "/runs", guest) and ok("POST", "/runs", editor)
    assert not ok("GET", "/runs", None) and not ok("GET", "/runs", nobody) and ok("GET", "/health", None)
    # guests read run files, not data files, nor downloads, nor the results zip
    assert ok("GET", "/runs/r1/files/report/index.html", guest) and ok("GET", "/runs/r1/files/logs/step.log", guest)
    for path in ("data/bench.h5", "data/raw.csv", "x.tdms", "out.zip"):
        assert not ok("GET", f"/runs/r1/files/{path}", guest) and ok("GET", f"/runs/r1/files/{path}", editor)
    assert not ok("GET", "/runs/r1/files", guest, {"results": "true"})
    assert ok("GET", "/runs/r1/files", guest, {"results": "true", "list": "true"})
    assert not ok("GET", "/runs/r1/report", guest, {"download": "1"}) and ok("GET", "/runs/r1/report", guest)
    # components: hold and maintenance by editors, the lab itself by admins
    assert ok("POST", "/components/psu/hold", editor) and not ok("POST", "/components/psu/hold", guest)
    assert not ok("POST", "/lab/reload", editor) and ok("POST", "/lab/reload", admin)
    assert not ok("POST", "/edit/repositories", guest) and ok("POST", "/edit/repositories", editor)
    # an Editor session of the lab: changed by admins only; a workspace session by editors
    assert ok("PUT", "/edit/sessions/s1/files/setup/bench.yml", editor, lab=False)
    assert not ok("PUT", "/edit/sessions/s1/files/setup/bench.yml", editor, lab=True)
    assert ok("PUT", "/edit/sessions/s1/files/setup/bench.yml", admin, lab=True)
    assert ok("GET", "/edit/sessions/s1/files/setup/bench.yml", guest, lab=True)
    assert not ok("PUT", "/edit/sessions/s1/criteria/files/a.yml", guest)
    # unclassified: refused to all
    assert not ok("GET", "/something/new", admin)
    # exploit: plot and check criteria as a guest, no export
    x = guard.Table(guard.EXPLOIT_APP)
    rule, params = x.find("POST", "/plot/export/csv")
    assert not guard.decide(rule, params, {}, "POST", guest).allowed
    rule, params = x.find("POST", "/exploit/runs")
    assert guard.decide(rule, params, {}, "POST", guest).allowed


# ── tsqd with login on ──────────────────────────────────────────────────

@pytest.fixture
def tsqd_client(tmp_path, monkeypatch, settings, provider):
    from fastapi.testclient import TestClient
    from sequencer_t import Bench
    from testsuit.datatools.datapack import datapack_tools
    monkeypatch.setattr(datapack_tools, "git_state", lambda folder: {"commit": "0" * 40, "tag": None, "clean": False})
    from testsuit.sequencer.api import create_app
    bench = Bench(tmp_path)
    app = create_app(bench.sequencer(), auth=settings, provider=provider)
    with TestClient(app) as client:
        yield client


def test_tsqd_checks_the_bearer_token(fake, tsqd_client):
    c = tsqd_client
    assert c.get("/health").status_code == 200
    assert c.get("/runs").status_code == 401
    assert c.get("/runs", headers={"Authorization": "Bearer nonsense"}).status_code == 401
    assert c.get("/runs", headers=bearer(fake, "gina")).status_code == 200
    assert c.get("/runs", headers=bearer(fake, "nora")).status_code == 403
    assert c.post("/lab/reload", headers=bearer(fake, "gina")).status_code == 403
    assert c.post("/lab/reload", headers=bearer(fake, "eddy")).status_code == 403
    assert c.post("/lab/reload", headers=bearer(fake, "ada")).status_code != 403
    assert c.post("/lab/probe", headers=bearer(fake, "gina")).status_code == 403
    r = c.post("/runs", headers=bearer(fake, "gina"), files={"datapack": ("d.zip", b"x")})
    assert r.status_code == 403 and "editor" in r.json()["detail"]
    assert c.get("/brand/new/route", headers=bearer(fake, "ada")).status_code == 403


# ── the testsuit server's login ─────────────────────────────────────────

@pytest.fixture
def app_client(tmp_path, monkeypatch, fake, settings):
    from fastapi.testclient import TestClient
    import testsuit.auth.oidc as oidc
    from testsuit.app.config import AppConfig
    from testsuit.app.server import create_app
    real = oidc.provider_for
    monkeypatch.setattr(oidc, "provider_for", lambda s, base=None: real(s, base, transport=fake.transport()))
    config = AppConfig(modes=["exploit"], auth=settings.model_dump(),
                       sources={"zoneL": {"type": "clickhouse", "roles": ["zoneL-data"]}, "open": {"type": "clickhouse"}})
    app = create_app(config, folder=tmp_path, plugins=False)
    with TestClient(app, base_url="http://127.0.0.1:8650") as client:
        yield client


def log_in(client, fake, user):
    r = client.get("/ui/", follow_redirects=False)
    assert r.status_code == 302 and "/app/auth/login" in r.headers["location"]
    r = client.get("/app/auth/login", params={"next": "/ui/#/lab"}, follow_redirects=False)
    assert r.status_code == 302
    target = urlsplit(r.headers["location"])
    params = {k: v[0] for k, v in parse_qs(target.query).items()}
    assert target.path.endswith("/protocol/openid-connect/auth")
    assert params["code_challenge_method"] == "S256" and params["client_id"] == CLIENT_ID
    assert params["redirect_uri"] == "http://127.0.0.1:8650/app/auth/callback"
    code = fake.issue_code(user, params)
    r = client.get("/app/auth/callback", params={"code": code, "state": params["state"]}, follow_redirects=False)
    assert r.status_code == 302, r.text
    assert r.headers["location"] == "/ui/#/lab"
    cookie = r.headers["set-cookie"]
    assert "testsuit_session=" in cookie and "HttpOnly" in cookie and "SameSite=lax" in cookie.replace("Lax", "lax")
    return r


def test_login_flow_and_session(app_client, fake):
    c = app_client
    assert c.get("/app/info").status_code == 401
    assert c.get("/x/mode").status_code == 401
    log_in(c, fake, "eddy")
    me = c.get("/app/auth/me").json()
    assert me["user"]["username"] == "eddy" and me["user"]["role"] == "editor"
    assert [s["name"] for s in me["sources"]] == ["zoneL", "open"]
    info = c.get("/app/info").json()
    assert info["auth"]["user"]["role"] == "editor"
    # the splash screen: once for this login session (a digest of its cookie, not the cookie itself)
    sid = c.cookies.get("testsuit_session")
    assert len(info["splash"]["session"]) == 16 and info["splash"]["session"] not in sid
    assert c.get("/app/info").json()["splash"]["session"] == info["splash"]["session"]
    assert c.get("/app/splash.png").status_code == 404                  # open, like the logo: no image here
    assert c.get("/app/config").status_code == 200
    assert c.post("/app/stop").status_code == 403                       # no CSRF header
    assert c.post("/app/stop", headers={"X-Testsuit": "1"}).status_code == 403     # admins only
    assert c.get("/x/mode").status_code == 200
    # the access token expired: refreshed with the refresh token, the session goes on
    login = c.app.state.login if hasattr(c.app, "state") else None
    session = next(iter(login.sessions._sessions.values()))
    refresh = session.refresh_token
    session.access_exp = time.time() - 10
    assert c.get("/app/auth/me").status_code == 200
    assert session.access_exp > time.time() + 60 and session.refresh_token != refresh
    # the refresh refused (session ended at the provider): logged out
    fake.revoked.add(session.refresh_token)
    session.access_exp = time.time() - 10
    assert c.get("/app/auth/me").status_code == 401
    log_in(c, fake, "eddy")
    r = c.get("/app/auth/logout", follow_redirects=False)
    assert r.status_code == 302 and "openid-connect/logout" in r.headers["location"]
    assert c.get("/app/auth/me").status_code == 401


def test_guest_sees_only_the_sources_of_its_roles(app_client, fake):
    log_in(app_client, fake, "ada")         # no zoneL-data role
    me = app_client.get("/app/auth/me").json()
    assert me["user"]["role"] == "admin" and [s["name"] for s in me["sources"]] == ["open"]
    assert app_client.get("/x/extract/sources").status_code == 200


def test_home_buttons_of_the_users_roles(tmp_path, monkeypatch, fake, settings):
    from fastapi.testclient import TestClient
    import testsuit.auth.oidc as oidc
    from testsuit.app.config import AppConfig
    from testsuit.app.server import create_app
    real = oidc.provider_for
    monkeypatch.setattr(oidc, "provider_for", lambda s, base=None: real(s, base, transport=fake.transport()))
    bullets = [{"title": "All", "url": "Plot"}, {"title": "Data", "url": "Tools", "roles": ["zoneL-data"]},
               {"title": "Admins", "url": "https://grafana.example.org", "roles": ["admin"]}]
    config = AppConfig(modes=["exploit"], auth=settings.model_dump(), ui={"home": {"bullets": bullets}})
    with TestClient(create_app(config, folder=tmp_path, plugins=False), base_url="http://127.0.0.1:8650") as c:
        assert c.get("/app/home/light.png").status_code == 401            # behind the login
        log_in(c, fake, "ada")                                             # admin, no zoneL-data role
        assert [b["title"] for b in c.get("/app/info").json()["home"]["bullets"]] == ["All", "Admins"]
        gina = c.get("/app/info", headers=bearer(fake, "gina")).json()["home"]["bullets"]     # a guest with zoneL-data
        assert [b["title"] for b in gina] == ["All", "Data"]


def test_scripts_use_a_bearer_token(app_client, fake):
    r = app_client.get("/app/auth/me", headers=bearer(fake, "gina"))
    assert r.json()["user"]["role"] == "guest"
    # no CSRF header needed with a bearer token, the role still checked
    assert app_client.post("/app/stop", headers=bearer(fake, "gina")).status_code == 403


def test_login_refused_without_its_cookie(app_client, fake):
    r = app_client.get("/app/auth/login", follow_redirects=False)
    params = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
    app_client.cookies.clear()
    code = fake.issue_code("eddy", params)
    r = app_client.get("/app/auth/callback", params={"code": code, "state": params["state"]}, follow_redirects=False)
    assert r.status_code == 400


def test_no_open_redirect(app_client, fake):
    r = app_client.get("/app/auth/login", params={"next": "https://evil.example/"}, follow_redirects=False)
    state = parse_qs(urlsplit(r.headers["location"]).query)["state"][0]
    login = app_client.app.state.login
    assert login.sessions._pending[state].next == "http://127.0.0.1:8650/ui/"


# ── the data sources' roles ─────────────────────────────────────────────

def test_catalog_roles(tmp_path):
    from testsuit.auth import set_current_user
    from testsuit.datasources import Catalog, SourceAccessError
    catalog = Catalog({"zoneL": {"type": "clickhouse", "roles": ["zoneL-data"]}, "open": {"type": "clickhouse"}})
    assert [e["name"] for e in catalog.listing("sources")] == ["zoneL", "open"]       # login off: everything open
    gina = User("gina", "Gina", ["lab-viewer", "zoneL-data"], "guest")
    ada = User("ada", "Ada", ["lab-admin"], "admin")
    assert [e["name"] for e in catalog.listing("sources", user=gina)] == ["zoneL", "open"]
    assert [e["name"] for e in catalog.listing("sources", user=ada)] == ["open"]
    token = set_current_user(ada)
    try:
        with pytest.raises(SourceAccessError, match="zoneL-data"):
            catalog.entry("sources", "zoneL")
        assert catalog.entry("sources", "open").name == "open"
    finally:
        from testsuit.auth import _current
        _current.reset(token)


def test_file_sources_by_role(tmp_path):
    """S3 / Nextcloud sources: listed and resolved by the same roles; extracting from one needs editor."""
    from testsuit.datasources import Catalog, SourceAccessError
    from testsuit.remotefiles import RemoteFiles
    key = tmp_path / "key"
    key.write_text("k")
    s3 = {"type": "s3", "bucket": "b", "access_key_file": str(key), "secret_key_file": str(key)}
    files = RemoteFiles(Catalog({"zoneL": {**s3, "roles": ["zoneL-data"]}, "open": s3}), tmp_path / "cache",
                        cleanup_every=None)
    gina = User("gina", "Gina", ["lab-viewer", "zoneL-data"], "guest")
    eddy = User("eddy", "Eddy", ["lab-editor"], "editor")
    assert [e["name"] for e in files.listing(gina)["sources"]] == ["zoneL", "open"]
    assert [e["name"] for e in files.listing(eddy)["sources"]] == ["open"]
    assert files.source("zoneL", "plot", gina)[0].name == "zoneL"
    with pytest.raises(SourceAccessError, match="editor"):
        files.source("zoneL", "extract", gina)
    with pytest.raises(SourceAccessError, match="zoneL-data"):
        files.source("zoneL", "browse", eddy)
    assert files.source("open", "extract", eddy)[0].name == "open"


def test_tsqd_gets_the_users_token_not_the_cookie(tmp_path, monkeypatch, fake, settings):
    """The /seq passthrough: the session cookie stays in testsuit, tsqd gets the user's access token; the gateway
    already refuses what the user's role does not allow."""
    from fastapi import FastAPI, Request
    from fastapi.testclient import TestClient
    import testsuit.auth.oidc as oidc
    from app_t import free_port, serve
    from testsuit.app.config import AppConfig
    from testsuit.app.server import create_app

    upstream = FastAPI()

    @upstream.get("/runs")
    async def runs(request: Request):
        return {"authorization": request.headers.get("authorization"), "cookie": request.headers.get("cookie")}

    port = free_port()
    server = serve(upstream, port)

    class Tsqd:
        url = f"http://127.0.0.1:{port}"

        def status(self):
            return {"state": "running", "detail": ""}

    real = oidc.provider_for
    monkeypatch.setattr(oidc, "provider_for", lambda s, base=None: real(s, base, transport=fake.transport()))
    config = AppConfig(modes=["sequencer"], auth=settings.model_dump())
    try:
        with TestClient(create_app(config, tsqd=Tsqd(), plugins=False), base_url="http://127.0.0.1:8650") as c:
            assert c.get("/seq/runs").status_code == 401
            log_in(c, fake, "gina")
            seen = c.get("/seq/runs").json()
            assert seen["cookie"] is None and seen["authorization"].startswith("Bearer ")
            claims = Provider(settings, transport=fake.transport()).verify(seen["authorization"][7:])
            assert claims["preferred_username"] == "gina"
            assert c.post("/seq/runs", headers={"X-Testsuit": "1"}).status_code == 403     # refused before tsqd
    finally:
        server.should_exit = True
