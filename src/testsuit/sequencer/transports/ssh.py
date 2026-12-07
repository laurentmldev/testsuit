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

"""The ``ssh`` transport (AsyncSSH): key-based login, SFTP transfers, commands in their own process group.

Host variables used: ``ansible_host``, ``ansible_user``, ``ansible_port``, ``ansible_ssh_private_key_file``,
``tsq_ssh_host_key`` (the host's public key(s) or ``SHA256:`` fingerprint(s): when given, the server must present
one of them, and ``known_hosts`` files are not read for that host),
and ``tsq_ssh_options`` (extra ``asyncssh.connect`` keyword arguments, for example ``known_hosts: null``),
``tsq_shell`` (the shell commands run under: ``sh``, the default, for steps and commands; the login shell for
short checks; with ``tsq_shell``, that shell for both), and ``tsq_ssh_jump`` (another host its login goes through,
like ``ssh -J``: the connection is tunnelled in the SSH connection to that host, with that host's own settings,
so commands, SFTP transfers and their progress work as for a host the sequencer reaches itself). Commands run through ``setsid -w`` so that the whole process tree can be killed; the group id is
written to the step's pid file on the component.
"""
from __future__ import annotations

import asyncio
import base64
import os
import re
import posixpath
import shlex
import stat
from pathlib import Path
from typing import Callable

from testsuit.sequencer.transports import LogSink, Process, Result, Transport, env_prefix
from testsuit.sequencer.util import SequencerError


def pinned_host_keys(value) -> list[str]:
    """The entries of a ``tsq_ssh_host_key`` (a string, or a list of strings), checked: each is an OpenSSH public
    key line (``ssh-ed25519 AAAA... [comment]``) or a ``SHA256:`` fingerprint. Empty when none is given.
    Syntax only, without asyncssh: the inventory checks it at load time."""
    if value is None or value == "" or value == []:
        return []
    entries = value if isinstance(value, list) else [value]
    out = []
    for entry in entries:
        if not isinstance(entry, str) or not entry.strip():
            raise SequencerError(f"tsq_ssh_host_key: '{entry}' is not a public key or a fingerprint")
        entry = entry.strip()
        if entry.startswith("SHA256:"):
            if not re.fullmatch(r"SHA256:[A-Za-z0-9+/]{43}=?", entry):
                raise SequencerError(f"tsq_ssh_host_key: '{entry}' is not a SHA256 fingerprint "
                                     f"(as 'ssh-keygen -lf' prints it)")
        else:
            parts = entry.split()
            if len(parts) >= 3 and re.fullmatch(r"(ssh-|ecdsa-|sk-)[a-z0-9@.\-]+", parts[1]):
                raise SequencerError(f"tsq_ssh_host_key: '{entry[:40]}...' starts with a host name or marker, as in "
                                     f"known_hosts: give the key alone, from '{parts[1]}'")
            if len(parts) < 2 or not re.fullmatch(r"(ssh-|ecdsa-|sk-)[a-z0-9@.\-]+", parts[0]):
                raise SequencerError(f"tsq_ssh_host_key: '{entry[:40]}' is neither a public key ('ssh-ed25519 "
                                     f"AAAA...', as in the server's /etc/ssh/ssh_host_*_key.pub) nor a "
                                     f"'SHA256:' fingerprint (as 'ssh-keygen -lf' prints it)")
            try:
                base64.b64decode(parts[1], validate=True)
            except ValueError:
                raise SequencerError(f"tsq_ssh_host_key: the key data of '{entry[:40]}' is not base64") from None
        out.append(entry)
    return out


def _fingerprint(text: str) -> str:
    return text.rstrip("=")


def asyncssh_host_key_error() -> tuple:
    """The exception asyncssh raises for an untrusted host key (a key exchange failure), () without asyncssh."""
    try:
        import asyncssh
    except ImportError:                     # pragma: no cover
        return ()
    return (asyncssh.HostKeyNotVerifiable,)


def asyncssh_tunnel_error() -> tuple:
    """The exception asyncssh raises when a jump host refuses a tunnel, () without asyncssh."""
    try:
        import asyncssh
    except ImportError:                     # pragma: no cover
        return ()
    return (asyncssh.ChannelOpenError,)


