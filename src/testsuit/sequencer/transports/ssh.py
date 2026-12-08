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
written to the step's pid file on the component. A host without ``setsid -w`` (BusyBox, embedded images) runs them
as they are, its pid file then holding ``t<pid>``: the process and its descendants are signalled together.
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
    key line (``ssh-ed25519 AAAA... [comment]``), a ``SHA256:`` fingerprint, or ``file:<absolute path>`` of a public
    key file (one key per line, ``#`` comments; the output of ``dropbearkey -y`` as is), read each time. Empty when none is given.
    Syntax only, without asyncssh: the inventory checks it at load time."""
    if value is None or value == "" or value == []:
        return []
    entries = []
    for entry in value if isinstance(value, list) else [value]:
        entries.extend(_host_key_file(entry) if isinstance(entry, str) and entry.strip().startswith("file:") else [entry])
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
            if len(parts) == 1 and entry.startswith(("/", "~", "./")):
                raise SequencerError(f"tsq_ssh_host_key: '{entry}' is a file path: give the key text itself, the "
                                     f"'ssh-rsa AAAA...' line the server's public key file holds (on Dropbear: "
                                     f"'dropbearkey -y -f <host key file>' prints it), or 'file:{entry}' for a "
                                     f"public key file the sequencer host reads")
            if len(parts) >= 3 and re.fullmatch(r"(ssh-|ecdsa-|sk-)[a-z0-9@.\-]+", parts[1]):
                raise SequencerError(f"tsq_ssh_host_key: '{entry[:40]}...' starts with a host name or marker, as in "
                                     f"known_hosts: give the key alone, from '{parts[1]}'")
            if len(parts) < 2 or not re.fullmatch(r"(ssh-|ecdsa-|sk-)[a-z0-9@.\-]+", parts[0]):
                raise SequencerError(f"tsq_ssh_host_key: '{entry[:40]}' is neither a public key ('ssh-ed25519 "
                                     f"AAAA...', as in the server's /etc/ssh/ssh_host_*_key.pub, or 'dropbearkey -y "
                                     f"-f <host key file>' on Dropbear) nor a 'SHA256:' fingerprint (as 'ssh-keygen -lf' prints it)")
            try:
                base64.b64decode(parts[1], validate=True)
            except ValueError:
                raise SequencerError(f"tsq_ssh_host_key: the key data of '{entry[:40]}' is not base64") from None
        out.append(entry)
    return out


def _host_key_file(entry: str) -> list[str]:
    """The keys a ``file:<path>`` entry of tsq_ssh_host_key names: the lines of a public key file."""
    path = entry.strip()[len("file:"):].strip()
    full = os.path.expanduser(path)
    if not os.path.isabs(full):
        raise SequencerError(f"tsq_ssh_host_key: '{entry}': give an absolute path (file:/run/secrets/host_key.pub)")
    try:
        with open(full, "rb") as f:
            data = f.read(65536)
    except OSError as e:
        raise SequencerError(f"tsq_ssh_host_key: '{entry}': cannot read it on the sequencer host: "
                             f"{e.strerror or e}") from None
    private = (f"tsq_ssh_host_key: '{entry}' holds a private key: give its public key file instead, made on the "
               f"server or from it ('dropbearkey -y -f <file> > <file>.pub' on Dropbear, "
               f"'ssh-keygen -y -f <file> > <file>.pub' on OpenSSH)")
    try:
        text = data.decode()
    except UnicodeDecodeError:
        raise SequencerError(private) from None             # a binary key: Dropbear's own format
    if "PRIVATE KEY" in text:
        raise SequencerError(private)
    lines = [line.strip() for line in text.splitlines() if line.strip() and not line.strip().startswith("#")
             and not line.strip().startswith(("Public key portion is:", "Fingerprint:"))]   # dropbearkey -y as is
    if not lines:
        raise SequencerError(f"tsq_ssh_host_key: '{entry}' holds no key")
    for line in lines:
        if line.startswith("file:"):
            raise SequencerError(f"tsq_ssh_host_key: '{entry}': a key file cannot name another one")
    return lines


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


SCP_HINT = (" (no SFTP server there, so scp was used: it needs the scp command on that host, as Dropbear images "
            "have; else install an SFTP server, or set tsq_file_transfer)")


class SshTransport(Transport):

    name = "ssh"

    def __init__(self, component, remote_root: str | None = None) -> None:
        super().__init__(component, remote_root)
        self._conn = None
        self._lock = asyncio.Lock()
        self._home: str | None = None
        self._scp: bool | None = None           # deploy and collect with scp (no SFTP server there), once known
        self._setsid: bool | None = None        # the host has setsid -w (process groups), once known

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
            if await self.has_setsid():                 # its own process group, killed as a whole
                wrapped = (f"mkdir -p {shlex.quote(folder)} && exec setsid -w sh -c 'echo $$ > \"$0\"; exec {shell} -c \"$1\"' "
                           f"{shlex.quote(pidfile)} {shlex.quote(script)}")
            else:                                       # no setsid -w: its pid, its tree killed by parent (SIGNAL_SH)
                wrapped = (f"mkdir -p {shlex.quote(folder)} && exec sh -c 'echo t$$ > \"$0\"; exec {shell} -c \"$1\"' "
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

    async def has_setsid(self) -> bool:
        """Whether the host has ``setsid -w`` (util-linux): commands then run in their own process group. BusyBox's
        setsid has no -w, and embedded images may have none: their commands are then killed by process tree
        (SIGNAL_SH). Asked once."""
        if self._setsid is None:
            result = await self.shell("setsid -w true", timeout=20)
            if not result.completed and result.error and "timeout" not in result.error:
                raise SequencerError(f"ssh to {self.host}: {result.error}")
            self._setsid = bool(result.completed and result.exit_status == 0)
        return self._setsid

    async def use_scp(self) -> bool:
        """Whether its files go with scp rather than SFTP: ``tsq_file_transfer`` (``sftp``, ``scp``, or ``auto``, the
        default: SFTP, else scp when the host has no SFTP server, as Dropbear without one), tried once."""
        mode = str(self.vars.get("tsq_file_transfer") or "auto").lower()
        if mode not in ("auto", "sftp", "scp"):
            raise SequencerError(f"{self.component.id}: tsq_file_transfer '{mode}' is not auto, sftp or scp")
        if mode != "auto":
            return mode == "scp"
        if self._scp is None:
            conn = await self.connection()
            try:
                async with conn.start_sftp_client():
                    pass
                self._scp = False
            except Exception:                           # no SFTP subsystem there
                self._scp = True
        return self._scp

    async def put(self, local: Path, remote: str) -> None:
        scp = await self.use_scp()                  # first: a refused SFTP can end the connection on some servers
        conn = await self.connection()
        remote = await self._expand(remote)
        result = await self.shell(f"rm -rf {shlex.quote(remote)} && mkdir -p {shlex.quote(remote)}")
        if not result.completed or result.exit_status:
            raise SequencerError(f"cannot prepare {remote} on {self.host}: {result.error or result.output}")
        if scp:                                     # what the folder holds, into the remote one (just emptied)
            import asyncssh                         # never the folder itself: scp puts it inside the remote folder
            entries = sorted(local.iterdir()) if local.is_dir() else []      # whenever that one exists (input/input)
            if entries:
                try:
                    await asyncssh.scp([str(e) for e in entries], (conn, remote), recurse=True, preserve=True)
                except (OSError, asyncssh.Error) as e:
                    raise SequencerError(f"scp to {self.host}: {e}{SCP_HINT}") from e
            return
        async with conn.start_sftp_client() as sftp:
            for path in sorted(local.rglob("*")):
                target = posixpath.join(remote, path.relative_to(local).as_posix())
                if path.is_dir():
                    await sftp.makedirs(target, exist_ok=True)
                else:
                    await sftp.put(str(path), target, preserve=True)

    async def get(self, remote: str, local: Path, progress: Callable[[int, int], None] | None = None) -> int:
        scp = await self.use_scp()
        conn = await self.connection()
        remote = await self._expand(remote)
        if scp:
            return await self._scp_get(conn, remote, local, progress)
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

    async def _scp_get(self, conn, remote: str, local: Path, progress: Callable[[int, int], None] | None) -> int:
        """get() with scp: the folder's size first (``wc -c``, in any busybox), for the progress; copied into a
        temporary folder beside the local one (scp brings the folder itself), then its contents moved in."""
        import asyncssh
        import shutil
        import tempfile
        q = shlex.quote(remote)
        result = await self.shell(f"[ -d {q} ] || exit 3; find {q} -type f -exec wc -c {{}} + 2>/dev/null; true")
        if result.exit_status == 3:
            return 0
        if not result.completed or result.exit_status:
            raise SequencerError(f"cannot list {remote} on {self.host}: {result.error or result.output}")
        lines = [line.split(None, 1) for line in result.output.splitlines() if line.strip()]
        total = sum(int(size) for size, *name in lines if size.isdigit() and name and name[0] != "total")
        local.mkdir(parents=True, exist_ok=True)
        if progress:
            progress(0, total)
        copied: dict[str, int] = {}

        def told(src, _dst, done, _size):
            copied[str(src)] = done
            progress(min(total, sum(copied.values())), total)
        with tempfile.TemporaryDirectory(dir=local.parent, prefix=".scp-") as tmp:
            try:
                await asyncssh.scp((conn, remote), tmp, recurse=True, preserve=True,
                                   progress_handler=told if progress else None)
            except (OSError, asyncssh.Error) as e:
                raise SequencerError(f"scp from {self.host}: {e}{SCP_HINT}") from e
            brought = Path(tmp) / posixpath.basename(remote.rstrip("/"))
            size = sum(p.stat().st_size for p in brought.rglob("*") if p.is_file())
            for entry in brought.iterdir():
                target = local / entry.name
                if target.is_dir() and entry.is_dir():
                    shutil.copytree(entry, target, dirs_exist_ok=True)
                else:
                    shutil.move(str(entry), str(target))
        if progress:
            progress(size, max(total, size))
        return size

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


def _is_ip(host: str) -> bool:
    import ipaddress
    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return False


def _origin(component, name: str) -> str:
    """Where the inventory gives a host variable: the host itself, its stage group, or above (a group, all.vars)."""
    if name in getattr(component, "_host_tree", {}):
        return "the host"
    if name in getattr(component, "_stage_vars", {}):
        return "its stage group"
    if name in component.vars:
        return "a group or all.vars"
    return "default"


def _address_origin(t: SshTransport, port: int) -> str:
    """The address and port a host is reached at, and where the inventory gives them (the address translated by
    the lab's tsq_hosts table, when it is one of its names)."""
    c = t.component
    alias = getattr(c, "host_alias", "")
    address = (f"{t.host} (ansible_host {alias}, translated by tsq_hosts" if alias else
               f"{t.host} (ansible_host" if "ansible_host" in c.settings else f"{t.host} (its inventory name")
    address += f", from {_origin(c, 'ansible_host')})" if "ansible_host" in c.settings else ")"
    given = "ansible_port" in c.settings
    return f"{address}, port {port} ({'ansible_port, from ' + _origin(c, 'ansible_port') if given else 'default'})"


_KEY_FILES = {"ed25519": "ed25519", "rsa": "rsa", "ecdsa": "ecdsa", "dss": "dss"}


def _key_kind(algorithm: str) -> str:
    """ed25519, rsa, ecdsa or dss: the kind of a key algorithm (ssh-ed25519, rsa-sha2-256, ecdsa-sha2-nistp256...)."""
    algorithm = algorithm.lower()
    return next((k for k in ("ed25519", "ecdsa", "rsa", "dss") if k in algorithm), algorithm)


def _dropbear(banner: str) -> tuple[bool, tuple[int, int] | None]:
    """Whether the SSH server is Dropbear, and its version (2022, 83) when the banner gives it."""
    m = re.search(r"dropbear[_-](\d{4})\.(\d+)", banner, re.IGNORECASE)
    return ("dropbear" in banner.lower(), (int(m.group(1)), int(m.group(2))) if m else None)


def _host_key_help(t: SshTransport, port: int, presented, banner: str, error: str) -> tuple[str, list[str], list[dict]]:
    """A host key not trusted: what it presents, whether the host is unknown or its key changed, how to check the
    key on the machine itself (OpenSSH or Dropbear), how to pin it and keep it across resets."""
    comp = t.component.id
    pinned = pinned_host_keys(t.vars.get("tsq_ssh_host_key"))
    dropbear, _ = _dropbear(banner)
    line = presented.export_public_key().decode().strip() if presented is not None else ""
    kind = _key_kind(presented.get_algorithm()) if presented is not None else "ed25519"
    fingerprint = presented.get_fingerprint("sha256") if presented is not None else ""
    if pinned:
        detail = (f"the key it presents ({kind} {fingerprint}) is not the one pinned in tsq_ssh_host_key: its key "
                  f"changed (a reset, a reinstall), or another machine answers at {t.host}:{port}" if fingerprint
                  else f"its key is not the one pinned in tsq_ssh_host_key: {error}")
    else:
        detail = (f"unknown host: the sequencer has never trusted {comp} (no tsq_ssh_host_key, and the known_hosts of "
                  f"the user running tsqd, in a container usually empty, does not have it)"
                  + (f"; it presents {kind} {fingerprint}" if fingerprint else ""))
    check = (f"dropbearkey -y -f /etc/dropbear/dropbear_{_KEY_FILES.get(kind, kind)}_host_key" if dropbear else
             f"ssh-keygen -lf /etc/ssh/ssh_host_{_KEY_FILES.get(kind, kind)}_key.pub")
    fixes = [
        f"Check the key is really {comp}'s, on {comp} itself (its console, or a session you trust): {check} prints "
        f"its fingerprint" + (f", which must be {fingerprint}" if fingerprint else "") + ".",
        f"Then pin it: in the inventory, on {comp}, tsq_ssh_host_key: the key it presents (copy it below). It must be "
        f"its {kind} key" + (": Dropbear offers the keys of /etc/dropbear only, often RSA alone" if dropbear else "") + ".",
    ]
    if pinned and fingerprint and not any(_key_kind(p.split()[0]) == kind for p in pinned if not p.startswith("SHA256:")) \
            and not any(p.startswith("SHA256:") for p in pinned):
        fixes.insert(0, f"The pinned key is of another type ({', '.join(sorted({_key_kind(p.split()[0]) for p in pinned}))}) "
                        f"than the one {comp} offers ({kind}): pin its {kind} key instead.")
    fixes.append(
        f"To keep it across resets from scratch, put fixed host keys in {comp}'s image: "
        + ("/etc/dropbear/dropbear_*_host_key (Dropbear started with -R makes new ones at each first boot otherwise)."
           if dropbear else "/etc/ssh/ssh_host_*_key* (or cloud-init ssh_keys)."))
    fixes.append(f"If its key must change at every reset, and {comp} is only reachable through a jump host whose key "
                 "is pinned: tsq_ssh_options: {known_hosts: null} on it alone skips this check (shown as not checked).")
    copy = ([{"label": "the key it presents", "text": line},
             {"label": "for the inventory, once checked", "text": f"tsq_ssh_host_key: {line}"}] if line else [])
    return detail, fixes, copy


def _login_help(hops: list[SshTransport], n: int, user: str, key: str, public: str, banner: str,
                error: str) -> tuple[str, list[str], list[dict]]:
    """A key refused: the public key to authorize, a command installing it (through the jump hosts, asking the
    user's password when the server takes one), and the usual causes, Dropbear's included."""
    t = hops[n]
    comp = t.component.id
    dropbear, version = _dropbear(banner)
    server = f"Dropbear {version[0]}.{version[1]}" if dropbear and version else "Dropbear" if dropbear else "sshd"
    detail = f"{user}@{t.host}: {error}: {server} does not accept the key {key}"
    install = ""
    if public:
        script = "umask 077; mkdir -p ~/.ssh && cat >> ~/.ssh/authorized_keys"
        if dropbear:              # root on OpenWrt-like Dropbear builds reads /etc/dropbear/authorized_keys instead
            script = ("umask 077; k=$(cat); mkdir -p ~/.ssh && printf '%s\\n' \"$k\" >> ~/.ssh/authorized_keys; "
                      "if [ \"$(id -u)\" = 0 ] && [ -d /etc/dropbear ]; then "
                      "printf '%s\\n' \"$k\" >> /etc/dropbear/authorized_keys; fi")
        install = f"echo {shlex.quote(public)} | " + openssh_command(hops, n, options=(), after=shlex.quote(script))
    home = "/root" if user == "root" else f"~{user}"
    if dropbear:
        where = (f"{home}/.ssh/authorized_keys" + (" (or /etc/dropbear/authorized_keys on OpenWrt-like images)"
                                                    if user == "root" else ""))
        fixes = [f"Authorize the sequencer's public key (below) for {user} on {comp}: Dropbear reads {where}, one key "
                 f"per line. The host key in /etc/dropbear/ has nothing to do with it: that one proves {comp} to the "
                 f"sequencer, this one proves the sequencer to {comp}.",
                 f"{comp} is reset from scratch? Put the public key in its image, as for its host key, so every reset "
                 f"keeps it: {where} with {home}/.ssh 700 and the file 600, owned by {user} (for example a "
                 f"secret or a file copied at build time).",
                 f"Once, by hand: the command below installs it through the jump hosts; it logs in with {user}'s "
                 f"password, which Dropbear refuses when started with -s (no password logins), -g (none for root) "
                 f"or -w (no root login at all): ps | grep dropbear on {comp} shows its options. Without a password, "
                 f"use {comp}'s console.",
                 f"Dropbear refuses authorized_keys when the home folder, .ssh or the file is writable by others: "
                 f"chmod go-w {home} && chmod 700 {home}/.ssh && chmod 600 {home}/.ssh/authorized_keys on {comp}."]
        if version and version < (2020, 79) and "ed25519" in public:
            fixes.insert(0, f"Dropbear {version[0]}.{version[1]} predates ed25519 keys (2020.79): give the sequencer an "
                            f"RSA key for {comp} (ssh-keygen -t rsa -b 4096), or update Dropbear.")
        fixes.append(f"Dropbear's log tells why: logread | grep -i dropbear, or journalctl -u dropbear, on {comp} "
                     f"(run in the foreground, dropbear -F -E prints it).")
    else:
        fixes = [f"Authorize the sequencer's key for {user} on {comp}: run the command below from the sequencer host "
                 f"(it asks {user}'s password if {comp} accepts passwords), or add its public key (below) to "
                 f"{home}/.ssh/authorized_keys on {comp} by hand."]
        fixes.append(f"On {comp}, sshd requires: chmod 700 {home}/.ssh && chmod 600 {home}/.ssh/authorized_keys, owned "
                     f"by {user}, and the home folder not writable by others.")
        fixes.append(f"Check sshd accepts the key: PubkeyAuthentication yes, its type in PubkeyAcceptedAlgorithms "
                     f"(sudo sshd -T | grep -i pubkey). Its log tells why: sudo journalctl -u ssh -n 50 on {comp}.")
    fixes.append(f"Check ansible_user ({user}) and ansible_ssh_private_key_file ({key}) for {comp} in the inventory: "
                 f"each host can have its own (a jump host's user and key are not used for {comp}).")
    copy = [c for c in ([{"label": "the sequencer's public key", "text": public}] if public else []) +
            ([{"label": f"install it on {comp}", "text": install}] if install else [])]
    return detail, fixes, copy


# the shell step of the connection test: who logs in, the system, and whether commands get their own process group
SHELL_PROBE = ("id -un; uname -sr; if setsid -w true 2>/dev/null; then echo 'setsid -w: yes'; "
               "else echo 'no setsid -w: commands killed by process tree'; fi")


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
        if step == "address":
            return f"grep -n -A6 '^ *{t.component.id}:' <inventory file>"
        if step == "resolve":
            return (f"getent hosts {t.host}" if n == 0 else
                    openssh_command(hops, n - 1, after=shlex.quote(f"getent hosts {t.host}")))
        if step == "key file":
            return f"ssh-keygen -lf {t.vars.get('ansible_ssh_private_key_file')}"
        if step == "reach":
            return (f"nc -zv {t.host} {port}" if n == 0 else
                    openssh_command(hops, n - 1, after=f"-W {t.host}:{port}") + " </dev/null")
        if step in ("host key", "login"):
            return openssh_command(hops, n, options=("-v", "-o", "BatchMode=yes"), after="true")
        if step == "shell":
            return openssh_command(hops, n, after=shlex.quote(SHELL_PROBE))
        if step == "remote root":
            return openssh_command(hops, n, after=shlex.quote(f'd={folder}; mkdir -p "$d" && test -w "$d" && echo "$d"'))
        if step == "sftp":
            mode = str(t.vars.get("tsq_file_transfer") or "auto").lower()
            scp = openssh_command(hops, n, after="'command -v scp'")
            command = openssh_command(hops, n, program="sftp", options=("-b", "-"))
            head, _, tail = command.rpartition("sftp -b -")
            sftp = f"{head}echo pwd | sftp -b -{tail}"
            return scp if mode == "scp" else sftp if mode == "sftp" else f"{sftp} || {scp.rpartition(' && ')[2]}"
        return ""

    def add(t: SshTransport, step: str, ok: bool, detail: str, started: float, fixes: list[str] | None = None,
            copy: list[dict] | None = None) -> bool:
        steps.append({"host": t.component.id, "address": t.host, "step": step, "ok": ok, "detail": detail,
                      "command": command(t, step), "fixes": fixes or [], "copy": copy or [],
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
    publics: dict[int, str] = {}                      # hop -> the public key of its key file
    banners: dict[int, str] = {}                      # hop -> the SSH server's banner (OpenSSH, Dropbear...)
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
            add(t, "address", True, _address_origin(t, port), started)
            if not _is_ip(t.host):                      # the name, resolved where the connection starts from
                started = time.monotonic()
                if previous is None:
                    try:
                        infos = await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo(t.host, port), timeout)
                        add(t, "resolve", True, f"{t.host} is {', '.join(sorted({i[4][0] for i in infos}))} "
                                                f"(on the sequencer host)", started)
                    except Exception as e:
                        add(t, "resolve", False, f"{t.host}: {why(e)} (on the sequencer host)", started, [
                            f"Check the name {t.host}: a typo, or a name only known on the lab network.",
                            "Give the address itself in ansible_host, or name it in the lab's tsq_hosts table "
                            "(all.vars), which the sequencer translates itself.",
                            "In a container, check its DNS (/etc/resolv.conf) or add the name with extra_hosts "
                            "(docker compose)."])
                        return steps
                else:
                    try:
                        result = await asyncio.wait_for(previous.run(f"getent hosts {shlex.quote(t.host)} || "
                                                                     f"nslookup {shlex.quote(t.host)}", check=False), timeout)
                        out = " ".join(str(result.stdout).split())
                        if result.exit_status:
                            add(t, "resolve", False, f"{via} does not know {t.host}: {out or 'not found'}", started, [
                                f"The name {t.host} is resolved by {via}, which does not know it: give the address "
                                f"itself in ansible_host, or add the name to /etc/hosts on {via}.",
                                f"Check {via}'s DNS: cat /etc/resolv.conf there."])
                            return steps
                        add(t, "resolve", True, f"{via} resolves it: {out[:120]}", started)
                    except Exception as e:
                        add(t, "resolve", True, f"not checked on {via} ({why(e)})", started)
            key_files = options.get("client_keys") or []
            if key_files:
                started = time.monotonic()
                path = os.path.expanduser(str(key_files[0]))
                try:
                    private = asyncssh.read_private_key(path)
                    public = private.export_public_key().decode().strip()
                    publics[n] = public
                    add(t, "key file", True, f"{path}: {private.get_algorithm()} "
                                             f"{private.get_fingerprint('sha256')}", started,
                        copy=[{"label": "its public key, as authorized_keys holds it", "text": public}])
                except Exception as e:
                    add(t, "key file", False, f"{path}: {why(e)}", started, [
                        f"Check ansible_ssh_private_key_file ({key_files[0]}): the path is on the sequencer host "
                        f"(in a container: mounted there, for example as a secret).",
                        f"Make it readable by the user running tsqd: ls -l {path}.",
                        "A key protected by a passphrase cannot be used: make a key without one for the "
                        "sequencer (ssh-keygen -t ed25519 -N '' -f <file>).",
                        f"Check it is a private key (begins with -----BEGIN OPENSSH PRIVATE KEY-----), not its .pub."])
                    return steps
            started = time.monotonic()
            try:                                        # reached: a TCP connection, or a tunnel through the previous
                if previous is None:
                    reader, writer = await asyncio.wait_for(asyncio.open_connection(t.host, port), timeout)
                else:
                    reader, writer = await asyncio.wait_for(previous.open_connection(t.host, port), timeout)
                try:                                    # the server's banner: its software and version
                    banner = (await asyncio.wait_for(reader.readline(), 5)).decode(errors="replace").strip()
                except Exception:
                    banner = ""
                writer.close()
                banners[n] = banner
                add(t, "reach", True, (f"{t.host}:{port} answers" if previous is None else
                                       f"{via} opened a tunnel to {t.host}:{port}")
                    + (f": {banner}" if banner else ": no SSH banner"), started)
                if banner and not banner.startswith("SSH-"):
                    add(t, "banner", False, f"{t.host}:{port} is not an SSH server: {banner[:80]}", started, [
                        f"Check the port (ansible_port: {port}): another service answers there."])
                    return steps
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
                    probe = (f"if command -v nc >/dev/null 2>&1; then nc -z -w 5 {shlex.quote(t.host)} {port}; "
                             f"else timeout 5 bash -c 'exec 3<>/dev/tcp/{t.host}/{port}'; fi 2>&1 && echo open")
                    try:
                        checked = await asyncio.wait_for(previous.run(probe, check=False), timeout + 5)
                        from_via = (not checked.exit_status and "open" in str(checked.stdout),
                                    " ".join(str(checked.stdout).split())[:160])
                    except Exception as e2:
                        from_via = (None, why(e2))
                    if from_via[0]:
                        detail = (f"{via} did not open the tunnel ({why(e)}), though {via} itself reaches "
                                  f"{t.host}:{port} (checked there): its sshd refuses this tunnel")
                        fixes = forwarding + [f"Check sshd_config on {via} for PermitOpen, or a Match block for "
                                              f"the user; and the key's options in its authorized_keys "
                                              f"(no-port-forwarding, permitopen=...)."] + target
                    elif from_via[0] is False:
                        detail += f". {via} itself cannot reach {t.host}:{port} either (checked there: {from_via[1] or 'refused'})"
                        fixes = target + forwarding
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
                presented = None
                try:                                    # the key it presents, to compare with the pinned ones
                    presented = await asyncio.wait_for(asyncssh.get_server_host_key(t.host, port, tunnel=previous), timeout)
                except Exception:
                    pass
                detail, fixes, copy = _host_key_help(t, port, presented, banners.get(n, ""), why(e))
                add(t, "host key", False, detail, started, fixes, copy)
                return steps
            except asyncssh.PermissionDenied as e:
                add(t, "host key", True, (f"accepted ({key_source(t)})" if key_source(t) else "not checked: known_hosts is null in tsq_ssh_options"), started)
                detail, fixes, copy = _login_help(hops, n, user, key, publics.get(n, ""), banners.get(n, ""), why(e))
                add(t, "login", False, detail, started, fixes, copy)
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
            result = await asyncio.wait_for(conn.run(SHELL_PROBE, check=False), timeout)
            failed = result.exit_status
            detail = f"exit status {failed}: {str(result.stderr or result.stdout).strip()}" if failed else \
                " · ".join(line for line in str(result.stdout).splitlines()[:3])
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
        mode = str(target.vars.get("tsq_file_transfer") or "auto").lower()
        sftp_error = ""
        if mode != "scp":
            try:
                async with conn.start_sftp_client():
                    pass
                add(target, "sftp", True, "SFTP answers: deploy and collect transfer files with it", started)
                return steps
            except Exception as e:
                sftp_error = why(e) or "no SFTP server"
        sftp_fixes = [
            f"Enable the SFTP subsystem of sshd on {target.component.id}: in /etc/ssh/sshd_config, "
            f"Subsystem sftp /usr/lib/openssh/sftp-server (or internal-sftp), then sudo systemctl reload ssh.",
            "On a minimal image, install the SFTP server: sudo apt install openssh-sftp-server (Debian, Ubuntu), "
            "opkg install openssh-sftp-server (OpenWrt, Yocto); Dropbear uses it once installed.",
            "Check sshd_config does not force a command for the user (ForceCommand), which blocks SFTP."]
        if mode == "sftp":
            add(target, "sftp", False, sftp_error, started, sftp_fixes + [
                "Or let deploy and collect use scp when SFTP is missing: tsq_file_transfer: auto (the default)."])
            return steps
        try:                                            # the scp fallback: the scp command there (scp -t, scp -f)
            result = await asyncio.wait_for(conn.run("command -v scp", check=False), timeout)
            found = not result.exit_status and str(result.stdout).strip()
        except Exception:
            found = ""
        why_scp = "tsq_file_transfer: scp" if mode == "scp" else f"no SFTP ({sftp_error})"
        if found:
            add(target, "sftp", True, f"{why_scp}: deploy and collect use scp ({found})", started)
        else:
            add(target, "sftp", False, f"{why_scp}, and no scp command either", started, [
                f"Deploy and collect need SFTP or scp on {target.component.id}. On Dropbear, scp is often a link to "
                f"dropbearmulti: ln -s $(command -v dropbearmulti) /usr/bin/scp, if the image allows it.",
                *sftp_fixes[:2]])
        return steps
    finally:
        for c in reversed(conns):
            c.close()
