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

"""The tsqd of the sequencer mode: started by ``testsuit`` as a child process, watched, restarted when it
ends by itself, and stopped with ``testsuit``.

tsqd runs in a process of its own (its own asyncio loop, its runs and their processes): a crash of one
side leaves the other one up. What it prints goes to ``tsqd.log`` (next to testsuit.log), which rolls at midnight and keeps ``[log] keep``
(30 days) of old ones, and which the Configuration tab shows. Each time tsqd ends by itself, why (its exit code
and the last line it printed, its error) goes to testsuit's launch log too, and into the state the banner of the UI
shows. When ``sequencer.url`` names a tsqd running elsewhere, nothing is started: its state is only probed.
"""
from __future__ import annotations

import logging
import logging.handlers
import os
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Callable

import requests

HEALTH_TIMEOUT = 2.0
READY_WAIT = 120.0          # a first start in a new environment can be long (imports scanned by an antivirus)
STOP_WAIT = 15.0            # tsqd kills its runs and packs their results meanwhile
BACKOFF = (1, 2, 5, 10, 30)
MAX_QUICK_EXITS = 5         # exits within QUICK seconds of their start in a row: tsqd cannot start, given up
QUICK = 30.0
TAIL = 40                   # lines of what tsqd printed kept, for why it ended


def _die_with_parent() -> None:
    """In the child, on Linux: SIGTERM when testsuit ends without stopping it (killed), rather than a tsqd
    left behind on its port."""
    try:
        import ctypes
        ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGTERM)    # PR_SET_PDEATHSIG
    except (OSError, AttributeError):
        pass


def exit_text(code: int) -> str:
    """An exit code, the signal named when it is one (negative on POSIX: killed)."""
    if code is not None and code < 0:
        try:
            return f"killed by {signal.Signals(-code).name}"
        except ValueError:
            return f"killed by signal {-code}"
    return f"exit code {code}"


def reason(lines) -> str:
    """Why tsqd ended, from the last lines it printed: its own error line (``tsqd: ...``), else the last line of a
    traceback, else its last line (empty: it printed nothing)."""
    lines = [line.strip() for line in lines if line.strip()]
    for line in reversed(lines):
        if line.startswith("tsqd: ") and not line.startswith("tsqd: configuration"):
            return line[len("tsqd: "):]
    if any(line.startswith("Traceback") for line in lines):
        return lines[-1]
    return lines[-1] if lines else ""


def tsqd_command() -> list[str]:
    """tsqd, in the Python of testsuit."""
    return [sys.executable, "-m", "testsuit.sequencer.daemon"]


