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

"""The testsuit app (testsuit.app): testsuit.toml, its server (the exploit mode, the sequencer's API passed
through to a tsqd), the tsqd it starts and watches, and the testsuit command (start, status, stop)."""
import os
import socket
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest
import requests

from testsuit.app import cli
from testsuit.app.config import AppConfig, ConfigError, load_config

# a stand-in for tsqd: /health, an event stream, an echo of what it receives; --listen and --config as tsqd
FAKE_TSQD = textwrap.dedent('''
    import argparse, asyncio, json, os, sys
    import uvicorn
    from fastapi import FastAPI, Request
    from fastapi.responses import StreamingResponse
    p = argparse.ArgumentParser(); p.add_argument("--listen"); p.add_argument("--config"); a = p.parse_args()
    if os.environ.get("FAKE_TSQD_FAIL"):
        print("sequencer settings not valid", flush=True); sys.exit(2)
    app = FastAPI()
    @app.get("/health")
    async def health():
        return {"ok": True, "pid": os.getpid(), "config": a.config}
    @app.post("/echo")
    async def echo(request: Request):
        return {"body": (await request.body()).decode(), "query": str(request.url.query),
                "type": request.headers.get("content-type")}
    @app.get("/events")
    async def events():
        async def stream():
            yield ": connected\\n\\n"
            while True:
                await asyncio.sleep(0.2)
                yield "event: run\\ndata: {}\\n\\n"
        return StreamingResponse(stream(), media_type="text/event-stream")
    @app.get("/plugins")
    async def plugins():
        return []
    host, _, port = a.listen.rpartition(":")
    print("fake tsqd on", a.listen, flush=True)
    uvicorn.run(app, host=host, port=int(port), log_level="warning")
''')



def bare(url):
    """An image URL of /app/info without its version (?v=...)."""
    return url.split("?")[0] if url else url

