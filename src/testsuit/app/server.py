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

"""The web server of the ``testsuit`` app: one port, one web UI, the modes of testsuit.toml behind it.

- ``/ui/``: the web UI (built from the repository's ui/ folder), which shows the tabs of the modes on;
- ``/app/...``: the app itself: its modes and their state (``/app/info``), its settings, its logo, splash and Home images, stop;
- ``/x/...``: the exploit mode (testsuit.exploit.editor.standalone), in this process;
- ``/seq/...``: the sequencer mode: the REST API of tsqd, passed through to the tsqd testsuit started
  (testsuit.app.supervisor), or to the one of ``sequencer.url``.

The exploit mode runs the user's own code and reads any file of the machine: it answers only requests
from this machine, whatever ``ui.listen`` (stopping the app too); a request through a reverse proxy
(X-Forwarded-For, Forwarded, X-Real-IP) never counts as one, unless ``exploit.remote``. Every URL of the UI
is relative: behind a reverse proxy, the app works under a sub-path the proxy strips, or one it passes on
(``ui.base_path``). Live updates are Server-Sent Events (``/seq/events``, sent with ``X-Accel-Buffering: no``),
no websocket.

With an ``[auth]`` section, every request needs a logged-in user (testsuit.auth): ``/app/auth/...`` logs in with
the OIDC provider, the routes are checked by app role (testsuit.auth.guard), and the user's access token is passed
on to tsqd, which checks it again.
"""
from __future__ import annotations

import contextlib
import ipaddress
import sys
from collections import deque
from pathlib import Path
from typing import Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse

from testsuit.app.config import AppConfig

UI_DIR = Path(__file__).resolve().parent / "ui"
DEFAULT_ICON = Path(__file__).resolve().parent / "testsuit.ico"   # the tab icon, when testsuit.toml names no icon
REVALIDATE = {"Cache-Control": "no-cache"}   # the UI's images: kept by browsers, but checked again (they are small)
DEFAULT_LOGO = Path(__file__).resolve().parent / "logo.svg"     # testsuit's icon, when testsuit.toml names no logo

# not passed through the proxy (RFC 9110, section 7.6.1), and those the server sets itself
HOP_HEADERS = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer",
               "transfer-encoding", "upgrade", "host"}


# the version of the app deployed with testsuit (the lab's or product's release, a container image tag...): set by
# whoever deploys it, shown in the Configuration tab with testsuit's own
APP_VERSION_ENV = "TESTSUIT_APP_VERSION"


def app_version() -> str | None:
    import os
    return os.environ.get(APP_VERSION_ENV, "").strip() or None


