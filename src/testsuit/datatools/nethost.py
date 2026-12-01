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


"""The address of a database on this machine given as localhost, as it answers. On Windows, localhost is tried first
as ::1 (IPv6): a server listening on IPv4 only (Docker Desktop's ports often) leaves each new connection waiting for
its timeout before 127.0.0.1 is tried, seconds per request (10 s for a listing, most of a minute for a small write).
reachable_url() tries both, once per port, and gives the URL with the one that answers."""
import socket
import threading
import urllib.parse

_PROBE_TIMEOUT = 0.5
_cache: dict[tuple[str, int], str] = {}
_lock = threading.Lock()


def _answering(port: int) -> str | None:
    for ip in ("127.0.0.1", "::1"):
        try:
            with socket.create_connection((ip, port), timeout=_PROBE_TIMEOUT):
                return ip
        except OSError:
            continue
    return None


def reachable_url(url: str | None) -> str | None:
    """url with localhost replaced by the loopback address that answers (http only: an https certificate names
    the host); any other URL, or when neither answers, as it is."""
    if not url:
        return url
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "http" or (parsed.hostname or "").lower() != "localhost":
        return url
    port = parsed.port or 80
    with _lock:
        ip = _cache.get(("localhost", port))
        if ip is None:
            ip = _answering(port)
            if ip is not None:          # none answering (the server not up yet): tried again next time
                _cache[("localhost", port)] = ip
    if ip is None:
        return url
    from testsuit.datatools import dblog
    dblog.note(f"localhost:{port} answers on {ip}: used directly (no wait on the other loopback address)")
    host = f"[{ip}]" if ":" in ip else ip
    netloc = (parsed.netloc.rsplit("@", 1)[0] + "@" if "@" in parsed.netloc else "") + f"{host}:{port}"
    return urllib.parse.urlunsplit(parsed._replace(netloc=netloc))
