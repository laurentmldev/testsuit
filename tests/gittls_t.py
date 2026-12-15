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

"""[git] of testsuit.toml (testsuit.gittls): the certificates git checks reach every git command through the
environment, and a pull or push refused for the server's certificate says so instead of blaming the credentials."""
import os
import subprocess

import pytest

from testsuit import gittls
from testsuit.app.config import ConfigError, load_config

OPENSSL = ("fatal: unable to access 'https://gitlab.example.org/group/scn.git/': SSL certificate problem: unable to "
           "get local issuer certificate")
SCHANNEL = ("fatal: unable to access 'https://gitlab.example.org/g/r.git/': schannel: SEC_E_UNTRUSTED_ROOT (0x80090325) "
            "- The certificate chain was issued by an authority that is not trusted.")
GNUTLS = "fatal: unable to access 'https://git.example.org/r.git/': server certificate verification failed. CAfile: none"


@pytest.fixture
def git_env():
    """os.environ's GIT_CONFIG_* and the module's baseline put back after the test."""
    saved = {k: v for k, v in os.environ.items() if k.startswith("GIT_CONFIG_")}
    gittls._baseline = None
    yield
    for k in [k for k in os.environ if k.startswith("GIT_CONFIG_")]:
        del os.environ[k]
    os.environ.update(saved)
    gittls._baseline = None


@pytest.mark.parametrize("error", [OPENSSL, SCHANNEL, GNUTLS])
def test_a_certificate_error_gets_the_certificate_hint(error):
    assert gittls.is_certificate_error(error)
    assert gittls.hint(error, "check the credentials") == gittls.CERTIFICATE_HINT


def test_other_errors_keep_their_hint():
    error = "remote: HTTP Basic: Access denied\nfatal: Authentication failed for 'https://gitlab.example.org/r.git/'"
    assert not gittls.is_certificate_error(error)
    assert gittls.hint(error, "check the credentials") == "check the credentials"


def test_settings_follow_the_entries_already_in_the_environment(tmp_path):
    env = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.autocrlf", "GIT_CONFIG_VALUE_0": "false", "PATH": "x"}
    ca = tmp_path / "ca.pem"
    assert gittls.apply(ca, None, env) == [("http.sslCAInfo", str(ca))]
    assert env == {"GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "core.autocrlf", "GIT_CONFIG_VALUE_0": "false",
                   "GIT_CONFIG_KEY_1": "http.sslCAInfo", "GIT_CONFIG_VALUE_1": str(ca), "PATH": "x"}


def test_the_backend_is_for_windows_only(tmp_path, monkeypatch):
    ca = tmp_path / "ca.pem"
    monkeypatch.setattr(gittls.os, "name", "posix")
    assert gittls.git_config(None, "schannel") == []
    monkeypatch.setattr(gittls.os, "name", "nt")
    assert gittls.git_config(None, "schannel") == [("http.sslBackend", "schannel")]
    assert gittls.git_config(ca, "schannel") == [("http.sslCAInfo", str(ca)), ("http.sslBackend", "schannel"),
                                                 ("http.schannelUseSSLCAInfo", "true")]


def test_testsuit_toml_gives_git_its_ca_bundle(tmp_path, git_env):
    (tmp_path / "company-ca.pem").write_text("-----BEGIN CERTIFICATE-----\n")
    config = tmp_path / "testsuit.toml"
    config.write_text('[git]\nssl_ca_info = "company-ca.pem"\n')
    load_config(config)
    seen = subprocess.run(["git", "config", "--get", "http.sslCAInfo"], cwd=tmp_path, capture_output=True, text=True,
                          env=dict(os.environ))
    assert seen.stdout.strip() == str((tmp_path / "company-ca.pem").resolve())
    # reloaded without [git]: git's own configuration again
    config.write_text('modes = ["exploit"]\n')
    load_config(config)
    assert "http.sslCAInfo" not in os.environ.values()


def test_a_missing_ca_bundle_is_an_error_at_the_start(tmp_path, git_env):
    config = tmp_path / "testsuit.toml"
    config.write_text('[git]\nssl_ca_info = "nowhere.pem"\n')
    with pytest.raises(ConfigError, match="git.ssl_ca_info"):
        load_config(config)


def test_a_pull_refused_for_the_certificate_says_so(tmp_path):
    """The workspace git bar's Pull, on a server whose certificate git refuses (a fake git that fails as git does)."""
    from testsuit.exploit.editor.gitfolder import GitFolder
    repo = tmp_path / "repo"
    repo.mkdir()
    run = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)   # noqa: E731
    run("init", "-q", "-b", "main")
    run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "first")
    run("remote", "add", "origin", "https://gitlab.example.org/group/scn.git")
    folder = GitFolder(repo)
    folder._remote = lambda *a, **k: subprocess.CompletedProcess([], 128, "", OPENSSL)
    result = folder.pull({"username": "me", "password": "secret"})
    assert result["ok"] is False and result["hint"] == gittls.CERTIFICATE_HINT
