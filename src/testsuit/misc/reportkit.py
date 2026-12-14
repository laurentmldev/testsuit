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

"""What the HTML reports of testsuit have in common: the exploit report (exploit_runner) and the reports of the
sequencer (run report, test plan, campaign report).

- checksums: the SHA-256 of a report, given beside it (never sealed in it), to be checked with ``sha256sum -c``;
- links to the files a report names, that still lead to them once the report is moved with its results folder;
- the values of template keys in a rendered file, highlighted, each telling its expression and its keys;
- the look of the review notes and banners (draft, final).
"""
from __future__ import annotations

import hashlib
import html
import os
from pathlib import Path
from urllib.parse import quote

e = html.escape


# ── checksums ──────────────────────────────────────────────────────────────

def file_sha256(path) -> str:
    """The SHA-256 of a file, in hexadecimal (shown beside a report, to check it with sha256sum)."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_line(sha: str, name: str) -> str:
    """A line of a checksum file, as ``sha256sum`` writes it and ``sha256sum -c`` reads it."""
    return f"{sha}  {name}\n"


def write_sha256_file(path) -> tuple[str, Path]:
    """Write ``<file>.sha256`` beside a file: its SHA-256, for ``sha256sum -c``. Returns (sha, checksum file)."""
    path = Path(path)
    sha = file_sha256(path)
    target = path.with_name(path.name + ".sha256")
    target.write_text(sha256_line(sha, path.name), encoding="utf-8")
    return sha, target


# SHA-256 of a page in the browser, offline: WebCrypto when the page has it (file://, https, localhost), else the
# implementation below (a report served over plain http has no crypto.subtle). sha256Hex(Uint8Array) -> Promise<hex>.
SHA256_JS = r"""
async function sha256Hex(bytes) {
    if (window.crypto && crypto.subtle && crypto.subtle.digest) {
        try {
            const d = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes));
            return Array.from(d, b => b.toString(16).padStart(2, '0')).join('');
        } catch (e) { /* not a secure context: computed below */ }
    }
    const K = new Uint32Array([
        0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,0xd807aa98,0x12835b01,
        0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,
        0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,
        0x06ca6351,0x14292967,0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,
        0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,0x19a4c116,0x1e376c08,
        0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,
        0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2]);
    const H = new Uint32Array([0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19]);
    const n = bytes.length, total = Math.ceil((n + 9) / 64) * 64;
    const m = new Uint8Array(total); m.set(bytes); m[n] = 0x80;
    const dv = new DataView(m.buffer);
    dv.setUint32(total - 8, Math.floor(n / 0x20000000)); dv.setUint32(total - 4, (n << 3) >>> 0);
    const W = new Uint32Array(64);
    const r = (x, k) => (x >>> k) | (x << (32 - k));
    for (let o = 0; o < total; o += 64) {
        for (let i = 0; i < 16; i++) W[i] = dv.getUint32(o + 4 * i);
        for (let i = 16; i < 64; i++) {
            const s0 = r(W[i-15], 7) ^ r(W[i-15], 18) ^ (W[i-15] >>> 3), s1 = r(W[i-2], 17) ^ r(W[i-2], 19) ^ (W[i-2] >>> 10);
            W[i] = (W[i-16] + s0 + W[i-7] + s1) >>> 0;
        }
        let [a, b, c, d, e, f, g, h] = H;
        for (let i = 0; i < 64; i++) {
            const t1 = (h + (r(e, 6) ^ r(e, 11) ^ r(e, 25)) + ((e & f) ^ (~e & g)) + K[i] + W[i]) >>> 0;
            const t2 = ((r(a, 2) ^ r(a, 13) ^ r(a, 22)) + ((a & b) ^ (a & c) ^ (b & c))) >>> 0;
            h = g; g = f; f = e; e = (d + t1) >>> 0; d = c; c = b; b = a; a = (t1 + t2) >>> 0;
        }
        H[0] += a; H[1] += b; H[2] += c; H[3] += d; H[4] += e; H[5] += f; H[6] += g; H[7] += h;
    }
    return Array.from(H, x => x.toString(16).padStart(8, '0')).join('');
}
"""


# ── links to files ─────────────────────────────────────────────────────────

def file_href(path, report_dir, server_url: str | None = None, server_root=None) -> str | None:
    """Where a link to a file named by a report leads, so that it still does once the report is moved:

    - a file under the report's folder: relative to the report (it works opened from the disk, served by a file
      server, or with the results folder zipped and sent);
    - else, under ``server_root`` (the folder served at ``server_url``): its URL on that server;
    - else its ``file://`` URL, which leads to it on the machine that made the report.

    None for a path that is not one (an empty value, a URL is given back as is)."""
    if path is None or str(path).strip() == "":
        return None
    text = str(path)
    if "://" in text:
        return text
    p = Path(text)
    if not p.is_absolute():
        return None                     # relative to what? left as text
    p = Path(os.path.abspath(p))
    report_dir = Path(os.path.abspath(report_dir))
    if p == report_dir or report_dir in p.parents:
        rel = os.path.relpath(p, report_dir).replace(os.sep, "/")
        return quote(rel if rel != "." else "./") + ("/" if p.is_dir() and rel != "." else "")
    if server_url and server_root is not None:
        root = Path(os.path.abspath(server_root))
        if p == root or root in p.parents:
            return server_url.rstrip("/") + "/" + quote(p.relative_to(root).as_posix())
    return p.as_uri()


def file_link_html(path, report_dir, label: str | None = None, server_url: str | None = None, server_root=None,
                   cls: str = "file-link") -> str:
    """A link to a file named by a report (``file_href``), its path as text unless label; the path alone, escaped,
    when it can't be linked."""
    text = e(str(label if label is not None else path))
    href = file_href(path, report_dir, server_url, server_root)
    if not href:
        return text
    return f'<a class="{cls}" href="{e(href)}" target="_blank" title="{e(str(path))}">{text}</a>'


