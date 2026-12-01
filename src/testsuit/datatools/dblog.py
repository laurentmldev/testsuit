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

"""The calls a request makes to a database, kept for a moment so that the page can show them live.

A page that runs a long request (listing the databases of a server) gives it a ``trace`` id: the server runs the
request inside ``tracing(trace)``, the code that talks to the database tells what it does with ``note()``, and the
page reads the lines so far with ``lines(trace, since)`` while it waits. The secrets (token, password) never reach
a line: ``hide()`` the secret when it is known, and anything that looks like one (a Bearer token, ``token=...``)
is masked anyway.
"""
from __future__ import annotations

import contextvars
import re
import threading
import time
from collections import OrderedDict

KEEP = 40            # traces kept (the oldest go first)
MAX_LINES = 500      # per trace
MASK = "***"

_current: contextvars.ContextVar["Trace | None"] = contextvars.ContextVar("testsuit_dblog", default=None)
_traces: "OrderedDict[str, Trace]" = OrderedDict()
_lock = threading.Lock()
_BEARER = re.compile(r"(?i)(bearer\s+)[^\s,;'\"&)]+")
_LOOKS_SECRET = re.compile(r"(?i)((?:token|password|passwd|secret|authorization)\s*[=:]\s*)[^\s,;'\"&)]+")


class Trace:
    def __init__(self) -> None:
        self.lines: list[dict] = []
        self.secrets: set[str] = set()
        self.done = False
        self.lock = threading.Lock()

    def add(self, text: str) -> None:
        text = redact(text, self.secrets)
        with self.lock:
            if len(self.lines) < MAX_LINES:
                self.lines.append({"t": round(time.time(), 3), "text": text})


def redact(text: str, secrets=()) -> str:
    for secret in secrets:
        if secret and len(secret) >= 3:
            text = text.replace(secret, MASK)
    text = _BEARER.sub(lambda m: m.group(1) + MASK, text)
    return _LOOKS_SECRET.sub(lambda m: m.group(1) + MASK, text)


class tracing:
    """``with tracing(trace_id):`` the notes of the code inside go to that trace (nothing without an id)."""

    def __init__(self, trace_id: object) -> None:
        self.id = str(trace_id)[:64] if trace_id and re.fullmatch(r"[A-Za-z0-9_-]{4,64}", str(trace_id)) else None
        self.trace: Trace | None = None
        self.token = None

    def __enter__(self) -> "tracing":
        if self.id:
            with _lock:
                self.trace = _traces.pop(self.id, None) or Trace()
                _traces[self.id] = self.trace
                while len(_traces) > KEEP:
                    _traces.popitem(last=False)
            self.token = _current.set(self.trace)
        return self

    def __exit__(self, *exc) -> None:
        if self.trace is not None:
            self.trace.done = True
            _current.reset(self.token)


def note(text: str) -> None:
    """One call to the database (what is sent, to where), for the page waiting on the request."""
    trace = _current.get()
    if trace is not None:
        trace.add(text)


def hide(*secrets: str | None) -> None:
    """Never show these (a token, a password) in the lines of the current trace."""
    trace = _current.get()
    if trace is not None:
        trace.secrets.update(s for s in secrets if isinstance(s, str))


def lines(trace_id: str, since: int = 0) -> dict:
    """{lines: [{t, text}] after the first ``since``, next: the count to ask from next time, done}."""
    with _lock:
        trace = _traces.get(trace_id)
    if trace is None:
        return {"lines": [], "next": since, "done": False}
    with trace.lock:
        out = trace.lines[since:]
        return {"lines": out, "next": since + len(out), "done": trace.done}