def is_local(host: str | None) -> bool:
    if not host:
        return False
    if host in ("localhost", "testclient"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def route_path(scope) -> str:
    """The path of a request under the base path (ui.base_path, ASGI root_path)."""
    path, root = scope["path"], scope.get("root_path", "")
    return path[len(root):] or "/" if root and (path == root or path.startswith(root + "/")) else path


class BasePath:
    """Serves an app under a base path (ui.base_path), for a reverse proxy that passes its sub-path on:
    /testsuit/ui/ is the UI, as /ui/ is without it (the ASGI root_path, the paths kept whole). Anything
    outside it is redirected to the UI."""

    def __init__(self, app, base: str) -> None:
        self.app, self.base = app, base
        self.state = app.state

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            path = scope["path"]
            if path == self.base and scope["type"] == "http":
                return await RedirectResponse(f"{self.base}/ui/")(scope, receive, send)
            if path.startswith(self.base + "/"):
                scope = {**scope, "root_path": scope.get("root_path", "") + self.base}
            elif scope["type"] == "http":
                response = RedirectResponse(f"{self.base}/ui/")
                return await response(scope, receive, send)
        await self.app(scope, receive, send)


def is_local_request(request) -> bool:
    """Whether a request comes from this machine itself: not through a reverse proxy (which, on this machine,
    connects from 127.0.0.1 on behalf of any browser), so a forwarded request never counts as local."""
    headers = request.headers
    if any(h in headers for h in ("x-forwarded-for", "forwarded", "x-real-ip")):
        return False
    return is_local(request.client.host if request.client else None)


def create_app(config: AppConfig, tsqd=None, stop: Callable[[], None] | None = None,
               folder: str | Path | None = None, log: Path | None = None, plugins: bool = True):
    """:param tsqd: the Tsqd of the sequencer mode (testsuit.app.supervisor), None when it is off
    :param stop: stops the server (POST /app/stop: the Stop button, ``testsuit stop``)
    :param folder: the folder of the exploit mode (None: exploit.folder, else the last one, else the picker)
    :param log: the launch log of the app"""
    import httpx
    from starlette.background import BackgroundTask

    from testsuit import __version__

    exploit_app = None
    catalogs: list = []                       # those a reloaded testsuit.toml replaces (the exploit mode's)
    if config.on("exploit"):
        from testsuit.datasources import Catalog
        from testsuit.exploit.editor import standalone
        from testsuit.remotefiles import RemoteFiles
        if folder is None:
            folder = config.path(config.exploit.folder)        # else the default workspace of the last launch
        configured = [config.path(f) for f in [config.exploit.folder, *config.exploit.folders] if f]
        exploit_app = standalone.create_app(folder, plugins=plugins, results=config.path(config.exploit.results),
                                            folders=configured,
                                            remember=True, data_roots=sequencer_data_roots(config, tsqd), log=log,
                                            catalog=(catalog := Catalog.from_config(config)),
                                            tools=config.tools.enabled,
                                            tool_limits={"max_jobs": config.tools.max_jobs,
                                                         "memory_reserve": config.tools.memory_reserve},
                                            plot_live=config.plot.live_settings(),
                                            files=RemoteFiles.from_config(config, catalog))
        catalogs.append(catalog)

    client: httpx.AsyncClient | None = None
    streams: set = set()     # the responses passed through and still open (the event streams)

    @contextlib.asynccontextmanager
    async def lifespan(_app):
        nonlocal client
        client = httpx.AsyncClient(timeout=httpx.Timeout(None, connect=5.0))
        try:
            yield
        finally:
            await close_streams()
            await client.aclose()
            if exploit_app is not None:
                exploit_app.state.workspaces.close()

    async def close_streams() -> None:
        for response in list(streams):
            with contextlib.suppress(Exception):
                await response.aclose()
        streams.clear()

    app = FastAPI(title="testsuit", version=__version__, lifespan=lifespan)
    app.state.config = config
    app.state.tsqd = tsqd
    app.state.exploit = exploit_app
    app.state.close_streams = close_streams

    remote = config.exploit.remote

    login = None
    if config.auth is not None:
        from testsuit.auth.login import Login
        from testsuit.auth.oidc import provider_for
        login = Login(config.auth, provider_for(config.auth, config.base_dir), config.public_url)
        login.add_routes(app)
    app.state.login = login

    def user_of_request(request):
        return (request.scope.get("state") or {}).get("user")

    def me(request) -> dict:
        """Who is logged in, their app role and OIDC roles, the sources and destinations they may use."""
        user = user_of_request(request)
        if login is None or user is None:
            return {"enabled": login is not None, "user": None}
        from testsuit.datasources import Catalog
        catalog = Catalog.from_config(config)
        allowed = {kind: [{"name": e["name"], "label": e["label"], "type": e["typeLabel"]}
                          for e in catalog.listing(kind, user=user)] for kind in ("sources", "destinations")}
        return {"enabled": True, "user": user.public(), **allowed, "logout": "app/auth/logout"}

    @app.get("/app/auth/me")
    async def auth_me(request: Request):
        return me(request)

    def allowed(request) -> bool:
        return remote or is_local_request(request)

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        # the exploit mode runs the user's code and reads any file: only from this machine (unless exploit.remote)
        path = route_path(request.scope)
        if (path.startswith("/x/") or path == "/app/stop") and not allowed(request):
            return JSONResponse({"detail": "only from the machine testsuit runs on"}, status_code=403)
        return await call_next(request)

    # ── the app ────────────────────────────────────────────────────────

    def versioned(url: str, file: Path) -> str:
        """The URL of an image file with a version of the file (its modification time and size): a changed file
        gets a new URL, so browsers do not show a copy they cached (they keep tab icons in a cache of their own,
        that a reload does not refresh)."""
        try:
            st = file.stat()
        except OSError:
            return url
        return f"{url}?v={st.st_mtime_ns:x}-{st.st_size:x}"

    def logo_file() -> Path | None:
        # logo of testsuit.toml, else testsuit's own icon
        return config.logo_file if config.logo else DEFAULT_LOGO

    def logo_url() -> str | None:
        if config.logo and config.logo.startswith(("http://", "https://")):
            return config.logo
        file = logo_file()
        return versioned(f"app/logo{file.suffix}", file) if file and file.is_file() else None

    def icon_file() -> Path | None:
        return config.icon_file if config.icon else DEFAULT_ICON

    def icon_url() -> str | None:
        if config.icon and config.icon.startswith(("http://", "https://")):
            return config.icon
        file = icon_file()
        return versioned(f"app/icon{file.suffix.lower()}", file) if file and file.is_file() else None

    from testsuit.app.config import TOOLS

    def splash(request) -> dict | None:
        """The splash screen of the UI: how long it stays, its image (None: the logo and title), and the login
        session it is for (a digest of the session cookie, never the cookie itself; None without a login: the
        UI shows it once a day)."""
        settings = config.ui.splash
        if not settings.enabled or settings.duration <= 0:
            return None
        image = settings.image
        if image and not image.startswith(("http://", "https://")):
            file = config.splash_file
            image = versioned(f"app/splash{file.suffix}", file) if file and file.is_file() else None
        session = None
        if login is not None:
            import hashlib

            from testsuit.auth.login import COOKIE, cookie_of
            sid = cookie_of(request.scope, COOKIE)
            session = hashlib.sha256(sid.encode()).hexdigest()[:16] if sid else None
        return {"duration": settings.duration, "fade_in": settings.fade_in, "fade_out": settings.fade_out, "image": image, "session": session, "text": settings.text,
                "font": settings.font, "font_size": settings.font_size, "color": settings.color, "color_dark": settings.color_dark or settings.color}

    def bullet_of(index: int, bullet) -> dict:
        """A button as the UI gets it: an icon that is an image file is served at app/home/icon/<position><suffix>."""
        data = bullet.model_dump(exclude={"roles"})
        if bullet.icon_is_file:
            file = config.home_icon_file(index)
            data["icon"] = versioned(f"app/home/icon/{index}{file.suffix.lower()}", file) if file and file.is_file() else None
        return data

    def home(request) -> dict | None:
        """The Home page of the UI: its background images, its side label, and the buttons this user sees (those
        of their roles)."""
        if not config.home_on:
            return None
        settings = config.ui.home

        def image(value: str | None, dark: bool) -> str | None:
            if not value or value.startswith(("http://", "https://")):
                return value
            file = config.home_file(dark)
            return versioned(f"app/home/{'dark' if dark else 'light'}{file.suffix}", file) if file and file.is_file() else None
        user = user_of_request(request) if login is not None else None
        return {"background": image(settings.background, False),
                "background_dark": image(settings.background_dark, True) if settings.background_dark else None,
                "label": settings.label, "label_color": settings.label_color,
                "label_font": settings.label_font, "label_font_size": settings.label_font_size,
                "default": settings.bullets is None,
                "bullets": [bullet_of(i, b) for i, b in enumerate(config.home_bullets()) if b.visible_to(user)]}

    @app.get("/app/info")
    async def info(request: Request):
        """What the UI shows: the title and logo, the modes on (those this viewer can use: the exploit mode
        only from this machine), and the state of the sequencer's tsqd."""
        import asyncio
        local = allowed(request)
        sequencer = await asyncio.to_thread(tsqd.status) if tsqd is not None else None
        return {"app": "testsuit", "testsuit": __version__, "app_version": app_version(), "title": config.title, "logo": logo_url(), "icon": icon_url(), "remember_secrets": config.ui.remember_secrets_seconds, "watch_config": config.ui.watch_config_seconds if config.file else 0, "theme": config.ui.theme,
                "modes": config.modes, "available": [m for m in config.modes if m != "exploit" or local],
                "local": local, "stoppable": stop is not None and local, "config": str(config.file) if config.file else None,
                "url": config.public_url, "sequencer": sequencer, "auth": me(request),
                "tools": [{"name": t, "label": TOOLS[t]} for t in config.tools.enabled],
                "splash": splash(request), "home": home(request)}

    @app.get("/app/config")
    async def settings():
        """testsuit.toml: every setting, its value and where it comes from."""
        return [{"key": k, "value": v if isinstance(v, (int, float, str, bool, list, type(None))) else str(v),
                 "source": s} for k, v, s in config.describe()]

    def config_stamp() -> str | None:
        """What testsuit.toml is now on disk (its size and content digest): None when there is no file."""
        import hashlib
        try:
            return hashlib.sha256(config.file.read_bytes()).hexdigest() if config.file else None
        except OSError:
            return "missing"

    loaded = {"stamp": config_stamp()}

    @app.get("/app/config/changed")
    async def config_changed():
        """Whether testsuit.toml changed on disk since it was loaded (the page asks every ui.watch_config)."""
        return {"changed": config.file is not None and config_stamp() != loaded["stamp"]}

    @app.post("/app/config/reload")
    async def config_reload():
        """Load testsuit.toml again: the sources, destinations and Grafana apply at once, the other settings at
        the next start. A file that does not load changes nothing."""
        from testsuit.app.config import ConfigError, load_config
        from testsuit.datasources import Catalog
        if config.file is None:
            raise HTTPException(409, "no testsuit.toml to reload")
        stamp = config_stamp()
        try:
            fresh = load_config(config.file)
        except ConfigError as e:
            raise HTTPException(422, str(e)) from e
        before = {k: v for k, v, _ in config.describe()}
        config.sources, config.destinations, config.grafana = fresh.sources, fresh.destinations, fresh.grafana
        for catalog in catalogs:
            catalog.replace(Catalog.from_config(config))
        loaded["stamp"] = stamp
        after = {k: v for k, v, _ in fresh.describe()}
        restart = sorted(k for k in after if before.get(k) != after[k] and not k.startswith(("sources", "destinations", "grafana")))
        return {"reloaded": True, "restart": restart}

    @app.get("/app/plugins")
    async def plugins_():
        """The testsuit plugins of this process (those of tsqd are at /seq/plugins)."""
        from testsuit.plugins import plugins_report
        return plugins_report()

    @app.get("/app/about")
    async def about():
        """The versions (the Configuration tab): testsuit's, Python's, and the app's own (APP_VERSION_ENV)."""
        import platform
        return {"testsuit": __version__, "python": f"{platform.python_version()} ({sys.executable})",
                "app_version": app_version(), "app_version_env": APP_VERSION_ENV,
                "config": str(config.file) if config.file else None, "log": str(log) if log else None}

    @app.get("/app/logo{suffix}", include_in_schema=False)
    async def logo(suffix: str):
        """The UI's logo image (logo of testsuit.toml), when it is a file."""
        file = logo_file()
        if file is None or not file.is_file():
            raise HTTPException(404, "no logo file (logo in testsuit.toml)")
        return FileResponse(file, headers=REVALIDATE)

    @app.get("/app/icon{suffix}", include_in_schema=False)
    async def icon(suffix: str):
        """The icon of the browser tab (icon of testsuit.toml, else testsuit's own), when it is a file."""
        file = icon_file()
        if file is None or not file.is_file() or file.suffix.lower() != suffix:
            raise HTTPException(404, "no icon file (icon in testsuit.toml)")
        return FileResponse(file, headers=REVALIDATE)

    @app.get("/app/splash{suffix}", include_in_schema=False)
    async def splash_image(suffix: str):
        """The image of the splash screen (ui.splash.image of testsuit.toml), when it is a file."""
        file = config.splash_file
        if file is None or not file.is_file() or file.suffix != suffix:
            raise HTTPException(404, "no splash image file (ui.splash.image in testsuit.toml)")
        return FileResponse(file, headers=REVALIDATE)

    @app.get("/app/home/{name}", include_in_schema=False)
    async def home_image(name: str):
        """A background image of the Home page (ui.home.background: light.<suffix>, background_dark: dark.<suffix>),
        when it is a file."""
        variant, dot, suffix = name.partition(".")
        suffix = dot + suffix
        file = config.home_file(variant == "dark") if variant in ("light", "dark") else None
        if file is None or not file.is_file() or file.suffix != suffix:
            raise HTTPException(404, "no such background image (ui.home in testsuit.toml)")
        return FileResponse(file, headers=REVALIDATE)

    @app.get("/app/home/icon/{name}", include_in_schema=False)
    async def home_icon(name: str):
        """The icon of a button of the Home page when it is an image file (ui.home.bullets icon): <position><suffix>."""
        index, _, suffix = name.partition(".")
        file = config.home_icon_file(int(index)) if index.isdigit() else None
        if file is None or not file.is_file() or file.suffix.lower() != "." + suffix:
            raise HTTPException(404, "no such icon file (ui.home.bullets of testsuit.toml)")
        return FileResponse(file, headers=REVALIDATE)

    @app.post("/app/stop")
    async def stop_server():
        """Stop testsuit: the tsqd it started, and the runs going on, stop too."""
        if stop is None:
            raise HTTPException(400, "this server cannot be stopped from the UI")
        stop()
        return {"stopping": True}

    @app.get("/app/log")
    async def launch_log(lines: int = 300):
        """The end of testsuit's launch log (testsuit.log): its starts, and why the tsqd it started ended."""
        if log is None:
            raise HTTPException(404, "no launch log")
        try:
            with open(log, encoding="utf-8", errors="replace") as f:
                text = "".join(deque(f, maxlen=min(max(lines, 1), 5000)))
        except OSError:
            text = ""
        return {"text": text, "file": str(log)}

    @app.get("/app/sequencer/log")
    async def sequencer_log(lines: int = 300):
        """The end of what the tsqd testsuit started printed."""
        if tsqd is None:
            raise HTTPException(404, "the sequencer mode is off")
        return {"text": tsqd.log_tail(min(max(lines, 1), 5000)), "file": str(tsqd.log)}

    @app.post("/app/sequencer/restart")
    async def sequencer_restart():
        """Stop the tsqd testsuit started and start it again."""
        import asyncio
        if tsqd is None:
            raise HTTPException(404, "the sequencer mode is off")
        try:
            await close_streams()
            await asyncio.to_thread(tsqd.restart_now)
        except RuntimeError as e:
            raise HTTPException(409, str(e)) from e
        return await asyncio.to_thread(tsqd.status)

    # ── the modes ──────────────────────────────────────────────────────

    if exploit_app is not None:
        app.mount("/x", exploit_app)

    if tsqd is not None:
        @app.api_route("/seq/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
                       include_in_schema=False)
        async def sequencer(path: str, request: Request):
            """The REST API of tsqd, passed through (event streams and downloads streamed as they come)."""
            url = httpx.URL(f"{tsqd.url}/{path}", query=request.url.query.encode())
            headers = [(k, v) for k, v in request.headers.items() if k.lower() not in HOP_HEADERS]
            if login is not None:
                # the session cookie stays here: tsqd gets the user's access token, and checks it itself
                token = (request.scope.get("state") or {}).get("access_token")
                headers = [(k, v) for k, v in headers if k.lower() not in ("cookie", "authorization", CSRF)]
                if token:
                    headers.append(("authorization", f"Bearer {token}"))
            body = request.stream() if request.method not in ("GET", "HEAD") else None
            upstream = client.build_request(request.method, url, headers=headers, content=body)
            try:
                response = await client.send(upstream, stream=True)
            except httpx.HTTPError as e:
                state = tsqd.status()
                raise HTTPException(503, f"the sequencer (tsqd at {tsqd.url}) does not answer: {state['state']}"
                                         f"{', ' + state['detail'] if state['detail'] else ''} ({type(e).__name__})") from e
            streams.add(response)

            async def body_of():
                try:
                    async for chunk in response.aiter_raw():
                        yield chunk
                except (httpx.HTTPError, RuntimeError):
                    return      # tsqd stopped, or the stream was closed as testsuit stops

            async def done():
                streams.discard(response)
                await response.aclose()

            out_headers = {k: v for k, v in response.headers.items()
                           if k.lower() not in HOP_HEADERS and k.lower() != "content-length"}
            if response.headers.get("content-type", "").startswith("text/event-stream"):
                out_headers["x-accel-buffering"] = "no"      # nginx: the events as they come, not buffered
            if "content-length" in response.headers and "content-encoding" not in response.headers:
                out_headers["content-length"] = response.headers["content-length"]
            return StreamingResponse(body_of(), status_code=response.status_code, headers=out_headers,
                                     background=BackgroundTask(done))

    # ── the web UI ─────────────────────────────────────────────────────

    if (UI_DIR / "index.html").is_file():
        from fastapi.staticfiles import StaticFiles
        app.mount("/ui", StaticFiles(directory=UI_DIR, html=True), name="ui")
    else:
        @app.get("/ui/", include_in_schema=False)
        async def no_ui():
            return HTMLResponse("<h1>testsuit</h1><p>The web UI is not built in this installation: "
                                "<code>cd ui && npm ci && npm run build</code> in the testsuit repository, then "
                                "reinstall. The REST API is at <a href='../docs'>/docs</a>.</p>")

    @app.get("/", include_in_schema=False)
    async def root():
        return RedirectResponse("ui/")      # relative: right behind a reverse proxy that strips its sub-path too

    served = app
    if login is not None:
        from testsuit.auth.guard import APP, EXPLOIT_APP, TSQD, Guard, Table
        tables = [Table(EXPLOIT_APP, "/x"), Table(TSQD, "/seq"), Table(APP)]
        served = LoginPages(Guard(app, tables, login.authenticate, route_path, name="testsuit"), login)
        served.state = app.state
    return BasePath(served, config.ui.base_path) if config.ui.base_path else served


CSRF = "x-testsuit"


class LoginPages:
    """With login on: the UI's page itself, opened without a session, goes to the login first (its scripts and
    styles stay open: they hold no data)."""

    PAGES = ("/", "/ui", "/ui/", "/ui/index.html")

    def __init__(self, app, login) -> None:
        self.app, self.login = app, login

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope.get("method") in ("GET", "HEAD") and route_path(scope) in self.PAGES:
            from testsuit.auth.login import bearer_of
            session = self.login.session_of(scope)
            if session is None and not bearer_of(scope):
                query = scope.get("query_string", b"").decode("latin-1")
                return await self.login.login_redirect("/ui/" + (f"?{query}" if query else ""))(scope, receive, send)
        await self.app(scope, receive, send)


def sequencer_data_roots(config: AppConfig, tsqd) -> list[tuple[str, Path]]:
    """The data of the sequencer's runs, for the exploit mode's pickers: the runs folder of the tsqd that
    testsuit starts (on this machine). Nothing for a tsqd running elsewhere."""
    if tsqd is None or not config.on("sequencer") or config.sequencer.url:
        return []
    try:
        from testsuit.sequencer.config import config_of
        runs = config_of(config).storage_path("runs")
    except Exception:   # the [sequencer] settings not valid: tsqd says so in its log
        return []
    return [("sequencer runs", runs)]
