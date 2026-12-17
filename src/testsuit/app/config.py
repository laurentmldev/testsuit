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

"""``testsuit.toml``: what the ``testsuit`` command starts (README, "The testsuit app").

One file names the modes to turn on and has one section per mode::

    modes = ["exploit", "sequencer"]   # default: ["exploit"]
    title = "Rail lab"                 # the UI's title (top bar and browser tab), and the sequencer reports'
    logo = "logo.svg"                  # an image before the title: a file, or an http(s) URL (default: testsuit's icon)
    icon = "testsuit.ico"              # the icon of the browser tab: a file (.ico, png, svg) or an http(s) URL (default: testsuit's)

    [ui]
    listen = "127.0.0.1:8650"          # the one port of the web UI
    browser = true                     # open the browser at the start
    base_path = "/testsuit"            # behind a reverse proxy that passes its sub-path on (default: none)
    public_url = "https://lab.example.org/testsuit"   # the URL users open, printed and shown
    trusted_proxies = ["127.0.0.1"]    # whose X-Forwarded-For and X-Forwarded-Proto are believed
    theme = "teal"                     # the color theme: blue (default), teal, forest, violet, copper, graphite

    [ui.splash]                        # the splash screen: once per login session (with [auth]), else once a day
    enabled = true
    duration = 1.0                     # seconds it stays (on a blank background: its content faded in, then all of it faded out, 1.2 s in, 0.8 s out by default)
    image = "splash.png"               # instead of the logo and title: a file, or an http(s) URL (default: none)

    [ui.home]                          # the Home page: big round buttons to the tabs, the tools, other apps
    enabled = true                     # default: on in the exploit mode alone, off with the sequencer
    background = "home.svg"            # its background image: a file, or an http(s) URL (default: none)
    background_dark = "home-dark.svg"  # the one of the dark theme (default: background)
    label = "Production"               # a vertical text along the left edge (default: none)
    label_color = "#c8372d"
    label_font = "Georgia, serif"      # its CSS font-family (default: the UI's)
    label_font_size = "40px"           # its CSS size (default: 6% of the window's height)
    [[ui.home.bullets]]                # default: one for each top-level tab and each tool
    title = "Grafana"
    url = "https://grafana.example.org"   # an http(s) URL (a new browser tab), or a route of the app as the browser shows it after #/: "exploit", "tools/extract"
    color = "#a855f7"
    icon = "chart"                     # a built-in icon, or an http(s) URL of an image (default: the tab's)
    roles = ["lab-viewer", "editor"]   # OIDC roles or app roles that see it (default: everybody)

    [exploit]                          # criteria editor, exploit_runner, Plot and Extract on workspaces (folders)
    folder = "~/tests"                 # the default workspace (default: the folder opened last; a picker the first time)
    folders = ["~/bench-a", "~/bench-b"]   # more shared workspaces (admins add others from the UI, editors personal ones)
    results = "..."                    # where the exploit_runner runs of shared workspaces are kept (default <folder>/exploit_results)
    remote = false                     # true: also for other machines and through a reverse proxy (it runs code!)

    [log]                              # tsqd.log rolls at midnight; old ones are deleted after keep
    keep = "30d"                       # a duration, or "forever" (default 30d)

    [cache]                            # where the file sources (S3, Nextcloud) are downloaded (testsuit.remotefiles)
    folder = "/data/testsuit-cache"    # default: the user's cache folder (~/.cache/testsuit/sources)
    reserve = "2GB"                    # free space kept: a sync that would leave less is refused (default 1GB)

    [sources.lab-influx]               # data sources and destinations of Extract, by name (testsuit.datasources)
    type = "influxdbV3"                # fields given are fixed, blank ones are filled by the user
    host = "http://influx:8181"
    token_file = "/run/secrets/influx" # secrets: <field>_file (a file of the host), or env:VAR
    [destinations.lab-clickhouse]
    type = "clickhouse"

    [tools]                            # the tools (default: all of them): each a top-level tab in the exploit
                                       # mode alone, subtabs of the Tools tab otherwise
    enabled = ["extract", "inspect", "delete", "grafana"]   # Extract (its modifier chain, derived parameters),
                                       # Inspect (stats, rate, gaps of parameters), Delete DB data, Grafana
                                       # datasource (only with [grafana])
    max_jobs = "auto"                  # Extract and Inspect jobs running at once, the others queued ("auto":
                                       # half the CPU cores)
    memory_reserve = "1GB"             # memory kept free: a parameter that would leave less waits

    [plot]                             # the Live mode of the Plot page (databases, appended CSV files)
    live = true                        # false: no Live toggle, and the server refuses to follow any source
    live_max_rate = 2.0                # refreshes per second at most, per source, whatever the number of pages
    live_window = "10m"                # the time frame the page starts with (the user changes it)
    live_max_window = "24h"            # the longest time frame the user may follow

    [git]                              # the certificates git checks on an https git server (testsuit.gittls)
    ssl_ca_info = "company-ca.pem"     # a CA bundle (PEM) that holds the server's certificate authority (default: git's own)
    ssl_backend = "schannel"           # Windows only: the Windows certificate store, as the browsers (default: Git for Windows')

    [grafana]                          # optional: the Grafana of the Grafana datasource tool (testsuit.datatools.grafana)
    url = "https://grafana.lab"
    user = "testsuit"                  # a Grafana server admin (any org), or token_file: a service account (one org)
    password_file = "/run/secrets/grafana"
    [grafana.orgs.lab]                 # an organization datasources may go to (name: its Grafana name, or id)
    roles = ["lab-data"]

    [auth]                             # optional: login with an OIDC provider (Keycloak...), app roles (testsuit.auth)
    issuer = "https://sso.example.org/realms/LAB"
    client_id = "testsuit"
    client_secret_file = "/run/secrets/testsuit-oidc"
    [auth.roles]                       # OIDC roles giving each app role; the highest one matched wins
    guest = ["lab-viewer"]
    editor = ["lab-editor"]
    admin = ["lab-admin"]

    [sequencer]                        # the test sequencer: tsqd, started and supervised by testsuit
    listen = "127.0.0.1:8640"          # where tsqd listens (the UI reaches it through testsuit's port)
    url = "http://lab:8640"            # or: a tsqd running elsewhere, used as it is (not started)
    [sequencer.lab]                    # and its own settings: .storage, .server, .queue, .selftest, .monitor, .breakpoints
    folder = "/srv/tsq/lab"

A sample with every setting, commented and explained: samples/testsuit.toml (testsuit.app.sample_config).

Read from ``--config``, else ``$TESTSUIT_CONFIG``, else ``./testsuit.toml``, else ``testsuit.toml`` in the
user's configuration folder. Without any, the defaults: the exploit mode alone. Relative paths are relative
to the file.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from testsuit.auth import AuthSettings
from testsuit.sequencer.config import (
    BreakpointSettings,
    LabSettings,
    MonitorSettings,
    QueueSettings,
    SelftestSettings,
    ServerOptions,
    StorageSettings,
)

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover - Python 3.10
    import tomli as tomllib

ENV_VAR = "TESTSUIT_CONFIG"
FILE_NAME = "testsuit.toml"
MODES = ("sequencer", "exploit")
LOOPBACK = ("127.0.0.1", "localhost", "::1")


class ConfigError(Exception):
    """testsuit.toml cannot be read, or is not valid."""


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _host_port(value: str, what: str) -> tuple[str, int]:
    host, _, port = str(value).rpartition(":")
    try:
        return host or "127.0.0.1", int(port)
    except ValueError:
        raise ValueError(f"{what}: expected host:port, got '{value}'") from None


SPLASH_FONT = "Verdana, Geneva, 'DejaVu Sans', sans-serif"
_CSS_SIZE = re.compile(r"^\d+(\.\d+)?(px|pt|em|rem|vw|vh|vmin|vmax|%)$")
_CSS_SAFE = re.compile(r"^[\w\s,.'\"#%()+\-/]+$")      # a font list or a color: no ; { } < > : to slip a rule in


def _css(value: str | None, what: str) -> str | None:
    if value is None or not str(value).strip():
        return None
    value = str(value).strip()
    if not _CSS_SAFE.match(value) or len(value) > 200:
        raise ValueError(f"{what}: expected a CSS font list or color (\"Verdana, sans-serif\", \"#2f6fde\", \"rgb(30 60 90)\")")
    return value


class SplashSettings(_Model):
    """The splash screen of the UI ([ui.splash]): the logo and title, or an image, shown at the opening of the UI,
    once per login session with [auth], else once a day in a browser."""
    enabled: bool = True
    duration: float = 1.0                     # seconds it stays on, between its fade in and its fade out
    fade_in: float = 1.2                      # seconds its content takes to fade in, on the blank background
    fade_out: float = 0.8                     # seconds all of it takes to fade out, to the app
    image: str | None = None                  # instead of the logo and title: a file or an http(s) URL
    text: str | None = None                   # the text shown under the logo (default: the title of the app)
    font: str = SPLASH_FONT                   # its CSS font-family
    font_size: str | None = None              # its CSS size ("48px", "6vw"...; default: fitted to 40% of the width)
    color: str | None = None                  # its CSS color (default: the text color of the theme)
    color_dark: str | None = None             # the one of the dark theme (default: color, else the theme's)

    @field_validator("font")
    @classmethod
    def _font(cls, v):
        return _css(v, "ui.splash.font") or SPLASH_FONT

    @field_validator("font_size")
    @classmethod
    def _font_size(cls, v):
        if v is None or not str(v).strip():
            return None
        v = str(v).strip()
        if not _CSS_SIZE.match(v):
            raise ValueError(f"ui.splash.font_size: '{v}' is not a CSS size (a number and px, pt, em, rem, vw, vh, vmin, vmax or %)")
        return v

    @field_validator("color", "color_dark")
    @classmethod
    def _color(cls, v, info):
        return _css(v, f"ui.splash.{info.field_name}")

    @field_validator("fade_in", "fade_out")
    @classmethod
    def _fade(cls, v, info):
        if not 0 <= v <= 10:
            raise ValueError(f"ui.splash.{info.field_name}: expected seconds between 0 and 10")
        return v

    @field_validator("duration")
    @classmethod
    def _duration(cls, v):
        if not 0 <= v <= 60:
            raise ValueError("ui.splash.duration: expected seconds between 0 and 60")
        return v


# the built-in icons of the buttons of the Home page (ui/src/navicons.tsx): the tabs, the tools, a few more
HOME_ICONS = ("home", "runs", "datapacks", "lab", "exploit", "config", "criteria", "criteria-edit", "plot", "tools",
              "extract", "inspect", "delete", "chart", "database", "file", "eye", "link", "book", "terminal", "gauge")
APP_ROLES = ("guest", "editor", "admin")
ICON_SUFFIXES = (".svg", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico")   # the image file of an icon


class HomeBullet(_Model):
    """A button of the Home page ([[ui.home.bullets]]): to a tab of the app, or to another app (Grafana...)."""
    title: str
    url: str                                  # http(s) URL, or a route of the app as is (#/<url>): "plot", "tools/extract"
    color: str | None = None                  # a CSS color (default: one of a palette, by position)
    icon: str | None = None                   # one of HOME_ICONS, an http(s) URL, or an image file (default: the tab's, or "link")
    roles: list[str] = Field(default_factory=list)   # OIDC roles, or app roles (that role or a higher one); none: all

    @field_validator("title", "url")
    @classmethod
    def _not_blank(cls, v, info):
        if not str(v).strip():
            raise ValueError(f"ui.home.bullets: {info.field_name} is empty")
        return str(v).strip()

    @field_validator("icon")
    @classmethod
    def _icon(cls, v):
        if v is not None and v not in HOME_ICONS and not v.startswith(("http://", "https://")) \
                and Path(v).suffix.lower() not in ICON_SUFFIXES:
            raise ValueError(f"ui.home.bullets: unknown icon '{v}' (one of {', '.join(HOME_ICONS)}, an http(s) URL, "
                             f"or an image file: {', '.join(ICON_SUFFIXES)})")
        return v

    @property
    def icon_is_file(self) -> bool:
        return bool(self.icon) and self.icon not in HOME_ICONS and not self.icon.startswith(("http://", "https://"))

    def visible_to(self, user) -> bool:
        """Whether a user sees it: no roles, no login (user None), one of its OIDC roles, or an app role of it
        (theirs or a lower one)."""
        if not self.roles or user is None:
            return True
        from testsuit.auth import rank
        return user.has_any(self.roles) or any(r in APP_ROLES and user.role and rank(user.role) >= rank(r)
                                                for r in self.roles)


class HomeSettings(_Model):
    """The Home page of the UI ([ui.home]): a background image, a vertical label on the left, and big round buttons
    to the tabs of the app, its tools, or other apps, each one for everybody or for some roles."""
    enabled: bool | None = None               # None: on in the exploit mode alone, off with the sequencer
    background: str | None = None             # a file or an http(s) URL
    background_dark: str | None = None        # the one of the dark theme (None: background)
    label: str | None = None                  # a vertical text along the left edge: "Production", "Dev"
    label_color: str | None = None            # its color (default: the muted text color)
    label_font: str | None = None             # its CSS font-family (default: the one of the UI)
    label_font_size: str | None = None        # its CSS size ("40px", "5vh"...; default: 6% of the window's height, 28 to 56 px)
    bullets: list[HomeBullet] | None = None   # None: one for each top-level tab and each tool

    @field_validator("label_font")
    @classmethod
    def _label_font(cls, v):
        return _css(v, "ui.home.label_font")

    @field_validator("label_font_size")
    @classmethod
    def _label_font_size(cls, v):
        if v is None or not str(v).strip():
            return None
        v = str(v).strip()
        if not _CSS_SIZE.match(v):
            raise ValueError(f"ui.home.label_font_size: '{v}' is not a CSS size (a number and px, pt, em, rem, vw, vh, vmin, vmax or %)")
        return v


# the color themes of the UI (ui.theme): its accent color and a tint of its background, light and dark
THEMES = ("blue", "teal", "forest", "violet", "copper", "graphite")


class UiSettings(_Model):
    listen: str = "127.0.0.1:8650"
    browser: bool = True
    base_path: str = ""                       # behind a reverse proxy that keeps its sub-path: "/testsuit"
    public_url: str | None = None             # the URL users open (behind a reverse proxy), printed and shown
    trusted_proxies: list[str] = Field(default_factory=list)   # their X-Forwarded-For/-Proto are believed
    theme: Literal[THEMES] = "blue"           # the color theme of the UI, the same for every user
    remember_secrets: str = "10m"             # how long the page remembers a token or password typed in a form ("off": never)
    watch_config: str = "5s"                  # how often the page checks testsuit.toml for changes, and offers to reload it ("off": never)
    splash: SplashSettings = Field(default_factory=SplashSettings)
    home: HomeSettings = Field(default_factory=HomeSettings)

    @field_validator("listen")
    @classmethod
    def _listen(cls, v):
        _host_port(v, "ui.listen")
        return v

    @field_validator("remember_secrets")
    @classmethod
    def _remember_secrets(cls, v):
        from testsuit.sequencer.util import SequencerError, parse_duration
        if str(v).strip().lower() in ("off", "never", "no", "false", "0"):
            return "off"
        try:
            seconds = parse_duration(v)
        except (SequencerError, ValueError, TypeError):
            seconds = None
        if not seconds or seconds <= 0:
            raise ValueError("ui.remember_secrets: expected a duration such as \"10m\", or \"off\"")
        return str(v).strip()

    @property
    def remember_secrets_seconds(self) -> int:
        """How long the page keeps a token or password typed in a form, in seconds (0: not at all)."""
        from testsuit.sequencer.util import parse_duration
        return 0 if self.remember_secrets == "off" else int(parse_duration(self.remember_secrets))

    @field_validator("watch_config")
    @classmethod
    def _watch_config(cls, v):
        from testsuit.sequencer.util import SequencerError, parse_duration
        if str(v).strip().lower() in ("off", "never", "no", "false", "0"):
            return "off"
        try:
            seconds = parse_duration(v)
        except (SequencerError, ValueError, TypeError):
            seconds = None
        if not seconds or seconds <= 0:
            raise ValueError("ui.watch_config: expected a duration such as \"5s\", or \"off\"")
        return str(v).strip()

    @property
    def watch_config_seconds(self) -> int:
        """How often the page checks testsuit.toml, in seconds (0: never)."""
        from testsuit.sequencer.util import parse_duration
        return 0 if self.watch_config == "off" else max(1, int(parse_duration(self.watch_config)))

    @field_validator("base_path")
    @classmethod
    def _base_path(cls, v):
        v = (v or "").strip().strip("/")
        if any(c in v for c in "?#") or "//" in v:
            raise ValueError("ui.base_path: expected a path such as /testsuit")
        return f"/{v}" if v else ""

    @field_validator("public_url")
    @classmethod
    def _public_url(cls, v):
        if v is not None and not v.startswith(("http://", "https://")):
            raise ValueError("ui.public_url: expected an http(s) URL")
        return v.rstrip("/") if v else v


class ExploitSettings(_Model):
    folder: str | None = None                 # the default workspace (a shared one)
    folders: list[str] = Field(default_factory=list)   # more shared workspaces (others are added from the UI)
    results: str | None = None
    remote: bool = False                      # also answer other machines and a reverse proxy (authenticating!)
    # memory limit of the params a mexploit run keeps for its next checks (testsuit.exploit.mexploit.paramcache):
    # a size ("4GB"), a share of the machine's memory in use ("90%"), or "none"
    param_cache: str = "90%"
    # criteria runs (mexploit processes) at once on the machine, the others queued (testsuit.exploit.mexploit.runslots):
    # a number, "auto" (half the CPU cores) or "none"; a run starts only with memory_reserve available
    # (unless no other runs); run_slots: the folder of their locks (default: the user's cache folder)
    max_runs: str = "auto"
    memory_reserve: str = "2GB"
    run_slots: str | None = None

    @field_validator("max_runs", mode="before")
    @classmethod
    def _max_runs(cls, v):
        from testsuit.exploit.mexploit.runslots import parse_max_runs
        try:
            parse_max_runs(v)
        except ValueError as e:
            raise ValueError(f"exploit.max_runs: {e}") from None
        return str(v)

    @field_validator("memory_reserve", mode="before")
    @classmethod
    def _exploit_memory_reserve(cls, v):
        from testsuit.exploit.mexploit.runslots import parse_reserve
        try:
            parse_reserve(v)
        except ValueError as e:
            raise ValueError(f"exploit.memory_reserve: {e}") from None
        return str(v)

    @field_validator("param_cache", mode="before")
    @classmethod
    def _param_cache(cls, v):
        from testsuit.exploit.mexploit.paramcache import parse_limit
        try:
            parse_limit(v)
        except ValueError as e:
            raise ValueError(f"exploit.param_cache: {e}") from None
        return str(v)


class SequencerSettings(_Model):
    listen: str = "127.0.0.1:8640"       # where tsqd listens (and the testsuit app reaches it)
    url: str | None = None
    restart: bool = True
    # the settings of tsqd itself (testsuit.sequencer.config), each in its own sub-table: [sequencer.lab]...
    lab: LabSettings = Field(default_factory=LabSettings)
    storage: StorageSettings = Field(default_factory=StorageSettings)
    server: ServerOptions = Field(default_factory=ServerOptions)
    queue: QueueSettings = Field(default_factory=QueueSettings)
    selftest: SelftestSettings = Field(default_factory=SelftestSettings)
    monitor: MonitorSettings = Field(default_factory=MonitorSettings)
    breakpoints: BreakpointSettings = Field(default_factory=BreakpointSettings)
    plugins: list[str] = Field(default_factory=list)       # in addition to the installed entry points

    @field_validator("listen")
    @classmethod
    def _listen(cls, v):
        _host_port(v, "sequencer.listen")
        return v

    @field_validator("url")
    @classmethod
    def _url(cls, v):
        if v is not None and not v.startswith(("http://", "https://")):
            raise ValueError("sequencer.url: expected an http(s) URL")
        return v.rstrip("/") if v else v


class LogSettings(_Model):
    """The log files of testsuit itself ([log]): tsqd.log rolls at midnight, and old ones are deleted after keep."""
    keep: str = "30d"                         # a duration ("30d", "12h" counts as a day) or "forever"

    @field_validator("keep")
    @classmethod
    def _keep(cls, v):
        from testsuit.sequencer.util import SequencerError, parse_duration
        if str(v).strip().lower() in ("forever", "never", "0"):
            return "forever"
        try:
            seconds = parse_duration(v)
        except (SequencerError, ValueError, TypeError):
            seconds = None
        if not seconds or seconds <= 0:
            raise ValueError("log.keep: expected a duration such as \"30d\", or \"forever\"")
        return str(v).strip()

    @property
    def keep_days(self) -> int:
        """The old daily logs kept (0: all of them)."""
        import math

        from testsuit.sequencer.util import parse_duration
        return 0 if self.keep == "forever" else max(1, math.ceil(parse_duration(self.keep) / 86400))


class CacheSettings(_Model):
    folder: str | None = None                 # where the file sources (S3, Nextcloud) are downloaded
    reserve: str = "1GB"                      # free space kept there: a sync that would leave less is refused

    @field_validator("reserve")
    @classmethod
    def _reserve(cls, v):
        from testsuit.remotefiles import parse_size
        try:
            parse_size(v)
        except ValueError as e:
            raise ValueError(f"cache.reserve: {e}") from None
        return v


class GitSettings(_Model):
    # the certificates git checks on an https git server (testsuit.gittls): a CA bundle (PEM, relative to this file),
    # and on Windows the TLS library of Git for Windows (schannel: the Windows certificate store)
    ssl_ca_info: str | None = None
    ssl_backend: Literal["openssl", "schannel"] | None = None


# the tools (top-level tabs of the exploit mode alone, subtabs of the Tools tab with both modes, of the Exploit tab of
# the sequencer alone), in their order: name -> label
TOOLS = {"extract": "Extract", "inspect": "Inspect", "delete": "Delete DB data", "grafana": "Grafana datasource"}


def auto_max_jobs() -> int:
    """[tools] max_jobs = "auto": half the CPU cores of the machine (at least 1)."""
    return max(1, (os.cpu_count() or 2) // 2)


class ToolsSettings(_Model):
    enabled: list[str] = Field(default_factory=lambda: list(TOOLS))
    # Extract and Inspect jobs running at once in a process (the others queued), and the memory each keeps free:
    # a parameter that would leave less waits (a heavy job does not freeze the server for the other users)
    # ("auto", the default: half the CPU cores)
    max_jobs: int = Field(default_factory=lambda: auto_max_jobs(), ge=1, le=1024)
    memory_reserve: str = "1GB"

    @field_validator("max_jobs", mode="before")
    @classmethod
    def _max_jobs(cls, v):
        return auto_max_jobs() if isinstance(v, str) and v.strip().lower() == "auto" else v

    @field_validator("memory_reserve")
    @classmethod
    def _memory_reserve(cls, v):
        from testsuit.remotefiles import parse_size
        try:
            parse_size(v)
        except ValueError as e:
            raise ValueError(f"tools.memory_reserve: {e}") from None
        return v

    @field_validator("enabled")
    @classmethod
    def _enabled(cls, v):
        unknown = [t for t in v if t not in TOOLS]
        if unknown:
            raise ValueError(f"tools.enabled: unknown tool '{unknown[0]}' (known: {', '.join(TOOLS)})")
        return [t for t in TOOLS if t in v]


class PlotSettings(_Model):
    """The Live mode of the Plot page ([plot]; testsuit.exploit.editor.live): the newest data of a database or of
    a CSV file being written, followed at a few refreshes per second, min/max aggregated to the plot's width."""
    live: bool = True
    live_max_rate: float = Field(default=2.0, gt=0, le=20)
    live_window: str = "10m"
    live_max_window: str = "24h"

    @field_validator("live_window", "live_max_window")
    @classmethod
    def _window(cls, v, info):
        from testsuit.exploit.editor.live import parse_window
        try:
            parse_window(v)
        except ValueError as e:
            raise ValueError(f"plot.{info.field_name}: {e}") from None
        return v

    def model_post_init(self, _ctx) -> None:
        from testsuit.exploit.editor.live import parse_window
        if parse_window(self.live_window) > parse_window(self.live_max_window):
            raise ValueError("plot.live_window: longer than plot.live_max_window")

    def live_settings(self) -> dict:
        """What testsuit.exploit.editor.live.LiveFeeds takes."""
        return {"enabled": self.live, "max_rate": self.live_max_rate, "window": self.live_window,
                "max_window": self.live_max_window}


