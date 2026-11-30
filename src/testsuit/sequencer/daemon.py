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

"""tsqd: the sequencer daemon. One process, one asyncio loop: the REST API (uvicorn), the scheduler,
the state monitor and the retention cleanup (README sections 9 to 13)."""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import sys

from testsuit.sequencer.config import load_config
from testsuit.sequencer.util import SequencerError

log = logging.getLogger("testsuit.sequencer")


async def housekeeping(seq) -> None:
    while True:
        try:
            seq.cleanup()
        except Exception:
            log.exception("retention cleanup")
        await asyncio.sleep(3600)


def build(config_path: str | None = None):
    """The sequencer and its FastAPI app, background loops started with the app (lifespan)."""
    from testsuit.sequencer.api import create_app
    from testsuit.sequencer.sequencer import Sequencer, load_config_plugins

    from testsuit.sequencer.logbuffer import install
    install()                                   # from the first line: the log of the Lab page
    config = load_config(config_path)
    log.info(f"tsqd: configuration {config.file}" if config.file else
             "tsqd: no testsuit.toml (no --config, no $TESTSUIT_CONFIG, no ./testsuit.toml, none in the user's configuration folder): defaults used")
    load_config_plugins(config)
    seq = Sequencer(config)
    # login on ([auth] of testsuit.toml: $TESTSUIT_CONFIG, set by the testsuit that started this tsqd): every route
    # checks the user's bearer token
    from testsuit.app.config import ConfigError
    from testsuit.auth import load_settings
    try:
        auth = load_settings()
    except ConfigError as e:
        raise SequencerError(f"testsuit.toml: {e}") from e
    if auth is not None:
        log.info(f"tsqd: login on, tokens of {auth.issuer} checked on every route")

    @contextlib.asynccontextmanager
    async def lifespan(app):
        await seq.recover(background=True)               # runs left active: their finally steps run meanwhile
        tasks = [asyncio.ensure_future(seq.scheduler_loop()), asyncio.ensure_future(seq.monitor.loop()),
                 asyncio.ensure_future(housekeeping(seq))]
        log.info(f"tsqd: lab {seq.lab.folder} ({(seq.lab.git or {}).get('commit') or 'no git'}), "
                 f"storage {config.root}")
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            # active runs: their processes are killed, finally runs and results are packed (as on cancel)
            for execution in list(seq.executions.values()):
                await execution.abort("kill")
            pending = [e.task for e in seq.executions.values() if e.task]
            await asyncio.gather(*pending, return_exceptions=True)
            await seq.close()

    return seq, create_app(seq, lifespan, auth=auth)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="tsqd", description="testsuit sequencer daemon (REST API on server.listen)")
    parser.add_argument("--config", help="testsuit.toml, [sequencer] (default: $TESTSUIT_CONFIG, ./testsuit.toml, then the user's configuration folder)")
    parser.add_argument("--listen", help="host:port, instead of server.listen")
    parser.add_argument("--log-level", default="info")
    args = parser.parse_args(argv)
    logging.basicConfig(level=args.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        seq, app = build(args.config)
    except SequencerError as e:
        print(f"tsqd: {e}", file=sys.stderr)
        return 2
    host, _, port = (args.listen or seq.config.server.listen).rpartition(":")
    serve(seq, app, host or "127.0.0.1", int(port), args.log_level.lower())
    return 0


def server(seq, app, host: str, port: int, log_level: str = "info"):
    """The uvicorn server of tsqd. On Ctrl+C or SIGTERM it ends the open event streams first: uvicorn
    waits for every response to finish before it stops, and an event stream never finishes by itself.
    Requests still running after 10 s are cancelled."""
    import uvicorn

    class Server(uvicorn.Server):
        async def shutdown(self, sockets=None):
            seq.end_streams()
            await super().shutdown(sockets)

    return Server(uvicorn.Config(app, host=host, port=port, log_level=log_level, timeout_graceful_shutdown=10))


def serve(seq, app, host: str, port: int, log_level: str = "info") -> None:
    """Run tsqd until Ctrl+C or SIGTERM. uvicorn re-raises the Ctrl+C once it has shut down cleanly: it
    ends quietly here, without a traceback."""
    try:
        server(seq, app, host, port, log_level).run()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    sys.exit(main())