class SshTransport(Transport):

    name = "ssh"

    def __init__(self, component, remote_root: str | None = None) -> None:
        super().__init__(component, remote_root)
        self._conn = None
        self._lock = asyncio.Lock()
        self._home: str | None = None

    async def connection(self):
        try:
            import asyncssh
        except ImportError as e:
            raise SequencerError("the ssh transport needs asyncssh: pip install 'testsuit[sequencer]'") from e
        async with self._lock:
            if self._conn is not None and not self._conn.is_closed():
                return self._conn
            options = self._options(asyncssh)
            through = ""
            if self.jump is not None:              # tsq_ssh_jump: tunnelled in the connection to that host
                if not isinstance(self.jump, SshTransport):
                    raise SequencerError(f"ssh to {self.host}: tsq_ssh_jump: {self.jump.component.id} does not use "
                                         f"the ssh transport")
                through = f" through {self.jump.component.id} ({self.jump.host})"
                try:
                    options["tunnel"] = await self.jump.connection()
                except SequencerError as e:
                    raise SequencerError(f"ssh to {self.host}{through}: {e}") from e
            try:
                self._conn = await asyncssh.connect(self.host, **options)
            except (OSError, asyncssh.Error, asyncio.TimeoutError) as e:
                raise SequencerError(f"ssh to {self.host}{through}: {self._why(e, options)}") from e
            return self._conn

    def _options(self, asyncssh) -> dict:
        """The ``asyncssh.connect`` options of its login (no tunnel): user, port, key, host key checks."""
        options = dict(self.vars.get("tsq_ssh_options") or {})
        if self.vars.get("ansible_user"):
            options.setdefault("username", str(self.vars["ansible_user"]))
        if self.vars.get("ansible_port"):
            options.setdefault("port", int(self.vars["ansible_port"]))
        key = self.vars.get("ansible_ssh_private_key_file")
        if key:
            options.setdefault("client_keys", [os.path.expanduser(str(key))])
        options.setdefault("keepalive_interval", 15)
        options.setdefault("connect_timeout", 15)
        pinned = self._pinned(asyncssh)
        if pinned:
            options.update(pinned)
        return options

    def _pinned(self, asyncssh) -> dict:
        """The ``asyncssh.connect`` options checking the server against ``tsq_ssh_host_key``, {} without one.

        The declared keys replace any known_hosts file (and a ``known_hosts`` of ``tsq_ssh_options``): the server
        must present one of them, or one matching a declared fingerprint, else the login fails."""
        entries = pinned_host_keys(self.vars.get("tsq_ssh_host_key"))
        if not entries:
            return {}
        keys, fingerprints = [], set()
        for entry in entries:
            if entry.startswith("SHA256:"):
                fingerprints.add(_fingerprint(entry))
            else:
                try:
                    keys.append(asyncssh.import_public_key(entry))
                except (asyncssh.KeyImportError, ValueError) as e:
                    raise SequencerError(f"ssh to {self.host}: tsq_ssh_host_key '{entry[:40]}...': {e}") from e

        class PinnedClient(asyncssh.SSHClient):
            def validate_host_public_key(self, host, addr, port, key) -> bool:
                return _fingerprint(key.get_fingerprint("sha256")) in fingerprints

        # a non-empty tuple (keys, CA keys, revoked keys): an empty value would read ~/.ssh/known_hosts instead
        return {"known_hosts": (keys, [], []), "client_factory": PinnedClient}

    def _why(self, e: BaseException, options: dict) -> str:
        """The reason of a failed login, never empty (a timeout has no message), with what to check."""
        port = options.get("port", 22)
        if self.jump is not None and isinstance(e, asyncssh_tunnel_error()):
            return (f"{e}: {self.jump.component.id} did not open the tunnel to port {port} (sshd there refusing "
                    f"TCP forwarding, AllowTcpForwarding no, or the component down or unknown to it?)")
        if isinstance(e, asyncssh_host_key_error()):
            if self.vars.get("tsq_ssh_host_key"):
                return (f"{e}: the server's key is not the one declared in tsq_ssh_host_key (key changed, or "
                        f"not the expected server?)")
            return (f"{e}: its key is in no known_hosts file of the user running the sequencer; declare it in "
                    f"tsq_ssh_host_key (ssh-keygen -F {self.host} prints it, from a host that knows it)")
        if isinstance(e, (asyncio.TimeoutError, TimeoutError)):
            why = f"no answer on port {port} within {options.get('connect_timeout')} s (sshd not running, or a firewall?)"
        elif isinstance(e, ConnectionRefusedError):
            why = f"connection refused on port {port} (sshd not running?)"
        else:
            why = str(e) or type(e).__name__
        if self.host in ("localhost", "127.0.0.1", "::1") and self.jump is None:
            why += "; for a component on the sequencer host itself, set tsq_transport: local"
        return why

    async def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    async def resolve_root(self) -> str:
        if self._root.startswith("~"):
            if self._home is None:
                result = await self.shell("echo $HOME", timeout=20)
                if not result.completed:
                    raise SequencerError(f"ssh to {self.host}: {result.error}")
                self._home = result.output.strip()
            return self._home + self._root[1:]
        return self._root

    async def start(self, command: str, *, env: dict | None = None, log: LogSink | None = None,
                    pidfile: str | None = None) -> Process:
        conn = await self.connection()
        script = env_prefix(env) + command
        shell = self.shell_command or "sh"                  # the command's shell (tsq_shell); sh by default
        if pidfile:
            folder = posixpath.dirname(pidfile)
            wrapped = (f"mkdir -p {shlex.quote(folder)} && exec setsid -w sh -c 'echo $$ > \"$0\"; exec {shell} -c \"$1\"' "
                       f"{shlex.quote(pidfile)} {shlex.quote(script)}")
        else:
            wrapped = self.in_shell(script)                 # else the login shell runs it
        try:
            proc = await conn.create_process(wrapped, stderr=asyncio.subprocess.STDOUT, encoding=None)
        except Exception as e:
            raise SequencerError(f"ssh to {self.host}: {e}") from e
        process = Process()

        async def drain():
            try:
                while True:
                    chunk = await proc.stdout.read(65536)
                    if not chunk:
                        break
                    process.feed(chunk, log)
                completed = await proc.wait(check=False)
                signal = completed.exit_signal[0] if completed.exit_signal else None
                code = completed.exit_status if completed.exit_status is not None and completed.exit_status >= 0 else None
                error = f"killed by {signal}" if signal else (None if code is not None else "connection lost")
                process.done.set_result(Result(code, process.text(), error=error, signal=signal))
            except Exception as e:
                if not process.done.done():
                    process.done.set_result(Result(None, process.text(), error=f"transport: {e}"))

        async def killer():
            proc.close()
        process.killer = killer
        process.task = asyncio.ensure_future(drain())
        return process

    async def put(self, local: Path, remote: str) -> None:
        conn = await self.connection()
        remote = await self._expand(remote)
        result = await self.shell(f"rm -rf {shlex.quote(remote)} && mkdir -p {shlex.quote(remote)}")
        if not result.completed or result.exit_status:
            raise SequencerError(f"cannot prepare {remote} on {self.host}: {result.error or result.output}")
        async with conn.start_sftp_client() as sftp:
            for path in sorted(local.rglob("*")):
                target = posixpath.join(remote, path.relative_to(local).as_posix())
                if path.is_dir():
                    await sftp.makedirs(target, exist_ok=True)
                else:
                    await sftp.put(str(path), target, preserve=True)

    async def get(self, remote: str, local: Path, progress: Callable[[int, int], None] | None = None) -> int:
        conn = await self.connection()
        remote = await self._expand(remote)
        async with conn.start_sftp_client() as sftp:
            if not await sftp.isdir(remote):
                return 0
            files: list[tuple[str, Path, int]] = []          # listed first: the total of the progress

            async def walk(folder: str, target: Path):
                target.mkdir(parents=True, exist_ok=True)
                for entry in await sftp.readdir(folder):
                    if entry.filename in (".", ".."):
                        continue
                    source = posixpath.join(folder, entry.filename)
                    mode = entry.attrs.permissions or 0
                    if stat.S_ISDIR(mode):
                        await walk(source, target / entry.filename)
                    elif stat.S_ISREG(mode):
                        files.append((source, target / entry.filename, entry.attrs.size or 0))
            await walk(remote, local)
            total = sum(size for _, _, size in files)
            done = 0
            if progress:
                progress(0, total)
            def told(before: int):                      # asyncssh's progress_handler of one file
                return lambda _src, _dst, copied, _size: progress(min(total, before + copied), total)
            for source, target, size in files:
                await sftp.get(source, str(target), preserve=True, progress_handler=told(done) if progress else None)
                done += size
                if progress:
                    progress(done, total)
        return done

    async def _expand(self, path: str) -> str:
        if path.startswith("~"):
            root = self._root
            self._root = path
            try:
                return await self.resolve_root()
            finally:
                self._root = root
        return path

    async def run(self, command: str, **kwargs) -> Result:
        try:
            return await super().run(command, **kwargs)
        except SequencerError as e:          # pragma: no cover - start() errors are already results
            return Result(None, error=f"transport: {e}")