class GrafanaOrg(_Model):
    """An organization of Grafana the datasources may be created in ([grafana.orgs.<key>])."""
    name: str | None = None                   # its name in Grafana (default: the key), or:
    id: int | None = None                     # its id in Grafana (wins over the name)
    label: str | None = None                  # shown in the page (default: the name)
    roles: list[str] = Field(default_factory=list)   # with [auth]: the OIDC roles that may create there (empty: all)


class GrafanaSettings(_Model):
    """The Grafana the Grafana datasource tool creates datasources in ([grafana]; testsuit.datatools.grafana)."""
    url: str                                  # Grafana's address, as testsuit reaches it
    public_url: str | None = None             # its address for the users' browsers (links; default: url)
    # a Grafana server admin (user, password): it creates datasources in any organization; or a service-account
    # token: only in its own organization (used when no user is given). Secrets: <key>_file (a file of the host,
    # before <key>), or "env:VAR"
    user: str | None = None
    password: str | None = None
    password_file: str | None = None
    token: str | None = None
    token_file: str | None = None
    ca_file: str | None = None                # the CA of Grafana, when not a public one (TLS always checked)
    timeout: float = 10.0                     # seconds for each call of its API
    orgs: dict[str, GrafanaOrg] = Field(default_factory=dict)

    @field_validator("url", "public_url")
    @classmethod
    def _url(cls, v):
        if v is not None and not v.startswith(("http://", "https://")):
            raise ValueError("grafana.url: expected an http(s) URL")
        return v.rstrip("/") if v else v

    @field_validator("orgs")
    @classmethod
    def _orgs(cls, v):
        if not v:
            raise ValueError("grafana.orgs: list at least one organization ([grafana.orgs.<key>])")
        return v

    def model_post_init(self, _ctx) -> None:
        # the server admin when a user is given (its password_file before its password), else the token
        if not ((self.user and (self.password or self.password_file)) or self.token or self.token_file):
            raise ValueError("grafana: give user and password (or password_file) of a Grafana server admin, or "
                             "token (or token_file) of a service account")