def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for(check, timeout=30.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(0.1)
    raise AssertionError("timed out")


@pytest.fixture
def home(tmp_path, monkeypatch):
    """The user's configuration folder (testsuit.toml, the logs, the folders opened) in the test folder."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "config"))
    monkeypatch.delenv("TESTSUIT_CONFIG", raising=False)
    monkeypatch.chdir(tmp_path)
    return tmp_path / "config" / "testsuit"


@pytest.fixture
def fake_tsqd(tmp_path):
    script = tmp_path / "fake_tsqd.py"
    script.write_text(FAKE_TSQD)
    return [sys.executable, str(script)]


def tsqd_of(config: AppConfig, command, log: Path, **kw):
    from testsuit.app.supervisor import Tsqd
    seq = config.sequencer
    return Tsqd(config.sequencer_url, None if seq.url else seq.listen, config.file, log,
                command=command, restart=seq.restart, **kw)


def serve(app, port: int):
    import uvicorn
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    wait_for(lambda: server.started)
    server.thread = thread
    return server


# ── testsuit.toml ────────────────────────────────────────────────────────

def test_config_defaults_and_lookup(home, tmp_path, monkeypatch):
    config = load_config()
    assert config.file is None and config.modes == ["exploit"] and config.ui.listen == "127.0.0.1:8650"
    assert config.local_url == "http://127.0.0.1:8650" and config.loopback_only

    # the user's testsuit.toml, then ./testsuit.toml, then $TESTSUIT_CONFIG, then --config
    home.mkdir(parents=True)
    (home / "testsuit.toml").write_text('title = "mine"\n')
    assert load_config().title == "mine"
    (tmp_path / "testsuit.toml").write_text('title = "here"\n')
    assert load_config().title == "here"
    other = tmp_path / "other.toml"
    other.write_text('title = "env"\nmodes = ["sequencer", "exploit", "sequencer"]\n')
    monkeypatch.setenv("TESTSUIT_CONFIG", str(other))
    config = load_config()
    assert config.title == "env" and config.modes == ["sequencer", "exploit"]
    assert load_config(tmp_path / "testsuit.toml").title == "here"
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "none.toml")


def test_config_sections_and_errors(tmp_path):
    file = tmp_path / "testsuit.toml"
    file.write_text(textwrap.dedent('''
        modes = ["sequencer"]
        logo = "logo.svg"
        [ui]
        listen = "0.0.0.0:9000"
        [sequencer]
        listen = "127.0.0.1:9001"
        plugins = ["my_lab"]
        [sequencer.lab]
        folder = "lab"
        [sequencer.storage]
        root = "var"
    '''))
    config = load_config(file)
    assert config.on("sequencer") and not config.on("exploit")
    assert config.local_url == "http://127.0.0.1:9000" and not config.loopback_only
    assert config.sequencer_url == "http://127.0.0.1:9001"
    from testsuit.sequencer.config import config_of
    seq = config_of(config)      # what tsqd reads from the same file: its settings, paths relative to the file
    assert seq.lab_folder == tmp_path / "lab" and seq.root == tmp_path / "var" and seq.plugins == ["my_lab"]
    assert seq.server.listen == "127.0.0.1:9001" and seq.file == file
    assert config.logo_file == tmp_path / "logo.svg"
    rows = {k: (v, s) for k, v, s in config.describe()}
    assert rows["ui.listen"] == ("0.0.0.0:9000", str(file)) and rows["ui.browser"] == (True, "default")
    assert rows["sequencer.url"] == (None, "default")

    for text, message in (('modes = []', "at least one"), ('modes = ["nope"]', "modes"),
                          ('[ui]\nlisten = "nope"', "host:port"), ('[sequencer]\nurl = "lab:8640"', "http"),
                          ('colour = "red"', "colour"), ('modes = [', "testsuit.toml")):
        file.write_text(text)
        with pytest.raises(ConfigError, match=message):
            load_config(file)
    file.write_text('[sequencer]\nurl = "http://lab:8640/"')
    assert load_config(file).sequencer_url == "http://lab:8640"


def test_values_from_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("LAB_TITLE", "Rail lab")
    monkeypatch.setenv("LAB_DURATION", "2.5")
    monkeypatch.setenv("LAB_BROWSER", "false")
    monkeypatch.setenv("LAB_ROLE", "editor")
    file = tmp_path / "testsuit.toml"
    file.write_text(textwrap.dedent('''\
        title = "env:LAB_TITLE"
        [ui]
        listen = "127.0.0.1:9000"
        browser = "env:LAB_BROWSER"
        [ui.splash]
        duration = "env:LAB_DURATION"
        [sources.db]
        type = "influxdbV3"
        token = "env:INFLUX_TOKEN"
        '''))
    config = load_config(file)
    assert config.title == "Rail lab" and config.ui.browser is False
    assert config.ui.splash.duration == 2.5 and config.ui.listen == "127.0.0.1:9000"
    assert config.sources["db"]["token"] == "env:INFLUX_TOKEN"          # left as a reference: read when used
    file.write_text('title = "env:LAB_NOPE"')
    with pytest.raises(ConfigError, match="title: the environment variable LAB_NOPE is not set"):
        load_config(file)
    file.write_text('modes = ["env:LAB_ROLE"]')
    with pytest.raises(ConfigError, match="modes"):
        load_config(file)                                                # substituted, then checked as any value
    file.write_text('title = "env:"')
    with pytest.raises(ConfigError, match="name of an environment variable"):
        load_config(file)


def test_splash_screen(tmp_path, home):
    from fastapi.testclient import TestClient

    from testsuit.app.server import create_app
    # on by default: 1 s, the logo and title, once a day without a login (no session)
    with TestClient(create_app(AppConfig(), plugins=False)) as client:
        assert client.get("/app/info").json()["splash"] == {
            "duration": 1.0, "fade_in": 1.2, "fade_out": 0.8, "image": None, "session": None, "text": None, "font_size": None, "color": None, "color_dark": None,
            "font": "Verdana, Geneva, 'DejaVu Sans', sans-serif"}
        assert client.get("/app/splash.png").status_code == 404
    # an image file of its own, another duration
    (tmp_path / "splash.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    file = tmp_path / "testsuit.toml"
    file.write_text('[ui.splash]\nduration = 2.5\nimage = "splash.png"\n')
    config = load_config(file)
    assert config.splash_file == tmp_path / "splash.png"
    assert {k: v for k, v, _ in config.describe()}["ui.splash.duration"] == 2.5
    with TestClient(create_app(config, plugins=False)) as client:
        assert client.get("/app/info").json()["splash"] ["duration"] == 2.5
        assert client.get("/app/splash.png").status_code == 200 and client.get("/app/splash.svg").status_code == 404
    # an image URL, used as it is; off
    file.write_text('[ui.splash]\nimage = "https://lab.example.org/splash.svg"\n')
    config = load_config(file)
    assert config.splash_file is None
    with TestClient(create_app(config, plugins=False)) as client:
        assert client.get("/app/info").json()["splash"]["image"] == "https://lab.example.org/splash.svg"
    for text in ('[ui.splash]\nenabled = false', '[ui.splash]\nduration = 0'):
        file.write_text(text)
        with TestClient(create_app(load_config(file), plugins=False)) as client:
            assert client.get("/app/info").json()["splash"] is None
    file.write_text('[ui.splash]\nduration = -1')
    with pytest.raises(ConfigError, match="ui.splash.duration"):
        load_config(file)
    # its own text, font and colors
    file.write_text('[ui.splash]\ntext = "Bench 3"\nfont = "Georgia, serif"\ncolor = "#123456"\ncolor_dark = "white"')
    with TestClient(create_app(load_config(file), plugins=False)) as client:
        splash = client.get("/app/info").json()["splash"]
        assert (splash["text"], splash["font"], splash["color"], splash["color_dark"]) == (
            "Bench 3", "Georgia, serif", "#123456", "white")
    file.write_text('[ui.splash]\nfade_in = 1.5\nfade_out = 0')
    with TestClient(create_app(load_config(file), plugins=False)) as client:
        splash = client.get("/app/info").json()["splash"]
        assert (splash["fade_in"], splash["fade_out"]) == (1.5, 0)
    for fade in ("fade_in = -1", "fade_out = 11"):
        file.write_text(f"[ui.splash]\n{fade}")
        with pytest.raises(ConfigError, match="ui.splash.fade"):
            load_config(file)
    file.write_text('[ui.splash]\nfont_size = "6vw"')
    with TestClient(create_app(load_config(file), plugins=False)) as client:
        assert client.get("/app/info").json()["splash"]["font_size"] == "6vw"
    for size in ("big", "12", "1px; color: red"):
        file.write_text(f'[ui.splash]\nfont_size = "{size}"')
        with pytest.raises(ConfigError, match="ui.splash.font_size"):
            load_config(file)
    file.write_text('[ui.splash]\ncolor = "#123456"')           # no dark color: the same one
    with TestClient(create_app(load_config(file), plugins=False)) as client:
        assert client.get("/app/info").json()["splash"]["color_dark"] == "#123456"
    file.write_text('[ui.splash]\ncolor = "red; background: url(x)"')   # no CSS injection
    with pytest.raises(ConfigError, match="ui.splash"):
        load_config(file)


def test_home_page(tmp_path, home):
    from fastapi.testclient import TestClient

    from testsuit.app.server import create_app
    # on by default in the exploit mode alone: a button for each top-level tab and each tool
    with TestClient(create_app(AppConfig(tools={"enabled": ["extract", "delete"]}), plugins=False)) as client:
        info = client.get("/app/info").json()["home"]
        assert info["default"] and info["background"] is None and info["label"] is None
        assert [(b["title"], b["url"]) for b in info["bullets"]] == [
            ("Run criteria", "exploit"), ("Edit criteria", "criteria"), ("Plot", "plot"),
            ("Extract", "tools/extract"), ("Delete DB data", "tools/delete"), ("Configuration", "config")]
        assert all(b["color"] for b in info["bullets"])
        assert [b["icon"] for b in info["bullets"][:2]] == ["criteria", "criteria-edit"]
    # off by default with the sequencer; its tabs when turned on
    assert AppConfig(modes=["sequencer", "exploit"]).home_on is False
    seq = AppConfig(modes=["sequencer"], ui={"home": {"enabled": True}})
    assert seq.home_on and [b.url for b in seq.home_bullets()][:5] == ["runs-home", "datapacks", "lab", "exploit", "exploit/plot"]
    # each url is the route of its tab as is (#/<url>): with both modes, the exploit mode's Criteria, Plot and tools
    both = AppConfig(modes=["sequencer", "exploit"], ui={"home": {"enabled": True}}, tools={"enabled": ["extract"]})
    assert [(b.title, b.url) for b in both.home_bullets()] == [
        ("Runs", "runs-home"), ("Datapacks", "datapacks"), ("Infra", "lab"), ("Exploit", "exploit"), ("Plot", "plot"),
        ("Extract", "tools/extract"), ("Configuration", "config")]
    # configured: backgrounds (a file, a URL), the side label, buttons for everybody or for some roles
    (tmp_path / "home.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    file = tmp_path / "testsuit.toml"
    file.write_text(textwrap.dedent('''\
        [ui.home]
        background = "home.png"
        background_dark = "https://lab.example.org/home-dark.svg"
        label = "Production"
        label_color = "#c8372d"
        label_font = "Georgia, serif"
        label_font_size = "40px"
        [[ui.home.bullets]]
        title = "Grafana"
        url = "https://grafana.example.org"
        color = "#a855f7"
        icon = "chart"
        [[ui.home.bullets]]
        title = "Extract"
        url = "tools/extract"
        roles = ["lab-data", "editor"]
        '''))
    config = load_config(file)
    assert config.home_file() == tmp_path / "home.png" and config.home_file(dark=True) is None
    assert {k: v for k, v, _ in config.describe()}["ui.home.bullets"] == "Grafana, Extract"
    with TestClient(create_app(config, plugins=False)) as client:
        info = client.get("/app/info").json()["home"]
        assert bare(info["background"]) == "app/home/light.png" and info["background_dark"] == "https://lab.example.org/home-dark.svg"
        assert info["label"] == "Production" and not info["default"]
        assert (info["label_font"], info["label_font_size"]) == ("Georgia, serif", "40px")
        assert info["bullets"][0] == {"title": "Grafana", "url": "https://grafana.example.org", "color": "#a855f7", "icon": "chart"}
        assert len(info["bullets"]) == 2            # no login: every button
        assert client.get("/app/home/light.png").status_code == 200
        assert client.get("/app/home/light.svg").status_code == 404 and client.get("/app/home/dark.svg").status_code == 404
        assert client.get("/app/home/other.png").status_code == 404
    # the dark background a file too
    (tmp_path / "home-dark.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>")
    file.write_text('[ui.home]\nbackground = "home.png"\nbackground_dark = "home-dark.svg"\n')
    with TestClient(create_app(load_config(file), plugins=False)) as client:
        assert bare(client.get("/app/info").json()["home"]["background_dark"]) == "app/home/dark.svg"
        assert client.get("/app/home/dark.svg").status_code == 200
    # a picture of one's own as icon: served by index
    (tmp_path / "me.PNG").write_bytes(b"\x89PNG\r\n\x1a\n")
    file.write_text('[[ui.home.bullets]]\ntitle = "Me"\nurl = "plot"\nicon = "me.PNG"\n'
                    '[[ui.home.bullets]]\ntitle = "Gone"\nurl = "plot"\nicon = "gone.png"\n'
                    '[[ui.home.bullets]]\ntitle = "Lib"\nurl = "plot"\nicon = "https://icons.example.org/a.svg"\n')
    config = load_config(file)
    assert config.home_icon_file(0) == tmp_path / "me.PNG" and config.home_icon_file(2) is None
    with TestClient(create_app(config, plugins=False)) as client:
        icons = [bare(b["icon"]) for b in client.get("/app/info").json()["home"]["bullets"]]
        assert icons == ["app/home/icon/0.png", None, "https://icons.example.org/a.svg"]
        assert client.get("/app/home/icon/0.png").status_code == 200
        assert client.get("/app/home/icon/0.svg").status_code == 404 and client.get("/app/home/icon/1.png").status_code == 404
        assert client.get("/app/home/icon/x.png").status_code == 404
    for text in ('[ui.home]\nlabel_font_size = "huge"', '[ui.home]\nlabel_font = "x; color: red"'):
        file.write_text(text)
        with pytest.raises(ConfigError, match="ui.home.label_font"):
            load_config(file)
    # off; invalid buttons
    file.write_text('[ui.home]\nenabled = false')
    with TestClient(create_app(load_config(file), plugins=False)) as client:
        assert client.get("/app/info").json()["home"] is None
    for text, message in (('[[ui.home.bullets]]\ntitle = "x"\nurl = "plot"\nicon = "rocket"', "unknown icon"),
                          ('[[ui.home.bullets]]\ntitle = " "\nurl = "Plot"', "title is empty"),
                          ('[[ui.home.bullets]]\ntitle = "x"', "url")):
        file.write_text(text)
        with pytest.raises(ConfigError, match=message):
            load_config(file)


def test_home_buttons_by_role():
    from testsuit.app.config import HomeBullet
    from testsuit.auth import User
    guest = User("gina", "Gina", ["lab-viewer"], "guest")
    editor = User("eddy", "Eddy", ["lab-editor", "lab-data"], "editor")
    assert HomeBullet(title="a", url="Plot").visible_to(guest)                       # no roles: everybody
    data = HomeBullet(title="a", url="Plot", roles=["lab-data"])                     # an OIDC role
    assert data.visible_to(editor) and not data.visible_to(guest) and data.visible_to(None)
    editors = HomeBullet(title="a", url="Plot", roles=["editor"])                    # an app role, or a higher one
    admin = User("ada", "Ada", ["lab-admin"], "admin")
    assert editors.visible_to(editor) and editors.visible_to(admin) and not editors.visible_to(guest)


def test_ui_theme(tmp_path, home):
    from fastapi.testclient import TestClient

    from testsuit.app.config import THEMES
    from testsuit.app.server import create_app
    # blue by default, any of the themes in ui.theme, the same in /app/info for every user
    with TestClient(create_app(AppConfig(), plugins=False)) as client:
        assert client.get("/app/info").json()["theme"] == "blue"
    file = tmp_path / "testsuit.toml"
    for theme in THEMES:
        file.write_text(f'[ui]\ntheme = "{theme}"\n')
        config = load_config(file)
        assert config.ui.theme == theme and {k: v for k, v, _ in config.describe()}["ui.theme"] == theme
    with TestClient(create_app(config, plugins=False)) as client:
        assert client.get("/app/info").json()["theme"] == THEMES[-1]
    file.write_text('[ui]\ntheme = "pink"\n')
    with pytest.raises(ConfigError, match="ui.theme"):
        load_config(file)


# ── the tsqd of the sequencer mode ───────────────────────────────────────

def test_log_settings_and_rolling_log(tmp_path):
    from testsuit.app.supervisor import Tsqd
    assert AppConfig().log.keep == "30d" and AppConfig().log.keep_days == 30
    assert AppConfig(log={"keep": "7d"}).log.keep_days == 7
    assert AppConfig(log={"keep": "12h"}).log.keep_days == 1            # a day at least
    assert AppConfig(log={"keep": "forever"}).log.keep_days == 0         # all of them
    for bad in ("soon", "-3d"):
        with pytest.raises(ValueError, match="log.keep"):
            AppConfig(log={"keep": bad})
    # tsqd's log rolls at midnight and keeps that many old ones; a line written goes to the file
    tsqd = Tsqd("http://127.0.0.1:1", "127.0.0.1:1", None, tmp_path / "tsqd.log", keep_days=3)
    tsqd._write_log("hello")
    handler = tsqd._rolling
    assert handler.backupCount == 3 and handler.when == "MIDNIGHT"
    assert "hello" in (tmp_path / "tsqd.log").read_text() and "hello" in tsqd.log_tail()
    handler.close()


def test_tsqd_started_restarted_and_stopped(tmp_path, fake_tsqd, monkeypatch):
    from testsuit.app import supervisor

    monkeypatch.setattr(supervisor, "BACKOFF", (0.2,))
    port = free_port()
    config = AppConfig(modes=["sequencer"], sequencer={"listen": f"127.0.0.1:{port}"})
    tsqd = tsqd_of(config, fake_tsqd, tmp_path / "tsqd.log")
    assert tsqd.status()["state"] == "stopped"
    tsqd.start()
    try:
        wait_for(lambda: tsqd.state == "running")
        status = tsqd.status()
        assert status["managed"] and status["pid"] and status["url"] == f"http://127.0.0.1:{port}"
        first = status["pid"]
        assert supervisor.healthy(tsqd.url)["config"] is None      # no testsuit.toml here: tsqd looks for its own
        # it ends by itself: started again
        os.kill(first, 9)
        wait_for(lambda: tsqd.state == "running" and tsqd.pid not in (None, first))
        assert tsqd.restarts == 1 and tsqd.last_exit != 0
        assert "fake tsqd on" in tsqd.log_tail()
        # restarted from the Configuration tab
        second = tsqd.pid
        tsqd.restart_now()
        wait_for(lambda: tsqd.state == "running" and tsqd.pid not in (None, second))
    finally:
        tsqd.stop()
    assert tsqd.status()["state"] == "stopped" and supervisor.healthy(tsqd.url) is None


def test_tsqd_that_cannot_start_is_given_up(tmp_path, fake_tsqd, monkeypatch):
    from testsuit.app import supervisor

    monkeypatch.setattr(supervisor, "BACKOFF", (0.05,))
    monkeypatch.setenv("FAKE_TSQD_FAIL", "1")
    config = AppConfig(modes=["sequencer"], sequencer={"listen": f"127.0.0.1:{free_port()}"})
    told = []
    tsqd = tsqd_of(config, fake_tsqd, tmp_path / "tsqd.log", on_exit=told.append)
    tsqd.start()
    try:
        wait_for(lambda: tsqd.state == "failed", 60)
        assert "right after its start" in tsqd.detail and tsqd.last_exit == 2
        # why it ended: in the state the banner shows, in its log, and told to testsuit's launch log each time
        assert "exit code 2: sequencer settings not valid" in tsqd.detail
        assert tsqd.log_tail().count("sequencer settings not valid") == 2 * supervisor.MAX_QUICK_EXITS
        assert len(told) == supervisor.MAX_QUICK_EXITS and "sequencer settings not valid" in told[0]
    finally:
        tsqd.stop()


def test_why_tsqd_ended():
    from testsuit.app.supervisor import exit_text, reason
    assert reason(["2026-12-03 INFO testsuit.sequencer: tsqd: configuration /app/config.toml",
                   "tsqd: lab inventory not found: '/app/lab/lab.yml'"]) == "lab inventory not found: '/app/lab/lab.yml'"
    assert reason(["Traceback (most recent call last):", '  File "x.py"', "ImportError: no module x", ""]) \
        == "ImportError: no module x"
    assert reason(["something", "last words"]) == "last words" and reason([]) == ""
    assert exit_text(2) == "exit code 2" and exit_text(-9) == "killed by SIGKILL"


def test_tsqd_elsewhere_or_already_running(tmp_path, fake_tsqd):
    import subprocess
    port = free_port()
    proc = subprocess.Popen([*fake_tsqd, "--listen", f"127.0.0.1:{port}"])
    try:
        # sequencer.url: not started, only probed
        remote = tsqd_of(AppConfig(sequencer={"url": f"http://127.0.0.1:{port}"}), fake_tsqd, tmp_path / "x.log")
        remote.start()
        wait_for(lambda: remote.status()["state"] == "running")
        assert remote.status()["managed"] is False
        with pytest.raises(RuntimeError):
            remote.restart_now()
        # one already answering on its port: used as it is, not stopped with testsuit
        adopted = tsqd_of(AppConfig(sequencer={"listen": f"127.0.0.1:{port}"}), fake_tsqd, tmp_path / "y.log")
        adopted.start()
        assert adopted.adopted and adopted.status()["state"] == "running" and not adopted.status()["managed"]
        adopted.stop()
        assert proc.poll() is None
    finally:
        proc.kill()
        proc.wait()
    assert remote.status()["state"] == "unreachable"


# ── the server: one port, the modes behind it ────────────────────────────

def test_server_both_modes(tmp_path, home, fake_tsqd):
    from testsuit.app.server import create_app

    folder = tmp_path / "tests"
    (folder / "scenario").mkdir(parents=True)
    (tmp_path / "logo.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>")
    toml = tmp_path / "testsuit.toml"
    tsq_port = free_port()
    toml.write_text(textwrap.dedent(f'''
        modes = ["sequencer", "exploit"]
        title = "Rail lab"
        logo = "logo.svg"
        [exploit]
        folder = "tests"
        [sequencer]
        listen = "127.0.0.1:{tsq_port}"
    '''))
    config = load_config(toml)
    tsqd = tsqd_of(config, fake_tsqd, home / "tsqd.log")
    tsqd.start()
    stopped = []
    app = create_app(config, tsqd=tsqd, stop=lambda: stopped.append(1), plugins=False)
    port = free_port()
    server = serve(app, port)
    url = f"http://127.0.0.1:{port}"
    try:
        wait_for(lambda: tsqd.state == "running")
        info = requests.get(f"{url}/app/info").json()
        assert info["app"] == "testsuit" and info["title"] == "Rail lab" and bare(info["logo"]) == "app/logo.svg"
        assert info["modes"] == info["available"] == ["sequencer", "exploit"] and info["local"] and info["stoppable"]
        assert info["sequencer"]["state"] == "running" and info["config"] == str(toml)
        assert requests.get(f"{url}/app/logo.svg").status_code == 200
        assert {r["key"] for r in requests.get(f"{url}/app/config").json()} >= {"modes", "exploit.folder"}
        assert isinstance(requests.get(f"{url}/app/plugins").json(), list)
        # the exploit mode, under /x, on its folder
        assert requests.get(f"{url}/x/mode").json()["folder"] == str(folder)
        assert requests.get(f"{url}/x/criteria").status_code == 200
        # the sequencer's API, passed through: query, body and headers; an event stream as it comes
        echo = requests.post(f"{url}/seq/echo?a=1&b=two", json={"x": 1}).json()
        assert echo == {"body": '{"x": 1}', "query": "a=1&b=two", "type": "application/json"}
        assert requests.get(f"{url}/seq/health").json()["ok"] is True
        with requests.get(f"{url}/seq/events", stream=True, timeout=10) as r:
            assert r.headers["content-type"].startswith("text/event-stream")
            lines = r.iter_lines()
            assert next(lines) == b": connected"
            assert b"event: run" in [next(lines) for _ in range(3)]
        assert "fake tsqd on" in requests.get(f"{url}/app/sequencer/log").json()["text"]
        # the UI is served (when built), and the root leads to it
        assert requests.get(f"{url}/", allow_redirects=False).headers["location"] == "ui/"
        # tsqd gone: a clear 503
        tsqd.stop()
        r = requests.get(f"{url}/seq/health")
        assert r.status_code == 503 and "does not answer" in r.json()["detail"]
        assert requests.post(f"{url}/app/stop").json() == {"stopping": True} and stopped == [1]
    finally:
        tsqd.stop()
        server.should_exit = True
        server.thread.join(10)


def test_launch_log_in_every_mode(tmp_path, home):
    from fastapi.testclient import TestClient

    from testsuit.app.server import create_app
    log = tmp_path / "testsuit.log"
    log.write_text("".join(f"line {i}\n" for i in range(10)) + "sequencer: tsqd ended (exit code 2: no lab)\n")
    with TestClient(create_app(AppConfig(), plugins=False, log=log)) as client:      # the exploit mode alone
        r = client.get("/app/log", params={"lines": 2}).json()
        assert r["file"] == str(log) and r["text"] == "line 9\nsequencer: tsqd ended (exit code 2: no lab)\n"


def test_server_exploit_only_and_local_only_routes(tmp_path, home):
    from fastapi.testclient import TestClient

    from testsuit.app.server import create_app, is_local
    app = create_app(AppConfig(), plugins=False)
    with TestClient(app) as client:
        info = client.get("/app/info").json()
        assert info["modes"] == ["exploit"] and info["sequencer"] is None and info["stoppable"] is False
        assert bare(info["logo"]) == "app/logo.svg" and client.get("/app/logo.svg").status_code == 200   # testsuit's icon
        assert bare(info["icon"]) == "app/icon.ico" and client.get("/app/icon.ico").status_code == 200   # the tab icon: testsuit's own
        assert client.get("/app/icon.png").status_code == 404
        assert client.get("/x/mode").json()["folder"] is None          # nothing remembered: the folder picker
        assert client.get("/seq/health").status_code == 404
        assert client.post("/app/stop").status_code == 400
        assert client.get("/app/sequencer/log").status_code == 404
        assert client.get("/app/log").status_code == 404                # no launch log given
        # through a reverse proxy on this machine: not local
        assert client.get("/x/mode", headers={"X-Forwarded-For": "10.1.2.3"}).status_code == 403
        assert client.get("/app/info", headers={"Forwarded": "for=10.1.2.3"}).json()["available"] == []
    # the exploit mode and stop answer only this machine
    assert is_local("127.0.0.1") and is_local("::1") and not is_local("10.1.2.3") and not is_local(None)
    with TestClient(app, client=("10.1.2.3", 5000)) as client:
        assert client.get("/x/mode").status_code == 403 and client.post("/app/stop").status_code == 403
        info = client.get("/app/info").json()
        assert info["available"] == [] and info["local"] is False


# ── the testsuit command ─────────────────────────────────────────────────

def test_command_start_status_stop(tmp_path, home, fake_tsqd, monkeypatch, capsys):
    from testsuit.app import supervisor
    from testsuit.misc import browser

    opened = []
    monkeypatch.setattr(browser, "uses_desktop_openers", lambda: False)
    monkeypatch.setattr(browser.webbrowser, "open", lambda u: opened.append(u) or True)
    monkeypatch.setattr(supervisor, "tsqd_command", lambda: fake_tsqd)
    port, tsq_port = free_port(), free_port()
    (tmp_path / "testsuit.toml").write_text(textwrap.dedent(f'''
        modes = ["exploit", "sequencer"]
        [ui]
        listen = "127.0.0.1:{port}"
        [sequencer]
        listen = "127.0.0.1:{tsq_port}"
    '''))
    (tmp_path / "work").mkdir()
    assert cli.main(["status"]) == 1
    assert "not running" in capsys.readouterr().out
    assert cli.main(["--folder", str(tmp_path / "nope")]) == 2
    result = []
    thread = threading.Thread(target=lambda: result.append(cli.main(["start", "--folder", str(tmp_path / "work")])), daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{port}"
    wait_for(lambda: cli.running_app(url) and cli.running_app(url)["sequencer"]["state"] == "running", 60)
    wait_for(lambda: opened)
    assert opened == [f"{url}/ui/"]
    assert requests.get(f"{url}/x/mode").json()["folder"] == str(tmp_path / "work")

    capsys.readouterr()
    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert f"running at {url}/ui/" in out and "exploit, sequencer" in out and "tsqd running, pid" in out
    tsqd_pid = cli.running_app(url)["sequencer"]["pid"]

    # launched again (a second click on the shortcut): the running app opens, on the folder asked for
    assert cli.main(["--folder", str(tmp_path)]) == 0
    assert opened[-1] == f"{url}/ui/" and requests.get(f"{url}/x/mode").json()["folder"] == str(tmp_path)

    assert cli.main(["stop"]) == 0
    thread.join(30)
    assert result == [0] and cli.running_app(url) is None
    with pytest.raises(OSError):        # its tsqd stopped with it
        wait_for(lambda: os.kill(tsqd_pid, 0), 5)
    text = cli.log_file().read_text()
    assert "launch: testsuit start --folder" in text and "listening (+" in text and "stopped" in text
    assert cli.main(["stop"]) == 1


def test_command_background(tmp_path, home, monkeypatch, capsys):
    """--background (the portable testsuit.cmd from its shortcut): the server in a process of its own, testsuit
    returning once it answers; launched again, the browser opens on it; testsuit stop stops it."""
    from testsuit.misc import browser

    opened = []
    monkeypatch.setattr(browser, "uses_desktop_openers", lambda: False)
    monkeypatch.setattr(browser.webbrowser, "open", lambda u: opened.append(u) or True)
    port = free_port()
    (tmp_path / "testsuit.toml").write_text(f'modes = ["exploit"]\n[ui]\nlisten = "127.0.0.1:{port}"\n')
    url = f"http://127.0.0.1:{port}"
    # a server that cannot start: why, from what it printed, and its exit code
    assert cli.main(["--background", "--folder", str(tmp_path / "nope")]) == 2
    assert "no folder" in capsys.readouterr().err and cli.running_app(url) is None
    (tmp_path / "work").mkdir()
    try:
        assert cli.main(["--background", "--folder", "work"]) == 0
        assert cli.running_app(url) is not None and opened == [f"{url}/ui/"]
        assert "runs in the background" in capsys.readouterr().out
        assert requests.get(f"{url}/x/mode").json()["folder"] == str(tmp_path / "work")
        # clicked again: the browser opens on the running one, nothing else starts
        assert cli.main(["--background"]) == 0
        assert opened == [f"{url}/ui/"] * 2 and "already running" in capsys.readouterr().out
        assert cli.main(["status"]) == 0
    finally:
        cli.main(["stop"])
    assert cli.running_app(url) is None
    text = cli.log_file().read_text()
    assert "started in the background: pid" in text and "answered after" in text
    assert cli.expected_modules(["exploit"]) > 100       # the count of modules of that start, for the next one

def test_startup_progress(tmp_path, home, monkeypatch, capsys):
    """What --background shows while the server starts: the phase and the modules loaded, from the file the server
    rewrites; a bar once the count of the last start of the same modes is known."""
    file = tmp_path / "starting.txt"
    progress = cli.StartupProgress(str(file))
    progress.set("loading the app")
    wait_for(lambda: file.is_file() and "loading the app" in file.read_text())
    count, last, phase = file.read_text().strip("\n").split("\t")
    assert int(count) > 10 and last and phase == "loading the app"
    monkeypatch.setattr(cli, "SHIPPED_STARTUP", tmp_path / "startup-modules.txt")
    assert cli.expected_modules(["exploit"]) is None
    (tmp_path / "startup-modules.txt").write_text("exploit 1234\n")    # measured by the portable build
    assert cli.expected_modules(["exploit"]) == 1234 and cli.expected_modules(["exploit", "sequencer"]) is None
    progress.finish(["exploit"])
    assert file.read_text().endswith("\tready\n")
    assert cli.expected_modules(["exploit"]) == len(sys.modules) and cli.expected_modules(["sequencer"]) is None
    cli.StartupProgress(str(file)).finish(["exploit", "sequencer"])       # one count per set of modes
    assert cli.expected_modules(["exploit"]) and cli.expected_modules(["exploit", "sequencer"])

    file.write_text("500\tfastapi\tloading the app\n")
    view = cli.ProgressView(file, 1000)
    assert view.line(*view.read()).endswith("[######------] 50%  loading the app (500 modules, fastapi)")
    assert "%" not in cli.ProgressView(file, None).line(*view.read())
    file.write_text("5")                                          # caught while being written
    assert view.read() == (0, "", "starting Python")
    file.write_text("500\tfastapi\tloading the app\n")
    view.show()     # not a console (pytest): a line per new phase
    view.show()
    assert capsys.readouterr().out.count("loading the app (+") == 1


def test_command_errors(tmp_path, home, capsys):
    (tmp_path / "testsuit.toml").write_text('modes = ["exploit"]\n[ui]\nlisten = "x"\n')
    assert cli.main(["--no-browser"]) == 2
    assert "invalid configuration" in capsys.readouterr().err
    (tmp_path / "testsuit.toml").write_text('modes = ["sequencer"]\n')
    assert cli.main(["--folder", str(tmp_path)]) == 2
    assert "exploit mode, which is off" in capsys.readouterr().err


# ── behind a reverse proxy ───────────────────────────────────────────────

def test_behind_a_reverse_proxy(tmp_path, home, fake_tsqd):
    """ui.base_path (a proxy passing its sub-path on), exploit.remote, the event stream not buffered."""
    from fastapi.testclient import TestClient

    from testsuit.app.server import create_app
    (tmp_path / "ui-config.toml").write_text(textwrap.dedent(f'''
        modes = ["sequencer", "exploit"]
        [ui]
        base_path = "/testsuit/"
        public_url = "https://lab.example.org/testsuit/"
        trusted_proxies = ["127.0.0.1"]
        [sequencer]
        listen = "127.0.0.1:{free_port()}"
    '''))
    config = load_config(tmp_path / "ui-config.toml")
    assert config.ui.base_path == "/testsuit" and config.public_url == "https://lab.example.org/testsuit"
    assert config.local_url.endswith("/testsuit")
    tsqd = tsqd_of(config, fake_tsqd, home / "tsqd.log")
    tsqd.start()
    try:
        wait_for(lambda: tsqd.state == "running")
        port = free_port()
        server = serve(create_app(config, tsqd=tsqd, plugins=False), port)
        url = f"http://127.0.0.1:{port}"
        try:
            get = lambda path, **kw: requests.get(url + path, allow_redirects=False, **kw)  # noqa: E731
            assert get("/testsuit").headers["location"] == "/testsuit/ui/"
            assert get("/testsuit/").headers["location"] == "ui/"
            assert get("/other").headers["location"] == "/testsuit/ui/"
            info = get("/testsuit/app/info").json()
            assert info["url"] == "https://lab.example.org/testsuit" and info["available"] == ["sequencer", "exploit"]
            assert get("/testsuit/x/mode").status_code == 200
            assert get("/testsuit/x/mode", headers={"X-Forwarded-For": "10.1.2.3"}).status_code == 403
            assert get("/testsuit/seq/health").json()["ok"] is True
            with requests.get(f"{url}/testsuit/seq/events", stream=True, timeout=10) as r:
                assert r.headers["x-accel-buffering"] == "no"
        finally:
            server.should_exit = True
            server.thread.join(10)
        # exploit.remote: the exploit mode through the (authenticating) proxy too
        config.exploit.remote = True
        with TestClient(create_app(config, tsqd=tsqd, plugins=False)) as client:
            assert client.get("/testsuit/x/mode", headers={"X-Forwarded-For": "10.1.2.3"}).status_code == 200
            assert client.get("/testsuit/app/info", headers={"Forwarded": "for=10.1.2.3"}).json()["available"] == ["sequencer", "exploit"]
    finally:
        tsqd.stop()
    with pytest.raises(ConfigError, match="base_path"):
        load_config_text(tmp_path, '[ui]\nbase_path = "/a?b"\n')
    with pytest.raises(ConfigError, match="public_url"):
        load_config_text(tmp_path, '[ui]\npublic_url = "lab/testsuit"\n')


def load_config_text(tmp_path, text):
    (tmp_path / "t.toml").write_text(text)
    return load_config(tmp_path / "t.toml")


def test_tab_icon_of_the_toml(tmp_path):
    """icon of testsuit.toml: a file served for the browser tab, or an http(s) URL."""
    from fastapi.testclient import TestClient

    from testsuit.app.server import create_app
    (tmp_path / "lab.png").write_bytes(b"\x89PNG")
    for icon, expected in (("lab.png", "app/icon.png"), ("https://example.org/f.ico", "https://example.org/f.ico"),
                           ("missing.ico", None)):
        file = tmp_path / "testsuit.toml"
        file.write_text(f'icon = "{icon}"\n')
        with TestClient(create_app(load_config(file), plugins=False)) as client:
            assert bare(client.get("/app/info").json()["icon"]) == expected
            if expected == "app/icon.png":
                assert client.get(client.get("/app/info").json()["icon"]).content == b"\x89PNG"


def test_a_changed_tab_icon_gets_a_new_url(tmp_path):
    """The image URLs carry a version of the file: browsers keep tab icons in a cache that a reload does not
    refresh, so a changed file must be served at another URL."""
    from fastapi.testclient import TestClient

    from testsuit.app.config import AppConfig
    from testsuit.app.server import create_app
    (tmp_path / "lab.ico").write_bytes(b"old")
    file = tmp_path / "testsuit.toml"
    file.write_text('icon = "lab.ico"\nlogo = "lab.ico"\n')
    with TestClient(create_app(load_config(file), plugins=False)) as client:
        before = client.get("/app/info").json()
        assert before["icon"].startswith("app/icon.ico?v=") and before["logo"].startswith("app/logo.ico?v=")
        (tmp_path / "lab.ico").write_bytes(b"newer")
        os.utime(tmp_path / "lab.ico", ns=(1, 1))
        after = client.get("/app/info").json()
        assert after["icon"] != before["icon"] and after["logo"] != before["logo"]
        assert client.get(after["icon"]).content == b"newer"
        assert client.get(after["icon"]).headers["cache-control"] == "no-cache"   # browsers check it again
    with TestClient(create_app(AppConfig(), plugins=False)) as client:   # testsuit's own icon: another URL too
        assert client.get("/app/info").json()["icon"] != before["icon"]


def test_a_changed_config_is_noticed_and_reloaded(tmp_path):
    """The page asks every ui.watch_config whether testsuit.toml changed, and offers to reload it."""
    from fastapi.testclient import TestClient

    from testsuit.app.config import load_config
    from testsuit.app.server import create_app
    file = tmp_path / "testsuit.toml"
    file.write_text('[sources.a]\ntype = "influxdbV3"\nurl = "http://a:8181"\n')
    config = load_config(file)
    assert config.ui.watch_config_seconds == 5
    with TestClient(create_app(config, plugins=False)) as client:
        assert client.get("/app/info").json()["watch_config"] == 5
        assert client.get("/app/config/changed").json() == {"changed": False}
        file.write_text('[sources.a]\ntype = "influxdbV3"\nurl = "http://a:8181"\n[sources.b]\ntype = "clickhouse"\n'
                        '[ui]\ntheme = "teal"\n')
        assert client.get("/app/config/changed").json() == {"changed": True}
        r = client.post("/app/config/reload").json()
        assert r["reloaded"] and r["restart"] == ["ui.theme"]
        assert client.get("/app/config/changed").json() == {"changed": False}
        assert [s["name"] for s in client.get("/x/extract/sources").json()["sources"]] == ["a", "b"]
        file.write_text('[sources.a]\ntype = "nope"\ncolour = 1\n[ui]\nwatch_config = "soon"\n')
        bad = client.post("/app/config/reload")
        assert bad.status_code == 422 and "watch_config" in bad.json()["detail"]
        assert client.get("/app/config/changed").json() == {"changed": True}
    file.write_text('[ui]\nwatch_config = "off"\n')
    assert load_config(file).ui.watch_config_seconds == 0
