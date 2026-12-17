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

"""Main configuration of a sequencer instance: the ``[sequencer]`` table of testsuit.toml (README section 4.1).

testsuit.toml is read from ``--config``, else ``$TESTSUIT_CONFIG``, else ``./testsuit.toml``, else the user's
configuration folder (testsuit.app.config); its ``[sequencer]`` table holds ``listen`` (where tsqd listens),
``url``, ``restart`` (for the testsuit app) and these settings, each in its own sub-table. Every setting has a
default. Relative paths are relative to ``storage.root`` for the storage settings, and to the configuration
file for the others (``lab.folder``, ``server.workspaces``).
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, ValidationError, field_validator

from testsuit.sequencer.util import SequencerError, load_yaml, parse_duration, parse_size


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LabSettings(_Model):
    folder: str = "lab"
    inventory: str = "inventory.yml"
    require_tag: bool = True


class LargeFiles(_Model):
    threshold: int = 200 * 10**6
    mode: Literal["zip", "external"] = "zip"

    @field_validator("threshold", mode="before")
    @classmethod
    def _size(cls, v):
        return parse_size(v)


class Retention(_Model):
    runs: float | None = 30 * 86400          # seconds; None: forever
    results: float | None = None

    @field_validator("runs", "results", mode="before")
    @classmethod
    def _duration(cls, v):
        return None if v in (None, "forever", "never") else parse_duration(v)


class StorageSettings(_Model):
    root: str = "/srv/tsq"
    incoming: str = "incoming"
    runs: str = "runs"
    results: str = "results"
    database: str = "tsq.sqlite"
    min_free_space: int = 20 * 10**9
    max_run_output: int = 50 * 10**9
    large_files: LargeFiles = Field(default_factory=LargeFiles)
    retention: Retention = Field(default_factory=Retention)

    @field_validator("min_free_space", "max_run_output", mode="before")
    @classmethod
    def _size(cls, v):
        return parse_size(v)


class ServerOptions(_Model):
    """[sequencer.server] of testsuit.toml (where tsqd listens is [sequencer] listen)."""
    editor: bool = True
    workspaces: list[str] = Field(default_factory=list)


class ServerSettings(ServerOptions):
    listen: str = "127.0.0.1:8640"


class QueueSettings(_Model):
    default_priority: int = Field(50, ge=0, le=100)
    priority_aging: Any = "off"               # 'off', or '+1 per 30min'


class SelftestSettings(_Model):
    before_each_run: bool = True
    when_idle: bool = True                    # also when a component becomes idle (README section 7.6)
    timeout: float = 60.0
    max_attempts: int = Field(3, ge=1)

    @field_validator("timeout", mode="before")
    @classmethod
    def _duration(cls, v):
        return parse_duration(v)


class MonitorSettings(_Model):
    interval: float = 30.0

    @field_validator("interval", mode="before")
    @classmethod
    def _duration(cls, v):
        return parse_duration(v)


class BreakpointSettings(_Model):
    # how long a run waits at a breakpoint for the operator's answer before it ends in error; 0 or "off": no limit
    timeout: float | None = 3600.0

    @field_validator("timeout", mode="before")
    @classmethod
    def _duration(cls, v):
        if v in (None, False, "off", "none", ""):
            return None
        return parse_duration(v) or None


class Config(_Model):
    lab: LabSettings = Field(default_factory=LabSettings)
    storage: StorageSettings = Field(default_factory=StorageSettings)
    server: ServerSettings = Field(default_factory=ServerSettings)
    queue: QueueSettings = Field(default_factory=QueueSettings)
    selftest: SelftestSettings = Field(default_factory=SelftestSettings)
    monitor: MonitorSettings = Field(default_factory=MonitorSettings)
    breakpoints: BreakpointSettings = Field(default_factory=BreakpointSettings)
    plugins: list[str] = Field(default_factory=list)

    # title and logo of testsuit.toml (its top level, as the UI's), heading the reports: not a [sequencer] setting
    _brand: dict = PrivateAttr(default_factory=lambda: {"title": "testsuit", "logo": None, "given": False})

    # where the file was read from, and which settings it gave (the others are defaults)
    file: Path | None = None
    given: dict[str, Any] = Field(default_factory=dict)

    @property
    def brand(self) -> dict:
        """{title, logo, given} of testsuit.toml: the header of the reports (logo: a file or an http(s) URL, None:
        testsuit's icon; given: testsuit.toml sets the title or the logo)."""
        return self._brand

    def set_brand(self, title: str = "testsuit", logo: str | None = None, given: bool = False) -> None:
        self._brand = {"title": title, "logo": logo, "given": given}

    # ── resolved paths ──────────────────────────────────────────────────
    @property
    def base_dir(self) -> Path:
        return self.file.parent if self.file else Path.cwd()

    def _path(self, value: str, base: Path) -> Path:
        path = Path(os.path.expanduser(value))
        return path if path.is_absolute() else (base / path).resolve()

    @property
    def root(self) -> Path:
        return self._path(self.storage.root, self.base_dir)

    @property
    def lab_folder(self) -> Path:
        return self._path(self.lab.folder, self.base_dir)

    @property
    def inventory_file(self) -> Path:
        return self._path(self.lab.inventory, self.lab_folder)

    def storage_path(self, name: str) -> Path:
        return self._path(getattr(self.storage, name), self.root)

    @property
    def workspaces(self) -> list[Path]:
        return [self._path(w, self.base_dir) for w in self.server.workspaces]

    @property
    def listen(self) -> tuple[str, int]:
        host, _, port = self.server.listen.rpartition(":")
        return host or "0.0.0.0", int(port)

    def aging(self) -> tuple[int, float] | None:
        """(increment, period in seconds) of priority aging, None when off."""
        value = self.queue.priority_aging
        if value in (None, False, "off", "none", ""):
            return None
        text = str(value).replace("per", " ").split()
        try:
            return int(text[0]), parse_duration("".join(text[1:]))
        except (IndexError, ValueError, SequencerError) as e:
            raise SequencerError(f"invalid queue.priority_aging '{value}' (expected for example '+1 per 30min')") from e

    def describe(self) -> list[tuple[str, Any, str]]:
        """Every setting with its value and where it comes from, for 'tsq config'."""
        rows = []

        def walk(prefix: str, model: BaseModel, given: Any):
            for name in type(model).model_fields:
                if name in ("file", "given"):
                    continue
                value = getattr(model, name)
                key = f"{prefix}{name}"
                sub = given.get(name) if isinstance(given, dict) else None
                if isinstance(value, BaseModel):
                    walk(key + ".", value, sub or {})
                else:
                    source = str(self.file) if isinstance(given, dict) and name in given else "default"
                    rows.append((key, value, source))
        walk("", self, self.given)
        return rows


def config_of(app) -> Config:
    """The configuration of the sequencer in an AppConfig (testsuit.toml): its [sequencer] table."""
    seq = app.sequencer
    config = Config(lab=seq.lab, storage=seq.storage, queue=seq.queue, selftest=seq.selftest, monitor=seq.monitor,
                    breakpoints=seq.breakpoints,
                    plugins=list(seq.plugins),
                    server=ServerSettings(listen=seq.listen, editor=seq.server.editor, workspaces=seq.server.workspaces))
    config.file = app.file
    config.set_brand(app.title, str(app.logo_file) if app.logo_file else app.logo, bool({"title", "logo"} & set(app.given or {})))
    given = dict((app.given or {}).get("sequencer") or {})
    if "listen" in given:       # one setting for the app and tsqd: shown as server.listen too
        given["server"] = {**(given.get("server") or {}), "listen": given["listen"]}
    config.given = given
    config.aging()
    return config


def load_config(path: str | os.PathLike | None = None) -> Config:
    """The sequencer's configuration, from the testsuit.toml of --config, $TESTSUIT_CONFIG, ./testsuit.toml or the
    user's configuration folder (all defaults if there is none)."""
    from testsuit.app.config import ConfigError
    from testsuit.app.config import load_config as load_app_config
    try:
        return config_of(load_app_config(path))
    except ConfigError as e:
        raise SequencerError(str(e)) from e