class AppConfig(_Model):
    modes: list[Literal["sequencer", "exploit"]] = Field(default_factory=lambda: ["exploit"])
    title: str = "testsuit"
    logo: str | None = None
    icon: str | None = None                   # the icon of the browser tab: a file (.ico, png, svg) or an http(s) URL
    ui: UiSettings = Field(default_factory=UiSettings)
    exploit: ExploitSettings = Field(default_factory=ExploitSettings)
    sequencer: SequencerSettings = Field(default_factory=SequencerSettings)
    # the data sources and destinations, by name: {type, label, roles, ...the fields of the type}, checked against
    # their type by testsuit.datasources (types may come from plugins, loaded after this file)
    cache: CacheSettings = Field(default_factory=CacheSettings)
    log: LogSettings = Field(default_factory=LogSettings)
    tools: ToolsSettings = Field(default_factory=ToolsSettings)
    plot: PlotSettings = Field(default_factory=PlotSettings)
    git: GitSettings = Field(default_factory=GitSettings)
    sources: dict[str, dict[str, Any]] = Field(default_factory=dict)
    destinations: dict[str, dict[str, Any]] = Field(default_factory=dict)
    # the Grafana the Grafana datasource tool creates datasources in; None: no Grafana, the tool is not offered
    grafana: GrafanaSettings | None = None
    # login with an OIDC provider and the app roles (testsuit.auth); None: no login, everything open
    auth: AuthSettings | None = None

    # where the file was read from, and which settings it gave (the others are defaults)
    file: Path | None = None
    given: dict[str, Any] = Field(default_factory=dict)

    @field_validator("modes")
    @classmethod
    def _modes(cls, v):
        if not v:
            raise ValueError("modes: turn on at least one of " + ", ".join(MODES))
        return list(dict.fromkeys(v))

    # ── resolved values ─────────────────────────────────────────────────
    @property
    def base_dir(self) -> Path:
        return self.file.parent if self.file else Path.cwd()

    def path(self, value: str | None) -> Path | None:
        if not value:
            return None
        p = Path(os.path.expanduser(value))
        return p if p.is_absolute() else (self.base_dir / p).resolve()

    def on(self, mode: str) -> bool:
        return mode in self.modes

    @property
    def listen(self) -> tuple[str, int]:
        return _host_port(self.ui.listen, "ui.listen")

    @property
    def local_url(self) -> str:
        """The URL of the app from this machine (its base path included)."""
        host, port = self.listen
        host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
        return f"http://{'[' + host + ']' if ':' in host else host}:{port}{self.ui.base_path}"

    @property
    def public_url(self) -> str:
        """The URL users open: ui.public_url (behind a reverse proxy), else local_url."""
        return self.ui.public_url or self.local_url

    @property
    def loopback_only(self) -> bool:
        return self.listen[0] in LOOPBACK

    @property
    def sequencer_url(self) -> str:
        """Where tsqd answers: sequencer.url, else the tsqd testsuit starts (on sequencer.listen)."""
        if self.sequencer.url:
            return self.sequencer.url
        host, port = _host_port(self.sequencer.listen, "sequencer.listen")
        host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
        return f"http://{host}:{port}"

    @property
    def logo_file(self) -> Path | None:
        """The logo image file (None when there is none, or when it is a URL)."""
        if not self.logo or self.logo.startswith(("http://", "https://")):
            return None
        return self.path(self.logo)

    @property
    def icon_file(self) -> Path | None:
        """The icon (favicon) file (None when there is none, or when it is a URL)."""
        if not self.icon or self.icon.startswith(("http://", "https://")):
            return None
        return self.path(self.icon)

    @property
    def splash_file(self) -> Path | None:
        """The image file of the splash screen (None when there is none, or when it is a URL)."""
        image = self.ui.splash.image
        if not image or image.startswith(("http://", "https://")):
            return None
        return self.path(image)

    @property
    def home_on(self) -> bool:
        """Whether the UI has a Home page: ui.home.enabled, else only in the exploit mode alone."""
        enabled = self.ui.home.enabled
        return enabled if enabled is not None else not self.on("sequencer")

    def home_file(self, dark: bool = False) -> Path | None:
        """The background image file of the Home page (None when there is none, or when it is a URL)."""
        home = self.ui.home
        image = (home.background_dark or home.background) if dark else home.background
        if not image or image.startswith(("http://", "https://")):
            return None
        return self.path(image)

    def home_icon_file(self, index: int) -> Path | None:
        """The image file of the icon of the button at that position of home_bullets() (None: no such file icon)."""
        bullets = self.home_bullets()
        if not 0 <= index < len(bullets) or not bullets[index].icon_is_file:
            return None
        return self.path(bullets[index].icon)

    def home_bullets(self) -> list[HomeBullet]:
        """The buttons of the Home page: ui.home.bullets, else one for each top-level tab and each tool."""
        if self.ui.home.bullets is not None:
            return self.ui.home.bullets
        # each url is the route of its tab as the browser shows it (#/<url>), as a configured button's
        seq, x = self.on("sequencer"), self.on("exploit")
        tabs = [("Runs", "runs-home", "runs"), ("Datapacks", "datapacks", "datapacks"), ("Infra", "lab", "lab")] if seq else []
        if x and seq:   # the exploit mode's Criteria is the first subtab of Tools (the criteria edited on the Datapacks tab)
            tabs += [("Exploit", "exploit", "exploit"), ("Plot", "plot", "plot")]
        elif x:   # the exploit mode alone: the Run (#/exploit) and Edit (#/criteria) subtabs of its Criteria tab
            tabs += [("Run criteria", "exploit", "criteria"), ("Edit criteria", "criteria", "criteria-edit"), ("Plot", "plot", "plot")]
        else:
            tabs += [("Exploit", "exploit", "exploit"), ("Plot", "exploit/plot", "plot")]
        tools_path = "tools" if x else "exploit/tools"   # each tool has its own button
        tabs += [(TOOLS[t], f"{tools_path}/{t}", {"grafana": "gauge"}.get(t, t)) for t in self.tools.enabled]
        tabs += [("Configuration", "config", "config")]
        palette = ["#2f6fde", "#22c55e", "#3fb3b3", "#a855f7", "#f97316", "#0ea5e9", "#e11d48", "#ca8a04", "#64748b"]
        return [HomeBullet(title=title, url=url, icon=icon, color=palette[i % len(palette)])
                for i, (title, url, icon) in enumerate(tabs)]

    def describe(self) -> list[tuple[str, Any, str]]:
        """Every setting with its value and where it comes from (the Configuration tab, testsuit status)."""
        rows = []

        def walk(prefix: str, model: BaseModel, given: Any):
            for name in type(model).model_fields:
                if name in ("file", "given"):
                    continue
                if name in ("sources", "destinations"):     # their names and types only: no credential shown
                    value = getattr(model, name)
                    rows.append((f"{prefix}{name}", ", ".join(f"{n} ({(d or {}).get('type', '?')})"
                                                              for n, d in value.items()) or "none",
                                 str(self.file) if isinstance(given, dict) and name in given else "default"))
                    continue
                value = getattr(model, name)
                if name == "orgs" and isinstance(value, dict):   # [grafana.orgs]: their keys and roles
                    value = ", ".join(f"{k}{' (' + ', '.join(o.roles) + ')' if o.roles else ''}"
                                      for k, o in value.items())
                if name in ("client_secret", "password", "token") and value \
                        and not str(value).startswith(("env:", "file:")):
                    value = "(set)"                         # a secret given as it is: never shown
                if isinstance(value, list) and value and isinstance(value[0], HomeBullet):
                    value = ", ".join(b.title for b in value)     # the buttons of the Home page, by title
                if isinstance(value, BaseModel):
                    walk(f"{prefix}{name}.", value, given.get(name) if isinstance(given, dict) else None)
                else:
                    source = str(self.file) if isinstance(given, dict) and name in given else "default"
                    rows.append((f"{prefix}{name}", value, source))
        walk("", self, self.given)
        return rows


