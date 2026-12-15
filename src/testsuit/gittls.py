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

"""The certificates git checks when it talks to a git server over https (the [git] table of testsuit.toml), and the
hint shown when git refuses the server's certificate.

A company's git server often has a certificate signed by the company's own certificate authority. Browsers trust it
(the authority is in the system's store), git often does not: on Windows, Git for Windows uses by default its own
bundle of public authorities (OpenSSL), not the Windows certificate store; on Linux, the system's bundle may lack the
company's authority. [git] ssl_ca_info gives git a bundle (PEM) that holds it; [git] ssl_backend = "schannel" (Windows
only) makes git use the Windows certificate store, as the browsers do. The certificate is always checked: nothing here
turns that off.

The settings reach every git command of testsuit and of its child processes (tsqd) through the environment, as
git's GIT_CONFIG_COUNT / GIT_CONFIG_KEY_<n> / GIT_CONFIG_VALUE_<n> (git 2.31 or later): the same as `git -c`, so they win
over the user's and the repository's git configuration for these commands only. Entries already in the environment
of testsuit are kept, before ours."""
from __future__ import annotations

import os
import re
from pathlib import Path

_PREFIXES = ("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")
_baseline: dict[str, str] | None = None        # the GIT_CONFIG_* of the environment testsuit was started with

CERTIFICATE_HINT = ("git does not trust the certificate of the git server (often a company's own certificate "
                    "authority): give git that authority's certificate with [git] ssl_ca_info in testsuit.toml, or on "
                    "Windows use the Windows certificate store with [git] ssl_backend = \"schannel\"")

# what git (curl with OpenSSL, GnuTLS or Secure Channel) says when it refuses the server's certificate
_CERTIFICATE = re.compile(
    r"SSL certificate problem|certificate verify failed|unable to get local issuer certificate|self[- ]signed "
    r"certificate|server certificate verification failed|certificate is not trusted|issuer certificate|"
    r"SEC_E_UNTRUSTED_ROOT|CERT_E_UNTRUSTEDROOT|CERT_TRUST_|SEC_E_CERT_UNKNOWN|unable to verify the first certificate",
    re.I)


def is_certificate_error(text: str | None) -> bool:
    return bool(text and _CERTIFICATE.search(text))


def hint(error: str | None, default: str) -> str:
    """The hint for a git command that talked to a server and failed: what to do about its certificate when git
    refused it, else the default."""
    return CERTIFICATE_HINT if is_certificate_error(error) else default


def git_config(ca_info: Path | None, backend: str | None) -> list[tuple[str, str]]:
    """The git settings of [git]: http.sslCAInfo, and http.sslBackend on Windows (Git for Windows alone has a choice).
    With both, http.schannelUseSSLCAInfo so that Secure Channel checks against that bundle too (else git leaves it
    out with schannel)."""
    pairs = []
    if ca_info:
        pairs.append(("http.sslCAInfo", str(ca_info)))
    if backend and os.name == "nt":
        pairs.append(("http.sslBackend", backend))
        if ca_info and backend == "schannel":
            pairs.append(("http.schannelUseSSLCAInfo", "true"))
    return pairs


def apply(ca_info: Path | None, backend: str | None, environ: os._Environ | dict | None = None) -> list[tuple[str, str]]:
    """Put the git settings of [git] in the environment (os.environ by default), in place of those of an earlier call
    (a reloaded testsuit.toml). Returns them."""
    global _baseline
    env = os.environ if environ is None else environ
    if environ is None and _baseline is None:
        _baseline = {k: v for k, v in env.items() if k == "GIT_CONFIG_COUNT" or k.startswith(_PREFIXES)}
    base = _baseline if environ is None else {k: v for k, v in env.items()
                                               if k == "GIT_CONFIG_COUNT" or k.startswith(_PREFIXES)}
    for k in [k for k in env if k == "GIT_CONFIG_COUNT" or k.startswith(_PREFIXES)]:
        del env[k]
    env.update(base or {})
    pairs = git_config(ca_info, backend)
    if pairs:
        try:
            n = int((base or {}).get("GIT_CONFIG_COUNT", "0") or 0)
        except ValueError:
            n = 0
        for i, (key, value) in enumerate(pairs, start=n):
            env[f"GIT_CONFIG_KEY_{i}"] = key
            env[f"GIT_CONFIG_VALUE_{i}"] = value
        env["GIT_CONFIG_COUNT"] = str(n + len(pairs))
    return pairs