KNOWN_HOSTS = "/tmp/tsq_known_hosts"                # the pinned host keys, for the commands by hand


def _known_hosts_lines(t: SshTransport) -> list[str]:
    """The lines of a known_hosts file holding the host keys pinned for a host (tsq_ssh_host_key, fingerprints
    left out: a known_hosts file cannot hold them)."""
    port = str(t.vars.get("ansible_port") or 22)
    name = t.host if port == "22" else f"[{t.host}]:{port}"
    return [f"{name} {' '.join(entry.split()[:2])}" for entry in pinned_host_keys(t.vars.get("tsq_ssh_host_key"))
            if not entry.startswith("SHA256:")]


def _host_key_args(t: SshTransport) -> list[str]:
    """The OpenSSH options checking a host's key as the sequencer does: its pinned keys (in KNOWN_HOSTS), none when
    only fingerprints are pinned or ``known_hosts`` is null in tsq_ssh_options (the -v output then shows the key's
    SHA256 fingerprint, to compare), else the user's known_hosts."""
    if _known_hosts_lines(t):
        return ["-o", f"UserKnownHostsFile={KNOWN_HOSTS}", "-o", "StrictHostKeyChecking=yes"]
    options = t.vars.get("tsq_ssh_options") or {}
    if t.vars.get("tsq_ssh_host_key") or ("known_hosts" in options and options["known_hosts"] is None):
        return ["-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null"]
    return []


