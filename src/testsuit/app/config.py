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
    title = "Rail lab"                 # the UI's title (top bar and browser tab)
    logo = "logo.svg"                  # an image before the title: a file, or an http(s) URL (default: testsuit's icon)

    [ui]
    listen = "127.0.0.1:8650"          # the one port of the web UI
    browser = true                     # open the browser at the start
    base_path = "/testsuit"            # behind a reverse proxy that passes its sub-path on (default: none)
    public_url = "https://lab.example.org/testsuit"   # the URL users open, printed and shown
    trusted_proxies = ["127.0.0.1"]    # whose X-Forwarded-For and X-Forwarded-Proto are believed

    [ui.splash]                        # the splash screen: once per login session (with [auth]), else once a day
    enabled = true
    duration = 1.0                     # seconds it stays (faded in and out in 0.1 s)
    image = "splash.png"               # instead of the logo and title: a file, or an http(s) URL (default: none)

    [exploit]                          # criteria editor, exploit_runner, Plot and Extract on workspaces (folders)
    folder = "~/tests"                 # the default workspace (default: the folder opened last; a picker the first time)
    folders = ["~/bench-a", "~/bench-b"]   # more shared workspaces (admins add others from the UI, editors personal ones)
    results = "..."                    # where the exploit_runner runs of shared workspaces are kept (default <folder>/exploit_results)
    remote = false                     # true: also for other machines and through a reverse proxy (it runs code!)

    [cache]                            # where the file sources (S3, Nextcloud) are downloaded (testsuit.remotefiles)
    folder = "/data/testsuit-cache"    # default: the user's cache folder (~/.cache/testsuit/sources)
    reserve = "2GB"                    # free space kept: a sync that would leave less is refused (default 1GB)

    [sources.lab-influx]               # data sources and destinations of Extract, by name (testsuit.datasources)
    type = "influxdbV3"                # fields given are fixed, blank ones are filled by the user
    host = "http://influx:8181"
    token_file = "/run/secrets/influx" # secrets: <field>_file (a file of the host), or env:VAR
    [destinations.lab-clickhouse]
    type = "clickhouse"

    [tools]                            # the tools of the Tools tab (default: all of them)
    enabled = ["extract", "inspect", "delete", "grafana"]   # Extract (its modifier chain, derived parameters),
                                       # Inspect (stats, rate, gaps of parameters), Delete DB data, Grafana
                                       # datasource (only with [grafana])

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
    config = "tsq.yml"                 # its configuration (default: $TSQ_CONFIG, then /etc/testsuit/tsq.yml)
    listen = "127.0.0.1:8640"          # where tsqd listens (the UI reaches it through testsuit's port)
    url = "http://lab:8640"            # or: a tsqd running elsewhere, used as it is (not started)

A sample with every setting, commented and explained: samples/testsuit.toml (testsuit.app.sample_config).

Read from ``--config``, else ``$TESTSUIT_CONFIG``, else ``./testsuit.toml``, else ``testsuit.toml`` in the
user's configuration folder. Without any, the defaults: the exploit mode alone. Relative paths are relative
to the file.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from testsuit.auth import AuthSettings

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


class SplashSettings(_Model):
    """The splash screen of the UI ([ui.splash]): the logo and title, or an image, shown at the opening of the UI,
    once per login session with [auth], else once a day in a browser."""
    enabled: bool = True
    duration: float = 1.0                     # seconds it stays on, between a fade in and a fade out of 0.1 s
    image: str | None = None                  # instead of the logo and title: a file or an http(s) URL

    @field_validator("duration")
    @classmethod
    def _duration(cls, v):
        if not 0 <= v <= 60:
            raise ValueError("ui.splash.duration: expected seconds between 0 and 60")
        return v


class UiSettings(_Model):
    listen: str = "127.0.0.1:8650"
    browser: bool = True
    base_path: str = ""                       # behind a reverse proxy that keeps its sub-path: "/testsuit"
    public_url: str | None = None             # the URL users open (behind a reverse proxy), printed and shown
    trusted_proxies: list[str] = Field(default_factory=list)   # their X-Forwarded-For/-Proto are believed
    splash: SplashSettings = Field(default_factory=SplashSettings)

    @field_validator("listen")
    @classmethod
    def _listen(cls, v):
        _host_port(v, "ui.listen")
        return v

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


class SequencerSettings(_Model):
    config: str | None = None
    listen: str = "127.0.0.1:8640"
    url: str | None = None
    restart: bool = True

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


# the tools of the Tools tab (exploit mode, and the Exploit tab of the sequencer), in their order: name -> label
TOOLS = {"extract": "Extract", "inspect": "Inspect", "delete": "Delete DB data", "grafana": "Grafana datasource"}


class ToolsSettings(_Model):
    enabled: list[str] = Field(default_factory=lambda: list(TOOLS))

    @field_validator("enabled")
    @classmethod
    def _enabled(cls, v):
        unknown = [t for t in v if t not in TOOLS]
        if unknown:
            raise ValueError(f"tools.enabled: unknown tool '{unknown[0]}' (known: {', '.join(TOOLS)})")
        return [t for t in TOOLS if t in v]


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
    ui: UiSettings = Field(default_factory=UiSettings)
    exploit: ExploitSettings = Field(default_factory=ExploitSettings)
    sequencer: SequencerSettings = Field(default_factory=SequencerSettings)
    # the data sources and destinations, by name: {type, label, roles, ...the fields of the type}, checked against
    # their type by testsuit.datasources (types may come from plugins, loaded after this file)
    cache: CacheSettings = Field(default_factory=CacheSettings)
    tools: ToolsSettings = Field(default_factory=ToolsSettings)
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
    def splash_file(self) -> Path | None:
        """The image file of the splash screen (None when there is none, or when it is a URL)."""
        image = self.ui.splash.image
        if not image or image.startswith(("http://", "https://")):
            return None
        return self.path(image)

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
        config = AppConfig.model_validate(data)
    except ValidationError as e:
        raise ConfigError(f"invalid configuration '{file}':\n{e}") from e
    config.file = file.resolve()
    config.given = data
    return config