def user_config_dir() -> Path:
    """The user's configuration folder of testsuit (%APPDATA%\\testsuit on Windows, $XDG_CONFIG_HOME/testsuit
    or ~/.config/testsuit elsewhere): testsuit.toml, the folders opened, the logs of the app."""
    if os.name == "nt" and os.environ.get("APPDATA"):
        base = Path(os.environ["APPDATA"])
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "testsuit"


def find_config_file(path: str | os.PathLike | None = None) -> Path | None:
    if path:
        return Path(path).expanduser()
    if os.environ.get(ENV_VAR):
        return Path(os.environ[ENV_VAR]).expanduser()
    for candidate in (Path.cwd() / FILE_NAME, user_config_dir() / FILE_NAME):
        if candidate.is_file():
            return candidate
    return None


ENV_PREFIX = "env:"
ENV_SKIPPED = ("sources", "destinations")     # their credentials are env: references the loaders read when they need them


def resolve_env(value: Any, where: str = "") -> Any:
    """The value of a setting with every "env:NAME" string of it replaced by the environment variable NAME (a
    missing one is an error naming the setting). The sources and destinations are left as they are: their
    credentials stay references."""
    if isinstance(value, str) and value.startswith(ENV_PREFIX):
        name = value[len(ENV_PREFIX):].strip()
        if not name:
            raise ConfigError(f"{where}: 'env:' is followed by the name of an environment variable")
        if name not in os.environ:
            raise ConfigError(f"{where}: the environment variable {name} is not set")
        return os.environ[name]
    if isinstance(value, dict):
        return {k: v if not where and k in ENV_SKIPPED else resolve_env(v, f"{where}.{k}" if where else k)
                for k, v in value.items()}
    if isinstance(value, list):
        return [resolve_env(v, f"{where}[{i}]") for i, v in enumerate(value)]
    return value