def _ssh_args(hops: list[SshTransport], n: int, port_flag: str = "-p") -> list[str]:
    """The options and destination reaching ``hops[n]``: its key, port, host key checks, and the hops before it
    as a nested ``ProxyCommand ... -W %h:%p`` (each with its own key: ``-J`` would use the default one)."""
    t = hops[n]
    v = t.vars
    args = []
    if v.get("ansible_ssh_private_key_file"):
        args += ["-i", str(v["ansible_ssh_private_key_file"])]
    if v.get("ansible_port") and str(v["ansible_port"]) != "22":
        args += [port_flag, str(v["ansible_port"])]
    args += _host_key_args(t)
    if n:
        args += ["-o", shlex.quote("ProxyCommand=" + " ".join(["ssh", *_ssh_args(hops, n - 1)]) + " -W %h:%p")]
    args.append((f"{v['ansible_user']}@" if v.get("ansible_user") else "") + t.host)
    return args


def openssh_command(hops: list[SshTransport], n: int, *, program: str = "ssh", options: tuple = ("-o", "BatchMode=yes"),
                    after: str = "") -> str:
    """The OpenSSH command line that logs in to ``hops[n]`` from the sequencer host as the sequencer does: its user,
    port and key, its host key checked against the same keys, through ``hops[:n]`` each with its own settings. When
    host keys are pinned (tsq_ssh_host_key), the command first writes them to KNOWN_HOSTS. ``after``: what follows
    the destination (a remote command, ``-W host:port``)."""
    lines = [line for t in hops[:n + 1] for line in _known_hosts_lines(t)]
    prefix = f"printf '%s\\n' {' '.join(shlex.quote(line) for line in lines)} > {KNOWN_HOSTS} && " if lines else ""
    args = _ssh_args(hops, n, "-P" if program == "sftp" else "-p")
    if after.startswith("-W"):                     # an option: before the destination
        args = [*args[:-1], after, args[-1]]
        after = ""
    return prefix + " ".join([program, *options, *args]) + (f" {after}" if after else "")


