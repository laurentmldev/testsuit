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

"""A small Nextcloud WebDAV server on a folder (PROPFIND of depth 0 and 1, GET, basic authentication), for the
tests of the Nextcloud file sources: serve(folder, user, password) gives (its URL, a function to stop it)."""
from __future__ import annotations

import base64
import threading
import time
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlparse
from xml.sax.saxutils import escape


def serve(folder: Path, user: str = "alice", password: str = "secret", port: int = 0, throttle: int | None = None):
    """throttle: bytes per second a download is sent at (None: at once)."""
    folder = Path(folder)
    dav = f"/remote.php/dav/files/{user}"
    expected = "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _target(self) -> Path | None:
            if self.headers.get("Authorization") != expected:
                self.send_response(401)
                self.send_header("WWW-Authenticate", 'Basic realm="nc"')
                self.end_headers()
                return None
            path = unquote(urlparse(self.path).path)
            if not path.startswith(dav):
                self.send_error(404)
                return None
            target = (folder / path[len(dav):].strip("/")).resolve()
            if not target.is_relative_to(folder.resolve()) or not target.exists():
                self.send_error(404)
                return None
            return target

        def _response(self, p: Path) -> str:
            rel = p.relative_to(folder.resolve()).as_posix()
            href = quote(dav + ("/" + rel if rel != "." else "") + ("/" if p.is_dir() else ""))
            st = p.stat()
            props = "<d:resourcetype><d:collection/></d:resourcetype>" if p.is_dir() else (
                f"<d:resourcetype/><d:getcontentlength>{st.st_size}</d:getcontentlength>"
                f'<d:getetag>"{int(st.st_mtime_ns)}-{st.st_size}"</d:getetag>')
            return (f"<d:response><d:href>{escape(href)}</d:href><d:propstat><d:prop>{props}"
                    f"<d:getlastmodified>{formatdate(st.st_mtime, usegmt=True)}</d:getlastmodified>"
                    "</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>")

        def do_PROPFIND(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            target = self._target()
            if target is None:
                return
            items = [target]
            if target.is_dir() and self.headers.get("Depth", "1") != "0":
                items += sorted(target.iterdir())
            body = ('<?xml version="1.0"?><d:multistatus xmlns:d="DAV:">' +
                    "".join(self._response(p) for p in items) + "</d:multistatus>").encode()
            self.send_response(207)
            self.send_header("Content-Type", "application/xml; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            target = self._target()
            if target is None:
                return
            if target.is_dir():
                self.send_error(405)
                return
            data = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if not throttle:
                self.wfile.write(data)
                return
            step = max(1, throttle // 10)
            for i in range(0, len(data), step):
                self.wfile.write(data[i:i + step])
                time.sleep(0.1)

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def stop():
        server.shutdown()
        server.server_close()
    return f"http://127.0.0.1:{server.server_address[1]}", stop
