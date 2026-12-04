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

"""``testsuit``: start the testsuit app (one web UI on one port, the modes of testsuit.toml behind it),
``testsuit status``, ``testsuit stop``.

Launched again while it runs (a second click on the shortcut), it opens the browser on the running app
instead of failing on its port. ``--background`` (what the portable ``testsuit.cmd`` does when started with no
argument, from its shortcut) starts the server as a process of its own, with no console window, waits for it to
answer (showing how its start goes: StartupProgress, ProgressView), opens the browser and returns: ``testsuit stop`` or the Stop button of the Configuration tab stop it. What each launch did is in ``testsuit.log``, in the user's testsuit
configuration folder: read it when a launch from a shortcut, which shows no console, seems to do nothing.
"""
from __future__ import annotations

import argparse
import os
import sys
import threading
import time
from pathlib import Path

LOADED = time.monotonic()   # imported before the heavy imports: the launch times count from here


# ── the launch log ───────────────────────────────────────────────────────

def log_file() -> Path:
    from testsuit.app.config import user_config_dir
    return user_config_dir() / "testsuit.log"


def log(message: str) -> None:
    """Best effort: a line in log_file() (cut to its last half beyond 256 kB)."""
    import datetime
    path = log_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_file() and path.stat().st_size > 256_000:
            text = path.read_text(encoding="utf-8", errors="replace")
            path.write_text(text[len(text) // 2:], encoding="utf-8")
        with path.open("a", encoding="utf-8") as f:
            f.write(f"{datetime.datetime.now().isoformat(timespec='seconds')} [{os.getpid()}] {message}\n")
    except OSError:
        pass


def say(message: str, error: bool = False) -> None:
    """Print a line for the user, and log it: a process launched without a console (a shortcut) may have no
    stdout at all, or one that cannot take the text, and must go on all the same."""
    log(message)
    stream = sys.stderr if error else sys.stdout
    try:
        if stream is not None:
            print(message, file=stream, flush=True)
    except (OSError, ValueError, UnicodeError):
        pass


def open_browser(url: str) -> bool:
    """Open the url in the user's browser (testsuit.misc.browser). Logged; when no browser opens, says to
    open the url by hand. Never raises."""
    from testsuit.misc.browser import open_url
    try:
        opened, notes = open_url(url)
    except Exception as e:  # never: open_url catches what it runs; the log says so all the same
        opened, notes = False, [repr(e)]
    for note in notes:
        log(f"browser on {url}: {note}")
    if opened:
        log(f"browser opened on {url}")
    else:
        say(f"no browser could be opened here: open {url} in yours")
    return opened


def running_app(url: str) -> dict | None:
    """The /app/info of a testsuit app answering at url (None: none there)."""
    import requests
    try:
        info = requests.get(f"{url}/app/info", timeout=2).json()
    except (requests.RequestException, ValueError):
        return None
    return info if isinstance(info, dict) and info.get("app") == "testsuit" else None


# ── testsuit (start) ─────────────────────────────────────────────────────

BACKGROUND_WAIT = 180.0     # a first start in a new folder can be long (the imports scanned by an antivirus)
SLOW_START = 20.0           # seconds beyond which the launch says why a first start is slow
PROGRESS_ENV = "TESTSUIT_STARTUP_PROGRESS"


def startup_file() -> Path:
    """How many Python modules the server had loaded once it answered, at its last start (per set of modes): what the
    progress bar of the next --background launch counts towards."""
    from testsuit.app.config import user_config_dir
    return user_config_dir() / "testsuit-startup.txt"


# the count of the portable edition's build (installer/portable/build.sh starts the app once): the bar of a very first start
SHIPPED_STARTUP = Path(__file__).with_name("startup-modules.txt")


def expected_modules(modes: list[str]) -> int | None:
    """The count of modules of the last start with these modes, else the one measured by the build (when it has one)."""
    for path in (startup_file(), SHIPPED_STARTUP):
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                key, _, count = line.partition(" ")
                if key == ",".join(modes) and count.strip().isdigit():
                    return int(count)
        except OSError:
            pass
    return None


def first_start() -> bool:
    """Whether the server's modules were never loaded from this folder (no compiled .pyc of them yet: a new folder, or
    the app zip unzipped over it): the start that may take a minute."""
    import importlib.util
    for name in ("fastapi", "testsuit.app.server"):
        try:
            origin = importlib.util.find_spec(name).origin
            if origin and origin.endswith(".py") and not Path(importlib.util.cache_from_source(origin)).is_file():
                return True
        except (ImportError, AttributeError, ValueError, NotImplementedError):
            pass
    return False


class StartupProgress:
    """The server started by --background, while it starts: what it is doing and how many Python modules it has
    loaded so far (len(sys.modules), and the last one), one line rewritten every 0.25 s in the file of
    $TESTSUIT_STARTUP_PROGRESS, for the launch waiting on it to show. Loading the modules is most of a start: a first
    one in a new folder may take a minute, Python compiling them and an antivirus scanning each file it reads."""

    def __init__(self, path: str):
        self.path = Path(path)
        self.phase = "reading the configuration"
        self.done = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()

    def set(self, phase: str) -> None:
        self.phase = phase

    def finish(self, modes: list[str]) -> None:
        """Listening: the last line, and the count of modules kept for the next start."""
        self.done.set()
        count = len(sys.modules)
        self._write(f"{count}\t\tready")
        try:
            path = startup_file()
            path.parent.mkdir(parents=True, exist_ok=True)
            lines = [line for line in (path.read_text(encoding="utf-8").splitlines() if path.is_file() else [])
                     if line.partition(" ")[0] != ",".join(modes)]
            path.write_text("\n".join(lines + [f"{','.join(modes)} {count}"]) + "\n", encoding="utf-8")
        except OSError:
            pass

    def _write(self, line: str) -> None:
        try:
            self.path.write_text(line + "\n", encoding="utf-8")
        except OSError:
            pass

    def _run(self) -> None:
        while not self.done.wait(0.25):
            try:
                last = next(reversed(sys.modules)).split(".")[0]
            except (RuntimeError, StopIteration):    # changed by the import going on meanwhile: the next time
                continue
            if not self.done.is_set():
                self._write(f"{len(sys.modules)}\t{last}\t{self.phase}")


class ProgressView:
    """What --background prints while the server starts, from its StartupProgress file. In a console: one line
    redrawn (the time so far, a bar when the count of modules of the last start is known, what it is doing, the
    modules loaded and the last one); elsewhere (a log, a CI runner): a line at each new phase."""

    WIDTH = 79

    def __init__(self, path: Path, expected: int | None):
        self.path, self.expected = path, expected
        self.started = time.monotonic()
        self.phase = None
        self.drawn = 0
        try:
            self.tty = sys.stdout is not None and sys.stdout.isatty()
        except (OSError, ValueError):
            self.tty = False

    def read(self) -> tuple[int, str, str]:
        try:
            count, last, phase = self.path.read_text(encoding="utf-8").strip("\n").split("\t")
            return int(count), last, phase
        except (OSError, ValueError):     # not written yet, or caught while being written
            return 0, "", self.phase or "starting Python"

    def line(self, count: int, last: str, phase: str) -> str:
        text = f"  {time.monotonic() - self.started:3.0f} s  "
        if self.expected and count:
            done = min(count / self.expected, 0.99)
            text += f"[{'#' * round(12 * done):-<12}] {100 * done:2.0f}%  "
        text += phase
        if count:
            text += f" ({count} modules" + (f", {last})" if last else ")")
        return text[:self.WIDTH]

    def show(self) -> None:
        count, last, phase = self.read()
        if self.tty:
            text = self.line(count, last, phase)
            self._print("\r" + text.ljust(self.drawn), end="")
            self.drawn = len(text)
        elif phase != self.phase:
            self._print(f"  {phase} (+{time.monotonic() - self.started:.0f} s)")
        self.phase = phase

    def end(self) -> float:
        """The line closed; the seconds the start took."""
        if self.tty and self.drawn:
            self._print("\r" + " " * self.drawn + "\r", end="")
        return time.monotonic() - self.started

    @staticmethod
    def _print(text: str, end: str = "\n") -> None:
        try:
            print(text, end=end, flush=True)
        except (OSError, ValueError, UnicodeError, AttributeError):
            pass


def console_file() -> Path:
    """What the server started by --background prints (it has no console): uvicorn's errors, a traceback."""
    from testsuit.app.config import user_config_dir
    return user_config_dir() / "testsuit-console.log"


def start_background(args) -> int:
    """The server started in a process of its own, without a console (Windows: no window; elsewhere: its own
    session), testsuit returning once it answers, after opening the browser. When one runs already, as start():
    the browser opens on it."""
    import subprocess
    from testsuit.app.config import ConfigError, load_config

    try:
        config = load_config(args.config)
    except ConfigError as e:
        say(f"testsuit: {e}", error=True)
        return 2
    if args.listen:
        config.ui.listen = args.listen
    url = config.local_url
    if running_app(url) is not None:
        return start(args)
    command = [sys.executable, "-m", "testsuit.app", "start", "--no-browser"]
    if config.file:
        command += ["--config", str(Path(config.file).resolve())]
    if args.listen:
        command += ["--listen", args.listen]
    if args.folder is not None:
        command += ["--folder", str(Path(args.folder).expanduser().resolve())]
    kwargs: dict = {}
    if os.name == "nt":
        # a console of its own that is never shown (its children, console programs, share it: no window pops up
        # either), and out of the group of the console that launched it (closing that window does not stop it)
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    else:
        kwargs["start_new_session"] = True
    out = console_file()
    progress = out.with_name("testsuit-starting.txt")
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        progress.unlink(missing_ok=True)
        with out.open("w", encoding="utf-8") as f:
            proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT,
                                    env={**os.environ, PROGRESS_ENV: str(progress)}, **kwargs)
    except OSError as e:
        say(f"testsuit: cannot start the server in the background: {e}", error=True)
        return 2
    first = first_start()
    log(f"started in the background: pid {proc.pid}, its output in {out}{', a first start' if first else ''}")
    say(f"testsuit is starting in the background (pid {proc.pid})…")
    if first:
        say("This is its first start from this folder: it may take a minute or so, which is expected (Python compiles "
            "its modules once, and an antivirus scans each file it reads). The next starts are much quicker.")
    view = ProgressView(progress, expected_modules(config.modes))
    deadline = time.monotonic() + BACKGROUND_WAIT
    while running_app(url) is None:
        view.show()
        code = proc.poll()
        if code is not None and running_app(url) is None:   # (not another launch that won the port meanwhile)
            view.end()
            try:
                text = out.read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                text = ""
            if text:
                say(text, error=True)
            say(f"testsuit: the server ended at its start (exit code {code}); its output: {out}", error=True)
            return code or 1
        if time.monotonic() > deadline:
            view.end()
            say(f"testsuit: the server (pid {proc.pid}) does not answer at {url} after {BACKGROUND_WAIT:.0f} s: "
                f"see {log_file()} and {out}", error=True)
            return 1
        time.sleep(0.3)
    took = view.end()
    log(f"answered after {took:.1f} s")
    if took > SLOW_START and not first:
        say(f"testsuit took {took:.0f} s to start: Windows may have been scanning its files again (an antivirus "
            f"update, a cold disk cache)")
    say(f"testsuit ({', '.join(config.modes)}) runs in the background: {url}/ui/  "
        f"('testsuit stop', or Stop testsuit on the Configuration tab, to stop it)")
    if config.ui.browser and not args.no_browser:
        open_browser(f"{url}/ui/")
    return 0


def start(args) -> int:
    from testsuit.app.config import ConfigError, load_config, user_config_dir

    def step(what: str) -> None:
        log(f"{what} (+{time.monotonic() - LOADED:.1f} s)")

    # started by --background: what it is doing, for the launch waiting on it (not passed on to tsqd)
    progress = StartupProgress(os.environ.pop(PROGRESS_ENV)) if os.environ.get(PROGRESS_ENV) else None

    def phase(what: str) -> None:
        if progress is not None:
            progress.set(what)

    try:
        config = load_config(args.config)
    except ConfigError as e:
        say(f"testsuit: {e}", error=True)
        return 2
    if args.listen:
        config.ui.listen = args.listen
    if config.file:     # tsqd, started below, reads the data sources and destinations of the same file
        os.environ["TESTSUIT_CONFIG"] = str(config.file)
    step(f"configuration {config.file or 'none (defaults)'}: modes {', '.join(config.modes)}, listen {config.ui.listen}")
    browser = config.ui.browser and not args.no_browser
    folder = None
    if args.folder is not None:
        if not config.on("exploit"):
            say("testsuit: --folder is for the exploit mode, which is off in testsuit.toml", error=True)
            return 2
        folder = Path(args.folder).expanduser().resolve()
        if not folder.is_dir():
            say(f"testsuit: no folder '{args.folder}'", error=True)
            return 2

    url = config.local_url
    running = running_app(url)
    if running is not None:
        # launched again (a second click on the shortcut): the app running already is the one to open
        if folder is not None and config.on("exploit"):
            import requests
            try:
                requests.post(f"{url}/x/folder", json={"path": str(folder)}, timeout=10).raise_for_status()
            except requests.RequestException as e:
                say(f"testsuit: the running app could not open '{folder}': {e}", error=True)
        say(f"testsuit already running: {url}/ui/")
        if browser:
            open_browser(f"{url}/ui/")
        return 0

    phase("loading the web server")
    try:
        import uvicorn
    except ImportError:
        say("testsuit needs FastAPI and uvicorn: pip install testsuit", error=True)
        return 2
    if config.on("sequencer"):
        phase("loading the sequencer")
        try:
            import asyncssh  # noqa: F401  (the sequencer's extra)
        except ImportError:
            say("the sequencer mode needs the sequencer extra: pip install 'testsuit[sequencer]'", error=True)
            return 2

    phase("loading the plugins")
    from testsuit.plugins import load_plugins
    plugins = load_plugins()
    step(f"plugins loaded: {', '.join(plugins) or 'none'}")

    tsqd = None
    if config.on("sequencer"):
        phase("starting the sequencer")
        from testsuit.app.supervisor import Tsqd
        seq = config.sequencer
        tsqd = Tsqd(config.sequencer_url, None if seq.url else seq.listen, config.file,
                    user_config_dir() / "tsqd.log", restart=seq.restart, keep_days=config.log.keep_days,
                    on_exit=log)
        tsqd.start()
        step(f"sequencer: {'tsqd at ' + seq.url if seq.url else 'tsqd started on ' + seq.listen} ({tsqd.state})")

    phase("loading the app")
    from testsuit.app.server import create_app
    server: uvicorn.Server | None = None

    def stop() -> None:
        if server is not None:
            server.should_exit = True

    phase("opening the app")
    app = create_app(config, tsqd=tsqd, stop=stop, folder=folder, log=log_file())
    if config.on("exploit"):
        current = app.state.exploit.state.workspace.folder
        step(f"exploit mode: folder {current or 'none, the folder picker'}")
    host, port = config.listen

    class Server(uvicorn.Server):
        async def shutdown(self, sockets=None):
            # the event streams passed through from tsqd never end by themselves: closed first
            await app.state.close_streams()
            await super().shutdown(sockets)

    # behind a reverse proxy: the client address and scheme of its X-Forwarded-For and X-Forwarded-Proto, when it
    # is one of ui.trusted_proxies
    proxies = config.ui.trusted_proxies
    server = Server(uvicorn.Config(app, host=host, port=port, log_level="warning", timeout_graceful_shutdown=10,
                                   proxy_headers=bool(proxies), forwarded_allow_ips=",".join(proxies) or None))
    phase("starting the web server")

    def announce() -> None:
        try:
            while not server.started:
                if server.should_exit:
                    return
                time.sleep(0.1)
            step("listening")
            if progress is not None:
                progress.finish(config.modes)
            public = f"  (behind its reverse proxy: {config.public_url}/ui/)" if config.ui.public_url else ""
            say(f"testsuit ({', '.join(config.modes)}): {url}/ui/{public}  (Ctrl+C or 'testsuit stop' to stop)")
            if browser:
                open_browser(f"{url}/ui/")
        except Exception as e:  # the server runs on: the log tells what went wrong
            log(f"after the start: {e!r}")
    threading.Thread(target=announce, daemon=True).start()
    try:
        server.run()
    except KeyboardInterrupt:
        pass
    except BaseException as e:
        # SystemExit(1) at the start: the port is taken (uvicorn says so on stderr)
        log(f"stopped by {e!r}")
        if tsqd is not None:
            tsqd.stop()
        raise
    finally:
        if tsqd is not None and tsqd.managed:
            say("stopping tsqd…")
            tsqd.stop()
    log("stopped")
    return 0


# ── testsuit status, testsuit stop ───────────────────────────────────────

def _config_url(args) -> str | None:
    from testsuit.app.config import ConfigError, load_config
    try:
        config = load_config(args.config)
    except ConfigError as e:
        say(f"testsuit: {e}", error=True)
        return None
    if args.listen:
        config.ui.listen = args.listen
    return config.local_url


def status(args) -> int:
    import json
    url = _config_url(args)
    if url is None:
        return 2
    info = running_app(url)
    if args.json:
        print(json.dumps(info, indent=1))
        return 0 if info else 1
    if info is None:
        print(f"testsuit is not running at {url}")
        return 1
    print(f"testsuit {info['testsuit']} running at {url}/ui/: {info['title']}")
    if info.get("app_version"):
        print(f"  app version    {info['app_version']}")
    if info.get("url") and info["url"] != url:
        print(f"  public URL     {info['url']}/ui/")
    print(f"  configuration  {info.get('config') or 'none (defaults)'}")
    print(f"  modes          {', '.join(info['modes'])}")
    s = info.get("sequencer")
    if s:
        what = f"tsqd {s['state']}"
        what += f", pid {s['pid']}" if s.get("pid") else ""
        what += f", {s['restarts']} restart(s)" if s.get("restarts") else ""
        what += f" ({s['detail']})" if s.get("detail") and not s["detail"].startswith("pid ") else ""
        print(f"  sequencer      {what}, {s['url']}{', log ' + s['log'] if s.get('log') else ''}")
    return 0


def stop(args) -> int:
    import requests
    url = _config_url(args)
    if url is None:
        return 2
    if running_app(url) is None:
        print(f"testsuit is not running at {url}")
        return 1
    try:
        requests.post(f"{url}/app/stop", timeout=10).raise_for_status()
    except requests.RequestException as e:
        say(f"testsuit stop: {e}", error=True)
        return 2
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if running_app(url) is None:
            print("testsuit stopped")
            return 0
        time.sleep(0.5)
    say("testsuit is still stopping (runs going on are killed and their results packed): see 'testsuit status'",
        error=True)
    return 1


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    log(f"launch: testsuit {' '.join(argv)} (cwd {Path.cwd()}, stdout {'none' if sys.stdout is None else 'ok'})")
    parser = argparse.ArgumentParser(prog="testsuit", description=
        "The testsuit app: one web UI on one port, with the modes of testsuit.toml. The exploit mode: the "
        "criteria editor, exploit_runner runs and their reports, Plot and Extract, on a folder of this machine. "
        "The sequencer mode: the test sequencer (tsqd, started and supervised by testsuit): runs, datapacks, "
        "the infrastructure.")
    # the options may come before or after the subcommand: SUPPRESS keeps a subcommand from overwriting them
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", default=argparse.SUPPRESS,
                        help="testsuit.toml (default: $TESTSUIT_CONFIG, ./testsuit.toml, then the one of the user's "
                             "testsuit configuration folder; none: the exploit mode alone)")
    common.add_argument("--listen", default=argparse.SUPPRESS, help="host:port of the web UI, instead of ui.listen")
    starting = argparse.ArgumentParser(add_help=False)
    starting.add_argument("--folder", default=argparse.SUPPRESS,
                          help="the folder of the exploit mode, instead of exploit.folder or the folder opened last")
    starting.add_argument("--no-browser", action="store_true", default=argparse.SUPPRESS,
                          help="do not open the browser")
    starting.add_argument("--background", action="store_true", default=argparse.SUPPRESS,
                          help="start the server in a process of its own, with no console window, and return once "
                               "it answers ('testsuit stop' stops it); when it runs already, open the browser on it")
    for group in (common, starting):
        for action in group._actions:
            parser._add_action(action)
    sub = parser.add_subparsers(dest="command", metavar="{start,status,stop}")
    sub.add_parser("start", parents=[common, starting], help="start the app (the default)")
    s = sub.add_parser("status", parents=[common], help="whether the app runs, its modes and the state of its tsqd")
    s.add_argument("--json", action="store_true", help="print /app/info as JSON")
    sub.add_parser("stop", parents=[common], help="stop the app (and the tsqd it started)")
    args = parser.parse_args(argv)
    for name, default in (("config", None), ("listen", None), ("folder", None), ("no_browser", False),
                          ("background", False)):
        if not hasattr(args, name):
            setattr(args, name, default)
    if args.command == "status":
        return status(args)
    if args.command == "stop":
        return stop(args)
    return start_background(args) if args.background else start(args)


if __name__ == "__main__":
    sys.exit(main())