# ── values of template keys ────────────────────────────────────────────────

def _utf16_to_index(text: str) -> list[int]:
    """index[u] = position in text of UTF-16 offset u (values_of counts offsets as editors do)."""
    index = []
    for i, c in enumerate(text):
        index.append(i)
        if ord(c) > 0xFFFF:
            index.append(i)
    index.append(len(text))
    return index


def key_value_title(expression: str, keys: list[str], origins: dict[str, str] | None = None) -> str:
    """Tooltip of a value: its expression, then each key it reads and the dictionary that defines it."""
    lines = ["{{ " + str(expression).strip() + " }}"]
    for k in keys or []:
        origin = (origins or {}).get(k)
        lines.append(f"{k}" + (f"  ← {Path(origin).name}" if origin else ""))
    return "\n".join(lines)


def highlight_values_html(text: str, values: dict | None, origins: dict[str, str] | None = None,
                          start: int = 0, end: int | None = None) -> str:
    """The escaped text of a rendered file (or its part [start, end[, in characters) with the value of each
    '{{ expression }}' in a ``span.key-value``, its expression and keys in the tooltip.

    values: as ``Keys.values_of`` gives them: ``{"expressions": [...], "values": [[start, end, expression, keys]]}``
    (UTF-16 offsets); None or empty: the text escaped only."""
    end = len(text) if end is None else end
    if not values or not values.get("values"):
        return e(text[start:end])
    index = _utf16_to_index(text)
    expressions = values.get("expressions") or []
    out, last = [], start
    for v in sorted(values["values"], key=lambda v: v[0]):
        try:
            a, b, x, keys = v
            a, b = index[a], index[b]
        except (ValueError, IndexError, TypeError):
            continue
        if a < last or b > end or a < start:
            continue
        expression = expressions[x] if isinstance(x, int) and 0 <= x < len(expressions) else str(x)
        out.append(e(text[last:a]))
        out.append(f'<span class="key-value" title="{e(key_value_title(expression, keys, origins))}">{e(text[a:b])}</span>')
        last = b
    out.append(e(text[last:end]))
    return "".join(out)


# ── look ───────────────────────────────────────────────────────────────────

# colors with fallbacks: the sequencer's reports set the variables (light and dark), the exploit report does not
CSS = """
.key-value { background:var(--runbg, #e8f0fe); color:var(--run, #1a4fa0); border-radius:3px; padding:0 1px;
  text-decoration:underline dotted; text-underline-offset:3px; cursor:help; }
a.file-link { color:var(--run, #0056b3); text-decoration:none; word-break:break-all; }
a.file-link:hover { text-decoration:underline; }
.review-banner { margin:0 0 14px; padding:8px 14px; border-radius:8px; border:1px solid var(--line, #d0d5dd); }
.review-banner.draft { background:var(--errbg, #fef0c7); color:var(--err, #7a2e0e); }
.review-banner.final { background:var(--okbg, #e7f6ee); color:var(--ok, #0f5132); }
.review-line.accepted b { color:var(--ok, #0f7b3f); } .review-line.rejected b { color:var(--bad, #b42318); }
.review-line.comment b { color:var(--muted, #667085); }
code.sha { font-size:11.5px; word-break:break-all; }
"""