def load_config(path: str | os.PathLike | None = None) -> AppConfig:
    """The configuration of --config, $TESTSUIT_CONFIG, ./testsuit.toml or the user's testsuit.toml (the
    defaults when there is none)."""
    file = find_config_file(path)
    if file is None:
        return AppConfig()
    if not file.is_file():
        raise ConfigError(f"configuration file not found: '{file}'")
    try:
        data = tomllib.loads(file.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"'{file}': {e}") from e
    try:
        resolved = resolve_env(data)
    except ConfigError as e:
        raise ConfigError(f"'{file}': {e}") from e
    try:
        config = AppConfig.model_validate(resolved)
    except ValidationError as e:
        raise ConfigError(f"invalid configuration '{file}':\n{e}") from e
    config.file = file.resolve()
    config.given = data
    apply_git_settings(config)
    return config


def apply_git_settings(config: AppConfig) -> None:
    """The [git] settings put in the environment of the git commands of testsuit and of its child processes
    (testsuit.gittls). A CA bundle that is not a file is an error, reported at the start."""
    from testsuit import gittls
    ca_info = config.path(config.git.ssl_ca_info)
    if ca_info is not None and not ca_info.is_file():
        raise ConfigError(f"'{config.file}': git.ssl_ca_info: no file '{ca_info}'")
    gittls.apply(ca_info, config.git.ssl_backend)