def healthy(url: str) -> dict | None:
    """The /health of the tsqd at url (None: it does not answer)."""
    try:
        r = requests.get(f"{url}/health", timeout=HEALTH_TIMEOUT)
        data = r.json() if r.ok else None
    except (requests.RequestException, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("ok") else None


class Tsqd:
    """The tsqd of the sequencer mode, and its state: ``starting``, ``running``, ``restarting``, ``failed``,
    ``stopped``; ``remote`` for a tsqd testsuit does not start (sequencer.url) or found already running on
    its port (``adopted``)."""

    def __init__(self, url: str, listen: str | None, config: Path | None, log: Path, restart: bool = True,
                 command: list[str] | None = None, keep_days: int = 30,
                 on_exit: Callable[[str], None] | None = None) -> None:
        """:param listen: host:port of the tsqd to start (None: a tsqd running elsewhere, at url)
        :param config: the testsuit.toml it reads its [sequencer] settings from (None: its own lookup)
        :param command: the command starting tsqd (tests), its --listen and --config added
        :param keep_days: the log rolls at midnight and this many days of old ones are kept (0: all of them)
        :param on_exit: told each time tsqd ends by itself, with why (testsuit's launch log)"""
        self.url = url
        self.listen = listen
        self.config = config
        self.log = log
        self.restart = restart
        self.keep_days = keep_days
        self.on_exit = on_exit
        self._tail: deque[str] = deque(maxlen=TAIL)
        self._pumping: threading.Thread | None = None
        self._rolling: logging.Handler | None = None
        self.command = command or tsqd_command()
        self.state = "stopped" if listen else "remote"
        self.detail = ""
        self.restarts = 0
        self.last_exit: int | None = None
        self.started_at: float | None = None
        self.adopted = False
        self._proc: subprocess.Popen | None = None
        self._stopping = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._lock_log = threading.Lock()

    @property
    def managed(self) -> bool:
        return self.listen is not None

    @property
    def pid(self) -> int | None:
        return self._proc.pid if self._proc and self._proc.poll() is None else None

    # ── start, watch, restart ──────────────────────────────────────────

    def start(self) -> None:
        """Start tsqd and its watcher (returns at once: the state says when it answers)."""
        if not self.managed or self._thread:
            return
        if healthy(self.url):
            # a tsqd already answers there (left by a testsuit that did not end cleanly, or started by hand):
            # used as it is, not stopped with testsuit
            self.adopted = True
            self.state, self.detail = "remote", f"a tsqd already running at {self.url}: used as it is"
            return
        self._stopping.clear()
        self._thread = threading.Thread(target=self._watch, name="tsqd-supervisor", daemon=True)
        self._thread.start()

    def _spawn(self) -> subprocess.Popen:
        cmd = [*self.command, "--listen", self.listen]
        if self.config:
            cmd += ["--config", str(self.config)]
        self.log.parent.mkdir(parents=True, exist_ok=True)
        self._write_log(f"── {time.strftime('%Y-%m-%d %H:%M:%S')} testsuit starts: {' '.join(cmd)}")
        kwargs: dict = {}
        if os.name == "nt":
            # not in the console's group: Ctrl+C reaches testsuit only, which stops tsqd itself
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        else:
            kwargs["start_new_session"] = True
            if sys.platform.startswith("linux"):
                kwargs["preexec_fn"] = _die_with_parent
        # its stderr with its stdout: its errors (a configuration it cannot use, a traceback) are in its log
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                **kwargs)
        self._tail = deque(maxlen=TAIL)
        self._pumping = threading.Thread(target=self._pump, args=(proc.stdout, self._tail), name="tsqd-log",
                                         daemon=True)
        self._pumping.start()
        return proc

    def _write_log(self, line: str) -> None:
        """A line of the log of tsqd, which rolls at midnight and keeps keep_days old ones (tsqd.log.2026-12-01)."""
        with self._lock_log:
            if self._rolling is None:
                self._rolling = logging.handlers.TimedRotatingFileHandler(
                    self.log, when="midnight", backupCount=max(self.keep_days, 0), encoding="utf-8", errors="replace",
                    delay=True)
            record = logging.LogRecord("tsqd", logging.INFO, "", 0, line, None, None)
            self._rolling.handle(record)

    def _pump(self, stream, tail: deque) -> None:
        """What tsqd prints, into its rolling log (and its last lines into tail), until it ends."""
        try:
            for raw in iter(stream.readline, b""):
                line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                tail.append(line)
                self._write_log(line)
        except (OSError, ValueError):
            pass
        finally:
            try:
                stream.close()
            except OSError:
                pass

    def _watch(self) -> None:
        quick = 0
        while not self._stopping.is_set():
            self.state = "starting" if not self.restarts else "restarting"
            try:
                with self._lock:
                    self._proc = self._spawn()
            except OSError as e:
                self.state, self.detail = "failed", f"tsqd cannot be started: {e}"
                return
            self.started_at = time.time()
            self.detail = f"pid {self._proc.pid}"
            self._wait_ready()
            code = self._proc.wait()
            self.last_exit = code
            if self._stopping.is_set():
                break
            if self._pumping:
                self._pumping.join(2)               # its last lines read: they say why
            lived = time.time() - self.started_at
            why = reason(self._tail)
            ended = f"{exit_text(code)}{': ' + why if why else ''}"
            self._write_log(f"── {time.strftime('%Y-%m-%d %H:%M:%S')} tsqd ended after {lived:.1f} s ({ended})")
            if self.on_exit:
                try:
                    self.on_exit(f"sequencer: tsqd ended after {lived:.1f} s ({ended}); its log: {self.log}")
                except Exception:
                    pass
            quick = quick + 1 if lived < QUICK else 0
            if not self.restart:
                self.state, self.detail = "failed", f"tsqd ended ({ended}); sequencer.restart is off"
                return
            if quick >= MAX_QUICK_EXITS:
                self.state, self.detail = "failed", f"tsqd ended {quick} times right after its start ({ended})"
                return
            delay = BACKOFF[min(quick, len(BACKOFF) - 1)]
            self.state, self.detail = "restarting", f"tsqd ended ({ended}), restarted in {delay} s"
            self.restarts += 1
            if self._stopping.wait(delay):
                break
        self.state = "stopped"

    def _wait_ready(self) -> None:
        deadline = time.monotonic() + READY_WAIT
        while time.monotonic() < deadline and not self._stopping.is_set():
            if self._proc.poll() is not None:
                return
            if healthy(self.url):
                self.state, self.detail = "running", f"pid {self._proc.pid}"
                return
            self._stopping.wait(0.3)
        if self._proc.poll() is None and not self._stopping.is_set():
            self.detail = f"pid {self._proc.pid}, not answering at {self.url} yet"

    # ── stop ───────────────────────────────────────────────────────────

    def stop(self) -> None:
        """Stop tsqd (its active runs are killed, their finally steps run and results packed, as on Ctrl+C)."""
        self._stopping.set()
        with self._lock:
            proc = self._proc
        if proc and proc.poll() is None:
            try:
                # SIGTERM: tsqd stops as on Ctrl+C. On Windows, the process ends at once (TerminateProcess)
                proc.terminate()
                proc.wait(STOP_WAIT)
            except (OSError, subprocess.TimeoutExpired, ValueError):
                proc.kill()
                proc.wait()
        if self._thread:
            self._thread.join(5)
            self._thread = None
        if self.managed and not self.adopted:
            self.state = "stopped"

    def restart_now(self) -> None:
        """Stop tsqd and start it again (the Configuration tab)."""
        if not self.managed or self.adopted:
            raise RuntimeError("this tsqd is not started by testsuit: restart it where it runs")
        self.stop()
        self.restarts = 0
        self.start()

    # ── what the UI and `testsuit status` show ──────────────────────────

    def status(self) -> dict:
        state = self.state
        if state == "remote":
            state = "running" if healthy(self.url) else "unreachable"
        return {"state": state, "detail": self.detail, "url": self.url, "managed": self.managed and not self.adopted,
                "pid": self.pid, "restarts": self.restarts, "last_exit": self.last_exit,
                "started_at": self.started_at, "log": str(self.log) if self.managed and not self.adopted else None,
                "config": str(self.config) if self.config else None}

    def log_tail(self, lines: int = 200) -> str:
        try:
            with open(self.log, encoding="utf-8", errors="replace") as f:
                return "".join(deque(f, maxlen=lines))
        except OSError:
            return ""