async def diagnose(hops: list[SshTransport], timeout: float = 10) -> list[dict]:
    """The SSH connection to a component tested step by step, on new connections (none of the sequencer's own is
    reused): for each host of the way (its ``tsq_ssh_jump`` hosts first, then the component), whether it is reached
    (a TCP connection from the sequencer host, or a tunnel opened by the previous host), its host key accepted and
    the login with the key; then, on the component, a shell, its remote root (created, writable) and SFTP (what
    ``deploy`` and ``collect`` use). Each step ``{host, address, step, ok, detail, command, fixes, ms}``:
    ``command`` the shell command that does the same check by hand from the sequencer host (OpenSSH, with the
    sequencer's keys), and for a failed one ``fixes``, the usual fixes, most likely first. The steps stop at the first failure (``ok`` false)."""
    import time
    try:
        import asyncssh
    except ImportError:
        return [{"host": hops[-1].component.id, "address": hops[-1].host, "step": "asyncssh", "ok": False, "ms": 0,
                 "detail": "the ssh transport needs asyncssh", "fixes": ["pip install 'testsuit[sequencer]'"]}]
    steps: list[dict] = []
    conns: list = []

    def command(t: SshTransport, step: str) -> str:
        n = hops.index(t)
        port = str(t.vars.get("ansible_port") or 22)
        if step == "reach":
            return (f"nc -zv {t.host} {port}" if n == 0 else
                    openssh_command(hops, n - 1, after=f"-W {t.host}:{port}") + " </dev/null")
        if step in ("host key", "login"):
            return openssh_command(hops, n, options=("-v", "-o", "BatchMode=yes"), after="true")
        if step == "shell":
            return openssh_command(hops, n, after="'id -un; uname -sr'")
        if step == "remote root":
            return openssh_command(hops, n, after=shlex.quote(f'd={folder}; mkdir -p "$d" && test -w "$d" && echo "$d"'))
        if step == "sftp":
            command = openssh_command(hops, n, program="sftp", options=("-b", "-"))
            head, _, tail = command.rpartition("sftp -b -")
            return f"{head}echo pwd | sftp -b -{tail}"
        return ""

    def add(t: SshTransport, step: str, ok: bool, detail: str, started: float, fixes: list[str] | None = None) -> bool:
        steps.append({"host": t.component.id, "address": t.host, "step": step, "ok": ok, "detail": detail,
                      "command": command(t, step), "fixes": fixes or [],
                      "ms": round((time.monotonic() - started) * 1000)})
        return ok

    def why(e: BaseException) -> str:
        if isinstance(e, (asyncio.TimeoutError, TimeoutError)):
            return f"no answer within {timeout:g} s"
        return str(e) or type(e).__name__

    def key_source(t: SshTransport) -> str:
        if t.vars.get("tsq_ssh_host_key"):
            return "tsq_ssh_host_key"
        options = t.vars.get("tsq_ssh_options") or {}
        if "known_hosts" in options:
            return "" if options["known_hosts"] is None else "tsq_ssh_options"
        return "known_hosts"

    root = hops[-1]._root
    folder = ('"$HOME"' + shlex.quote(root[1:]) if root.startswith("~") else shlex.quote(root))
    try:
        previous = None
        for n, t in enumerate(hops):
            options = t._options(asyncssh)
            options["connect_timeout"] = min(float(options.get("connect_timeout") or timeout), timeout)
            port = int(options.get("port", 22))
            user = str(options.get("username") or "") or "<user>"
            keys = options.get("client_keys")
            key = str(keys[0]) if keys else "~/.ssh/id_ed25519"
            jump = f" -J {','.join(h.host for h in hops[:n])}" if n else ""
            via = hops[n - 1].component.id if n else ""
            started = time.monotonic()
            try:                                        # reached: a TCP connection, or a tunnel through the previous
                if previous is None:
                    _, writer = await asyncio.wait_for(asyncio.open_connection(t.host, port), timeout)
                else:
                    _, writer = await asyncio.wait_for(previous.open_connection(t.host, port), timeout)
                writer.close()
                add(t, "reach", True, (f"{t.host}:{port} answers" if previous is None else
                                       f"{via} opened a tunnel to {t.host}:{port}"), started)
            except Exception as e:
                if previous is None:
                    add(t, "reach", False, f"{t.host}:{port}: {why(e)}", started, [
                        f"Check the address (ansible_host: {t.host}) and the port (ansible_port: {port}) in the inventory.",
                        f"Start sshd on {t.component.id}: sudo systemctl enable --now ssh (sshd on RHEL/Fedora).",
                        f"Open port {port} in its firewall: sudo ufw allow {port}/tcp, or sudo firewall-cmd --add-service=ssh --permanent && sudo firewall-cmd --reload.",
                        f"Test from the sequencer host: nc -zv {t.host} {port}. In a container, check its network can reach the lab.",
                        f"If {t.component.id} is only reachable through another host, set its tsq_ssh_jump to that host."])
                else:
                    forwarding = [
                        f"Allow TCP forwarding on {via}: in /etc/ssh/sshd_config, AllowTcpForwarding yes (and no "
                        f"'DisableForwarding yes', nor a Match block turning it off for the user), then sudo systemctl "
                        f"reload ssh. Check: sudo sshd -T | grep -i forwarding."]
                    target = [
                        f"Start sshd on {t.component.id}: sudo systemctl enable --now ssh (after a reset from scratch, "
                        f"the image may have SSH off: on Raspberry Pi OS, an empty file named ssh on the boot partition "
                        f"turns it on).",
                        f"Check {via} reaches {t.host}:{port}: on {via}, nc -zv {t.host} {port}. 'Connection refused': "
                        f"nothing listens there (sshd off, or another port: set ansible_port); a timeout: a firewall "
                        f"or a wrong address.",
                        f"Check the address of {t.component.id} (ansible_host: {t.host}) is the one {via} reaches it "
                        f"by: a name is resolved by {via}, not by the sequencer.",
                        f"Open port {port} in the firewall of {t.component.id} for {via}: sudo ufw allow from <address of "
                        f"{via}> to any port {port} proto tcp."]
                    code = getattr(e, "code", None)
                    if code == asyncssh.OPEN_ADMINISTRATIVELY_PROHIBITED:
                        detail, fixes = (f"{via} refuses to open tunnels (administratively prohibited: TCP forwarding "
                                         f"off on {via}): {why(e)}"), forwarding + target[1:2]
                    elif code == asyncssh.OPEN_CONNECT_FAILED:
                        detail, fixes = (f"{via} accepts tunnels, but its own connection to {t.host}:{port} failed: "
                                         f"{why(e)}"), target + forwarding
                    else:
                        detail, fixes = f"through {via}: {why(e)}", forwarding + target
                    add(t, "reach", False, detail, started, fixes + [
                        "Running this step's command by hand says 'Host key verification failed'? Then it is the "
                        f"by-hand ssh that does not trust {via}'s key, not this step's failure: run the command as "
                        f"shown, whole (it writes the pinned keys to {KNOWN_HOSTS} first), or add {via}'s key to your "
                        f"~/.ssh/known_hosts (ssh-keyscan -p <port> {hops[n - 1].host}, compared with its "
                        f"/etc/ssh/ssh_host_ed25519_key.pub)."])
                return steps
            started = time.monotonic()
            try:
                conn = await asyncio.wait_for(asyncssh.connect(t.host, tunnel=previous, **options), timeout + 5)
            except asyncssh.HostKeyNotVerifiable as e:
                add(t, "host key", False, why(e), started, [
                    f"Pin its key in the inventory: tsq_ssh_host_key with the line of /etc/ssh/ssh_host_ed25519_key.pub "
                    f"on {t.component.id} (cat it there).",
                    f"Or copy it from a machine that already logs in to it: ssh-keygen -F {t.host} "
                    f"(-F '[{t.host}]:{port}' for port {port}), the part from ssh-ed25519 on.",
                    f"If {t.component.id} was reinstalled, its key changed: update tsq_ssh_host_key (or remove the "
                    f"old line: ssh-keygen -R {t.host}) after checking it is really the expected machine. To keep it "
                    f"across resets, put fixed host keys in its image (/etc/ssh/ssh_host_*_key*, or cloud-init ssh_keys).",
                    "If its key changes at every reset and it is only reachable through a jump host whose key is "
                    "pinned, tsq_ssh_options: {known_hosts: null} on it alone skips the check (shown as not checked "
                    "here)."])
                return steps
            except asyncssh.PermissionDenied as e:
                add(t, "host key", True, (f"accepted ({key_source(t)})" if key_source(t) else "not checked: known_hosts is null in tsq_ssh_options"), started)
                add(t, "login", False, f"{user}@{t.host}: {why(e)}", started, [
                    f"Authorize the sequencer's key for {user} on {t.component.id}: ssh-copy-id -i {key}.pub{jump} "
                    f"-p {port} {user}@{t.host}, or append {key}.pub to ~{user}/.ssh/authorized_keys there.",
                    f"Check ansible_user ({user}) and ansible_ssh_private_key_file ({key}) in the inventory, and that "
                    f"the key file is readable by the user running tsqd (in a container: mounted).",
                    f"On {t.component.id}, fix the permissions sshd requires: chmod 700 ~{user}/.ssh && chmod 600 "
                    f"~{user}/.ssh/authorized_keys, owned by {user}.",
                    f"Check sshd accepts keys: PubkeyAuthentication yes, and the key type (ssh-rsa keys are refused "
                    f"by recent OpenSSH: use ed25519). Its log tells why: sudo journalctl -u ssh -n 50."])
                return steps
            except Exception as e:
                add(t, "login", False, why(e), started, [
                    t._why(e, options),
                    f"Try by hand from the sequencer host: ssh -v -i {key}{jump} -p {port} {user}@{t.host}, and read "
                    f"sshd's log on {t.component.id}: sudo journalctl -u ssh -n 50."])
                return steps
            conns.append(conn)
            add(t, "host key", True, (f"accepted ({key_source(t)})" if key_source(t) else "not checked: known_hosts is null in tsq_ssh_options"), started)
            add(t, "login", True, f"logged in as {conn.get_extra_info('username') or user}", started)
            previous = conn
        target, conn = hops[-1], conns[-1]
        started = time.monotonic()
        try:
            result = await asyncio.wait_for(conn.run("id -un; uname -sr", check=False), timeout)
            failed = result.exit_status
            detail = f"exit status {failed}: {str(result.stderr or result.stdout).strip()}" if failed else \
                " · ".join(line for line in str(result.stdout).splitlines()[:2])
        except Exception as e:
            failed, detail = True, why(e)
        if failed:
            add(target, "shell", False, detail, started, [
                f"Check the login shell of the user (getent passwd <user> on {target.component.id}): not "
                f"/usr/sbin/nologin or /bin/false.",
                "Check sshd_config does not restrict the user (ForceCommand, a Match block, ChrootDirectory).",
                "Check the user's profile (~/.profile, ~/.bashrc) runs no interactive command and prints nothing on error."])
            return steps
        add(target, "shell", True, detail, started)
        started = time.monotonic()
        try:
            result = await asyncio.wait_for(conn.run(f'd={folder}; mkdir -p "$d" && test -w "$d" && echo "$d"', check=False), timeout)
            failed, detail = result.exit_status, str(result.stderr or result.stdout).strip()
        except Exception as e:
            failed, detail = True, why(e)
        if failed:
            add(target, "remote root", False, f"{root}: {detail or 'not writable'}", started, [
                f"Create it for the login user on {target.component.id}: sudo mkdir -p {root} && sudo chown <user> {root}.",
                "Or set tsq_remote_root to a folder the user can write (under ~, such as ~/tsq).",
                "Check the disk is not full or read-only: df -h, mount."])
            return steps
        add(target, "remote root", True, f"{detail} is writable", started)
        started = time.monotonic()
        try:
            async with conn.start_sftp_client():
                pass
            add(target, "sftp", True, "SFTP answers: deploy and collect can transfer files", started)
        except Exception as e:
            add(target, "sftp", False, why(e), started, [
                f"Enable the SFTP subsystem of sshd on {target.component.id}: in /etc/ssh/sshd_config, "
                f"Subsystem sftp /usr/lib/openssh/sftp-server (or internal-sftp), then sudo systemctl reload ssh.",
                "On a minimal image, install the SFTP server: sudo apt install openssh-sftp-server (Debian, Ubuntu).",
                "Check sshd_config does not force a command for the user (ForceCommand), which blocks SFTP."])
        return steps
    finally:
        for c in reversed(conns):
            c.close()
