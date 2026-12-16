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

"""tsdata: the Inspect and Extract tools of the testsuit app, from the command line.

    tsdata fields  INPUT...                  the parameters the inputs hold
    tsdata inspect INPUT... [options]        rows, gaps, rate, min, max, mean, std of each parameter
    tsdata extract INPUT... -o OUT [options] the parameters written to a new HDF5 or CSV file

It runs the very jobs of the web app (testsuit.exploit.editor.extract.ExtractJobs): same loaders (CSV, HDF5, TDMS,
MDF, Dewesoft, InfluxDB v3 and ClickHouse description files, those of plugins), same steps, same outputs. It needs
neither the web server nor testsuit.toml, and imports no web or scipy library: it is the command of the small
portable Windows zip (installer/portable), and is part of every install of testsuit.

The progress is drawn on stderr, two lines rewritten in place (plain ASCII), or one line per parameter when stderr
is not a console. Exit status: 0 done, 1 failed, 2 wrong arguments, 3 done but some parameters failed, 130 stopped.
"""
from __future__ import annotations

import argparse
import csv
import fnmatch
import importlib.util
import json
import logging
import os
import re
import shutil
import sys
import textwrap
import time
from datetime import datetime, timezone
from pathlib import Path

OK, FAILED, USAGE, PARTIAL, STOPPED = 0, 1, 2, 3, 130
OUT = sys.stdout            # what the command prints for the user (the loaders' own prints go to stderr, or nowhere)
POLL = 0.2                  # seconds between two reads of the job
MIN_WIDTH, MAX_WIDTH = 50, 110

# the short names of the steps for --step
STEP_ALIASES = {"toffset": "timeOffset", "timeoffset": "timeOffset", "voffset": "verticalOffset",
                "verticaloffset": "verticalOffset", "scale": "scale", "downsample": "downsample",
                "lowpass": "lowpass", "highpass": "highpass"}
# the steps whose value alone may be given: --step "scale:1e-3"
STEP_POSITIONAL = {"timeOffset": "offset", "verticalOffset": "offset", "scale": "factor"}

DESCRIPTION = """\
Inspect parameters of test data files, or extract them to a new HDF5 or CSV file, from the command line.
INPUT is any number of files or folders (a folder is read as one source: a parameter found in several of its files
is one parameter, merged in time). A parameter is named "<input name>::<parameter>"."""

EPILOG = """\
accepted inputs
  CSV   (.csv .txt .log)  A header line, then a line per sample; separator ; , or tab (detected). The time is the
        first column: a date (2024-10-12 12:13:00.123, 06/15/2020 14:17:25.39: the format is detected) or seconds
        since 1970. The other columns are the parameters. The file tsdata extract writes (below) is one of them.
  HDF5  (.h5 .hdf5)       One group per source and one dataset per parameter, with its times in a Timestamps
        dataset (the layout of tsdata extract and data2h5), or the layouts of Dewesoft exports, Channels and FES.
  TDMS (.tdms), MDF / MF4 (.mdf .mf4), Dewesoft (.dxd .d7d): read as they are. Gantner .dat needs ginsapy.
  databases, through a small YAML file: its name tells the kind and the file stands for the database.
{plugins}
  *.influxdbV3.yml  (or .yaml)   InfluxDB 3: one or several tables, read in time ranges
        host: https://influx.example.com:8181    # the server
        token: env:INFLUX_TOKEN     # env:<VARIABLE> or file:<path> (a Docker secret), rather than the token itself
        database: lab
        table: "temp.*"             # a regex on the table names (default: all of them); case-sensitive, matched from
                                    # the start of the name only (add $ to match to its end)
        paramNamesKey: sensor       # OPTIONAL, a table with a row per sample: the column naming the parameter
        paramValuesKey: value       # OPTIONAL, with it: the column holding the value (default: value)
      With no paramNamesKey, the columns of the table are the parameters, named "<table>.<column>".
      OPTIONAL mapping: a different paramNamesKey / paramValuesKeys per table, the first pattern matching the
      table (a regex) wins:  mapping: [{"^temp": [{paramNamesKey: sensor}, {paramValuesKeys: [value]}]}]
  *.clickhouse.yml  (or .yaml)   ClickHouse (native protocol)
        host: clickhouse.example.com    # or url: http://clickhouse.example.com:9000
        port: 9000                      # OPTIONAL (default 9000)
        user: default                   # OPTIONAL
        password: env:CLICKHOUSE_PASSWORD   # OPTIONAL: env:<VARIABLE> or file:<path> rather than the password
        database: lab
        table: "measures.*"             # a regex that the whole table name must match (several tables: all of them)
        timestampColumn: ts             # OPTIONAL (default ts)
        paramNamesKey: name             # OPTIONAL: the column naming the parameter (a row per sample)
        paramValuesKey: value           # OPTIONAL with it (default: value)
      With no paramNamesKey, the columns of the table are the parameters, named "<table>.<column>".

output of extract
  HDF5  (.h5 .hdf5)  a group per input, a dataset per parameter, the steps applied recorded in the file.
  CSV   (.csv)       comma separated, a header line, a Timestamps column (seconds since 1970, 9 decimals), then a
                     column per parameter, merged in time; an empty cell where a parameter has no value then.
                     It is read back as an input as it is.

dates and steps
  --from / --to: 2024-10-12 12:13:00.123 (UTC, or with an offset: +02:00) or seconds since 1970 (1728735180.5).
  --step TYPE[:VALUE or :key=value,key=value]  steps are applied in the order given, to every parameter:
    toffset:3h  toffset:2024-10-12 00:00:00  toffset:by=parameter,param=Drift   time offset (12584s, -3h, 1.5D)
    voffset:-2.5  voffset:autoz:5s                       vertical offset (or minus the mean of the first 5 s)
    scale:1e-3                                           multiplies the values
    downsample:method=bucket,period=100ms,aggregate=mean   (aggregate: mean median min max first last)
    downsample:method=minmax,period=1s    downsample:method=lttb,points=2000
    lowpass:method=moving-average,window=500ms   highpass:method=moving-average,window=2s
  Butterworth and Bessel filters (method=butterworth|bessel,cutoff=5,order=4) need scipy, not in the small
  Windows zip.

config file  (-c FILE, YAML, JSON or TOML: the options of the command line, by their long names)
  The options of the command line are all the file holds; what the command line gives wins over the file (a list
  there replaces the one of the file). Relative paths of inputs, output and csv are relative to the file. Keys that a
  command does not use are ignored, so one file can serve inspect and extract. Example, job.yml:
        inputs: [lab/run12.csv, lab/pressure.influxdbV3.yml]
        match_re: ['Temp_(in|out)_\\d+', Speed]
        from: 2026-11-12 08:00:00           # or seconds since 1970
        to: 2026-11-12 09:30:00
        rename: ['.*/([^/]+)$', '\\1']     # match, replace
        step:                               # strings as --step, or mappings
          - scale:1e-3
          - {type: downsample, method: bucket, period: 1s, aggregate: mean}
        output: run12.csv                   # extract; format from the suffix, or format: hdf5
        overwrite: true                     # or append: true (an HDF5 file: add to it, later data only)
  other keys: param, match, date_unit, memory_reserve, quiet, no_progress, verbose, csv, json (inspect), derived,
  destination, db, testsuit_toml.
  An input may be a database declared in testsuit.toml, by name, with its blank fields:
        inputs: [{source: lab-influx, database: runs, table: "temp.*"}]     # fields runs.influxdbV3.yml::<param>
        derived: [{name: dT, expression: 'p("T_out") - p("T_in")'}]
        destination: lab-out                # instead of output: a destination of testsuit.toml
        db: {database: copy}                # its blank fields
  The Save JSON button of the Extract tool of the app writes such a file; its From file tab runs several at once.
  A file to start from:  tsdata sample-config job.yml
  Then:  tsdata extract -c job.yml     tsdata inspect -c job.yml --csv stats.csv     tsdata fields -c job.yml

exit status: 0 done, 1 failed, 2 wrong arguments, 3 done but some parameters failed, 130 stopped (Ctrl+C: the
parameters already written stay in an HDF5 file; a CSV file is not written).
"""


class UsageError(Exception):
    """A wrong argument: said as is, exit status 2."""


SAMPLE_CONFIG = r"""# tsdata job file: tsdata extract -c job.yml   (also: inspect, fields)
# The keys are the long options of the command line; what the command line gives wins over this file.
# Relative paths are relative to this file. Keys a command does not use are ignored.

inputs:                             # files, folders, database description files
  - lab/run12.csv
  - lab/pressure.influxdbV3.yml     # *.influxdbV3.yml or *.clickhouse.yml: see tsdata --help

# Which parameters (none of these: all of them). They add up.
#param: ["run12.csv::Speed"]        # exact names
match: ["Temp*"]                    # globs, any case
match_re: ['Pressure_(in|out)_\d+'] # regexes the whole name must match

# The time range, on the times of the source: dates or numbers; date_unit says what a number is (s, ms, us, ns)
from: 2026-11-12 08:00:00
to: 2026-11-12 09:30:00
#date_unit: s

# Rename the parameters: [regex, replacement]
#rename: ['.*/([^/]+)$', '\1']

# Steps, applied in order: toffset, voffset, scale, downsample, lowpass, highpass (see tsdata --help)
step:
  - scale:1e-3
  - {type: downsample, method: bucket, period: 1s, aggregate: mean}

# Derived parameters: computed from others (p("<parameter>")); alone, with none of param, match, match_re
#derived: [{name: dT, expression: 'p("T_out") - p("T_in")'}]

# A database declared in testsuit.toml as an input, by name, with the fields its declaration leaves blank:
#   inputs: [{source: lab-influx, database: runs, table: "temp.*"}]
#testsuit_toml: ../testsuit.toml    # where they are declared (default: $TESTSUIT_CONFIG, ./testsuit.toml, the user's)

# extract
output: run12.csv                   # .csv or .h5, or set format: csv | hdf5
#format: csv
overwrite: false
#append: false                      # HDF5: add to the file if it exists (only data after what each parameter holds)
# or write into a destination of testsuit.toml, instead of output:
#destination: lab-out
#db: {database: copy, table: run12} # its blank fields

# inspect
#csv: stats.csv                     # the statistics to a CSV file
#json: false

#memory_reserve: 1GB
#quiet: false
#no_progress: false
#verbose: false
"""


CONFIG_HELP = "read the options from a YAML, JSON or TOML file (see 'config file' below); the command line wins"
# the keys of a config file: the options by their long names (dashes or underscores), and for each command those it
# uses: the other keys are ignored, so that one file can serve inspect and extract
CONFIG_KEYS = {"inputs": "inputs", "input": "inputs", "param": "param", "params": "param", "match": "match",
               "match_re": "match_re", "from": "date_from", "to": "date_to", "date_unit": "date_unit", "rename": "rename",
               "step": "step", "steps": "step", "derived": "derived", "quiet": "quiet", "no_progress": "no_progress",
               "memory_reserve": "memory_reserve", "verbose": "verbose", "csv": "csv", "json": "json", "output": "output",
               "format": "format", "overwrite": "overwrite", "append": "append", "destination": "destination", "db": "db",
               "testsuit_toml": "testsuit_toml"}
CONFIG_USED = {"fields": {"inputs", "match", "match_re", "quiet", "testsuit_toml"},
               "inspect": {"inputs", "param", "match", "match_re", "date_from", "date_to", "date_unit", "rename", "step", "derived",
                           "quiet", "no_progress", "memory_reserve", "verbose", "csv", "json", "testsuit_toml"},
               "extract": {"inputs", "param", "match", "match_re", "date_from", "date_to", "date_unit", "rename", "step", "derived",
                           "quiet", "no_progress", "memory_reserve", "verbose", "output", "format", "overwrite", "append", "destination",
                           "db", "testsuit_toml"}}
CONFIG_LISTS = {"inputs", "param", "match", "match_re", "step", "derived"}
CONFIG_PATHS = {"inputs", "output", "csv", "testsuit_toml"}    # relative to the folder of the config file, not to the current one


# ── the progress drawn on the console ───────────────────────────────────────────────────────────────

def _enable_ansi(stream) -> bool:
    """True when the console of stream obeys the ANSI sequences that move the cursor (turned on in Windows 10+)."""
    if os.name != "nt":
        return os.environ.get("TERM", "") != "dumb"
    try:
        import ctypes
        kernel = ctypes.windll.kernel32
        handle = kernel.GetStdHandle(-12 if stream is sys.stderr else -11)
        mode = ctypes.c_uint32()
        if not kernel.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        return bool(kernel.SetConsoleMode(handle, mode.value | 0x0004))    # ENABLE_VIRTUAL_TERMINAL_PROCESSING
    except Exception:
        return False


def clock(seconds: float | None) -> str:
    if seconds is None or seconds < 0 or seconds != seconds:
        return "--:--:--"
    s = int(seconds)
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def human_size(n: float | None) -> str:
    if n is None:
        return "-"
    for unit in ("B", "kB", "MB", "GB", "TB"):
        if abs(n) < 1000 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1000
    return ""


def fraction(job: dict, merging_share: float = 0.1) -> float:
    """How far the job is, 0 to 1: the parameters done and the part of the current one, then (CSV) the merge in
    time, which takes the last merging_share of the bar."""
    total = max(1, int(job.get("total") or 0))
    share = 0.0 if job.get("format") != "csv" else merging_share
    read = min(1.0, (job["done"] + (job.get("step") or 0.0)) / total)
    if job["state"] == "done":
        return 1.0
    if share and job["done"] >= total:
        return (1 - share) + share * float(job.get("merged") or 0.0)
    return read * (1 - share)


class Progress:
    """The progress of a job on stream (stderr): two lines rewritten in place when it is a console, else a line
    per parameter done. Plain ASCII only (the consoles of Windows would not show more)."""

    def __init__(self, stream=None, enabled: bool = True):
        self.stream = stream or sys.stderr
        self.enabled = enabled
        self.tty = bool(self.stream.isatty())
        self.ansi = self.tty and _enable_ansi(self.stream)
        self._drawn = 0         # the lines on screen to rewrite
        self._last_done = -1

    def width(self) -> int:
        cols = shutil.get_terminal_size((80, 24)).columns if self.tty else 100
        return max(MIN_WIDTH, min(MAX_WIDTH, cols - 1))

    def lines(self, job: dict, output: str | None) -> tuple[str, str]:
        f = fraction(job)
        elapsed = job.get("elapsed") or 0.0
        eta = elapsed * (1 - f) / f if f > 0.02 and job["state"] == "running" else (0 if job["state"] != "running" else None)
        tail = f" {f * 100:3.0f}%  {job['done']}/{job.get('total') or 0} params  {clock(elapsed)}  ETA {clock(eta)}"
        width = self.width()
        bar_len = max(10, width - len(tail) - 2)
        filled = int(bar_len * f)
        bar = ("=" * bar_len if filled >= bar_len else "=" * max(0, filled - 1) + (">" if filled else "")) .ljust(bar_len, "-")
        first = f"[{bar}]{tail}"
        info = job.get("waiting") or job.get("phase") or ""
        if job.get("queued"):
            info = job.get("phase") or "queued"
        parts = ["stopping after this parameter (Ctrl+C again to leave at once)" if job.get("stopping") else str(info)]
        if job.get("step") is not None and job["state"] == "running" and not job.get("waiting"):
            parts.append(f"step {job['step'] * 100:.0f}%")
        if job.get("format") == "csv" and job.get("merged") and job["done"] >= (job.get("total") or 0):
            parts.append(f"merged {job['merged'] * 100:.0f}%")
        size = _file_size(output)
        if size:
            parts.append(f"out {human_size(size)}")
        if job.get("errors"):
            parts.append(f"{len(job['errors'])} error{'s' if len(job['errors']) != 1 else ''}")
        if job.get("skipped"):
            parts.append(f"{len(job['skipped'])} without data")
        second = " " + "  ".join(p for p in parts if p)
        return first, _fit(second, width)

    def update(self, job: dict, output: str | None = None, final: bool = False) -> None:
        if not self.enabled:
            return
        first, second = self.lines(job, output)
        out = self.stream
        if self.ansi:
            if self._drawn:
                out.write(f"\x1b[{self._drawn}A")
            out.write("\r\x1b[2K" + first + "\n\r\x1b[2K" + second + "\n")
            self._drawn = 2
        elif self.tty:
            out.write("\r" + _fit(first + " " + second.strip(), self.width()).ljust(self.width()))
            if final:
                out.write("\n")
        elif job["done"] != self._last_done or final:
            self._last_done = job["done"]
            out.write(f"{first}  {second.strip()}\n")
        out.flush()


def short(message: str) -> str:
    """A message of a loader on one line: its first and last lines (a query between them is left out)."""
    lines = [ln.strip() for ln in str(message).splitlines() if ln.strip() and not set(ln.strip()) <= {"-"}]
    if len(lines) > 2:
        lines = [lines[0], lines[-1]]
    return " ... ".join(lines)


def _fit(text: str, width: int) -> str:
    text = text.replace("\r", " ").replace("\n", " ")
    return text if len(text) <= width else text[:width - 3] + "..."


def _file_size(output: str | None) -> int | None:
    if not output:
        return None
    for candidate in (output, output + ".part"):
        try:
            return os.path.getsize(candidate)
        except OSError:
            continue
    return None


# ── the arguments ──────────────────────────────────────────────────────────────────────────────────

def step_of(item) -> dict:
    """A step of the request: a --step text, or a mapping of a config file ({type: scale, factor: 1e-3})."""
    if isinstance(item, str):
        return parse_step(item)
    if isinstance(item, dict) and item.get("type") is not None:
        from testsuit.datatools.processing import STEPS
        step_type = STEP_ALIASES.get(str(item["type"]).strip().lower())
        if step_type is None:
            raise UsageError(f"step '{item['type']}': unknown step (known: toffset, voffset, scale, downsample, lowpass, highpass)")
        keys = [p["key"] for p in next(s for s in STEPS if s["type"] == step_type)["params"]]
        bad = [k for k in item if k != "type" and k not in keys]
        if bad:
            raise UsageError(f"step {step_type}: '{bad[0]}' is not one of {', '.join(keys)}")
        return {"type": step_type, **{k: _text(v) for k, v in item.items() if k != "type"}}
    raise UsageError(f"step {item!r}: give a text (scale:1e-3) or a mapping with a type")


def _text(value) -> str:
    """A value of a config file as the text the command line would give: YAML reads dates and numbers as such."""
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    return str(value).lower() if isinstance(value, bool) else str(value)


def parse_step(text: str) -> dict:
    """A --step: "scale:1e-3", "downsample:method=bucket,period=100ms" (see the help) as a step of the request."""
    from testsuit.datatools.processing import STEPS
    kind, _, rest = text.strip().partition(":")
    step_type = STEP_ALIASES.get(kind.strip().lower())
    if step_type is None:
        raise UsageError(f"--step '{text}': unknown step '{kind}' (known: toffset, voffset, scale, downsample, "
                         "lowpass, highpass)")
    spec = next(s for s in STEPS if s["type"] == step_type)
    keys = [p["key"] for p in spec["params"]]
    step = {"type": step_type}
    rest = rest.strip()
    if not rest:
        return step
    if re.match(r"\w+=", rest):
        for pair in rest.split(","):
            key, eq, value = pair.partition("=")
            if not eq or key.strip() not in keys:
                raise UsageError(f"--step '{text}': '{pair.strip()}' is not one of {', '.join(k + '=' for k in keys)}")
            step[key.strip()] = value.strip()
    elif step_type in STEP_POSITIONAL:
        step[STEP_POSITIONAL[step_type]] = rest
    else:
        raise UsageError(f"--step '{text}': give {step_type} as key=value pairs ({', '.join(keys)})")
    return step


def check_scipy(steps: list[dict]) -> None:
    """Refuses at once a Butterworth or Bessel filter when scipy is not installed (the small edition)."""
    for i, s in enumerate(steps, 1):
        if s["type"] in ("lowpass", "highpass") and s.get("method", "butterworth") in ("butterworth", "bessel") \
                and importlib.util.find_spec("scipy") is None:
            raise UsageError(f"step {i} ({s['type']}): {s.get('method', 'butterworth')} needs scipy, which this "
                             "install does not have: use method=moving-average,window=<duration>")


def load_config(path: str) -> dict:
    """The options of a config file (YAML, JSON or TOML by its suffix), by the names of the arguments."""
    file = Path(os.path.expanduser(path))
    try:
        if file.suffix.lower() == ".toml":
            try:
                import tomllib
            except ImportError:     # Python 3.10
                import tomli as tomllib
            data = tomllib.loads(file.read_text(encoding="utf-8"))
        else:
            import yaml
            data = yaml.safe_load(file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise UsageError(f"--config: no file '{path}'") from None
    except Exception as e:      # a syntax error: its line is in the message
        raise UsageError(f"--config '{path}': {short(e)}") from e
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise UsageError(f"--config '{path}': a mapping of options is expected (inputs: [...], output: ...)")
    out = {}
    for key, value in data.items():
        name = CONFIG_KEYS.get(str(key).strip().lower().replace("-", "_"))
        if name is None:
            known = sorted({k for k in CONFIG_KEYS if k not in ("input", "params", "steps")})
            raise UsageError(f"--config '{path}': unknown option '{key}' (known: {', '.join(known)})")
        out[name] = value
    return out


def apply_config(args) -> None:
    """Fills the arguments the command line left out from its config file, then the defaults, then checks that the
    inputs (and the output of extract) are there."""
    if getattr(args, "config", None):
        base = Path(os.path.expanduser(args.config)).resolve().parent
        for name, value in load_config(args.config).items():
            if name not in CONFIG_USED[args.command] or getattr(args, name, None) not in (None, [], False):
                continue
            if name in CONFIG_LISTS:
                value = [value] if not isinstance(value, list) else value
                # a step, a derived parameter or a declared database input may be a mapping: kept as it is
                value = [v if name in ("step", "derived") or (name == "inputs" and isinstance(v, dict)) else _text(v)
                         for v in value]
            elif name == "db":
                if not isinstance(value, dict):
                    raise UsageError("--config: db: a mapping of the blank fields of the destination is expected")
                value = {str(k): _text(v) for k, v in value.items() if v is not None}
            elif name == "rename":
                if isinstance(value, dict):
                    value = [value.get("match"), value.get("replace", "")]
                if not isinstance(value, (list, tuple)) or len(value) != 2:
                    raise UsageError("--config: rename: [MATCH, REPLACE] is expected")
                value = [_text(v) for v in value]
            elif name in ("quiet", "no_progress", "verbose", "overwrite", "append", "json"):
                value = bool(value)
            else:
                value = _text(value)
            if name in CONFIG_PATHS:
                value = [v if isinstance(v, dict) else str(base / v) if not Path(v).is_absolute() and "://" not in v
                         else v for v in value] \
                    if isinstance(value, list) else str(base / value) if not Path(value).is_absolute() else value
            setattr(args, name, value)
    if getattr(args, "derived", None):
        args.derived = [derived_of(d) for d in args.derived]
    if isinstance(getattr(args, "db", None), list):       # --db KEY=VALUE, repeated
        pairs = {}
        for item in args.db:
            key, eq, value = str(item).partition("=")
            if not eq or not key.strip():
                raise UsageError(f"--db '{item}': KEY=VALUE is expected (database=lab)")
            pairs[key.strip()] = value.strip()
        args.db = pairs
    if args.command != "fields":
        args.date_unit = args.date_unit or "s"
        args.memory_reserve = args.memory_reserve or "1GB"
        if args.date_unit not in ("s", "ms", "us", "ns"):
            raise UsageError(f"date_unit: '{args.date_unit}' is not one of s, ms, us, ns")
    if args.command == "extract":
        if args.output and args.destination:
            raise UsageError("give either the file to write (-o) or the destination to write into (--destination), not both")
        if not args.output and not args.destination:
            raise UsageError("give the file to write: -o OUTPUT (or output: in the config file), or a destination of "
                             "testsuit.toml: --destination NAME")
        if args.format not in (None, "hdf5", "csv"):
            raise UsageError(f"format: '{args.format}' is not hdf5 or csv")
    if not args.inputs:
        raise UsageError("give the inputs: files or folders after the command (or inputs: in the config file)")


def derived_of(item) -> dict:
    """A derived parameter of the request: --derived "NAME=EXPRESSION", or a mapping of a config file ({name,
    expression})."""
    if isinstance(item, dict):
        bad = [k for k in item if k not in ("name", "expression")]
        if bad:
            raise UsageError(f"derived: '{bad[0]}' is not name or expression")
        return {"name": _text(item.get("name") or "").strip(), "expression": _text(item.get("expression") or "").strip()}
    name, eq, expression = str(item).partition("=")
    if not eq or not name.strip():
        raise UsageError(f"--derived '{item}': NAME=EXPRESSION is expected, as in dT=p(\"T_out\") - p(\"T_in\")")
    return {"name": name.strip(), "expression": expression.strip()}


def declared(args) -> bool:
    """Whether the request names a source (an input {source: ...}) or a destination of testsuit.toml."""
    return any(isinstance(i, dict) for i in args.inputs or []) or bool(getattr(args, "destination", None))


def config_file(path: str | None = None) -> Path | None:
    """The testsuit.toml of the sources and destinations named: the one given, else $TESTSUIT_CONFIG, ./testsuit.toml,
    the user's (as the testsuit app finds it: testsuit.app.config, which needs pydantic, not in the small edition)."""
    if path:
        return Path(os.path.expanduser(path))
    if os.environ.get("TESTSUIT_CONFIG"):
        return Path(os.path.expanduser(os.environ["TESTSUIT_CONFIG"]))
    if os.name == "nt" and os.environ.get("APPDATA"):
        user = Path(os.environ["APPDATA"])
    else:
        user = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    for candidate in (Path.cwd() / "testsuit.toml", user / "testsuit" / "testsuit.toml"):
        if candidate.is_file():
            return candidate
    return None


def load_catalog(path: str | None = None):
    """The sources and destinations declared in testsuit.toml (testsuit.datasources.Catalog), read without the rest
    of the file (which the app checks): what an input {source: <name>, ...} and --destination name."""
    from testsuit.datasources import Catalog
    file = config_file(path)
    if file is None:
        raise UsageError("a source or destination of testsuit.toml is named, and there is no testsuit.toml: give it "
                         "with --testsuit-toml FILE (or $TESTSUIT_CONFIG)")
    try:
        try:
            import tomllib
        except ImportError:     # Python 3.10
            import tomli as tomllib
        data = tomllib.loads(file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise UsageError(f"--testsuit-toml: no file '{file}'") from None
    except Exception as e:      # a syntax error: its line is in the message
        raise UsageError(f"'{file}': {short(e)}") from e
    return Catalog(data.get("sources") or {}, data.get("destinations") or {}, file.parent)


def resolve_inputs(args, jobs) -> list[str]:
    """The inputs as paths: a declared database {source: <name>, <its blank fields>...} becomes the temporary
    description file its data loader reads (ExtractJobs.database), as the Database... form of the app makes it."""
    out = []
    for item in args.inputs or []:
        if not isinstance(item, dict):
            out.append(item)
            continue
        if not item.get("source"):
            raise UsageError(f"input {item!r}: a declared database is {{source: <name in testsuit.toml>, <its blank fields>}}")
        try:
            out.append(jobs.database({k: _text(v) for k, v in item.items() if v is not None})["path"])
        except Exception as e:      # CriteriaError: an unknown source, a field missing or declared already
            raise UsageError(f"input '{item['source']}': {e}") from e
    return out


def modifiers_of(args) -> dict:
    mods = {"dateUnit": args.date_unit, "minDate": args.date_from, "maxDate": args.date_to}
    if args.rename:
        mods["rename_fields_re_match"], mods["rename_fields_re_replace"] = args.rename
    return {k: v for k, v in mods.items() if v}


def time_columns(plots, paths: list[str]) -> set[str]:
    """The fields that are the time column of a CSV file (the first named time or date, else the first one: how its
    loader picks it): not a parameter, left out of a selection that is not by name."""
    skip: set[str] = set()
    try:
        _, opened = plots._open(paths)
        for src in opened:
            for mgr in src.mgr.getFileMgrs():
                if mgr.getFileType() != "csv":
                    continue
                names = list(mgr.getFieldNames())
                index = next((n for n in names if re.search(r"(time|date)", n, re.IGNORECASE)), names[0] if names else None)
                if index is not None:
                    skip.add(f"{src.label}::{index}")
    except Exception:       # unreadable files are reported by the listing, not here
        pass
    return skip


def compile_regexes(patterns: list[str] | None) -> list[re.Pattern]:
    out = []
    for pattern in patterns or []:
        try:
            out.append(re.compile(pattern, re.IGNORECASE))
        except re.error as e:
            raise UsageError(f"--match-re '{pattern}': {e}") from e
    return out


def hit(field: str, glob: str | None = None, regex: re.Pattern | None = None) -> bool:
    """Whether field ("<input>::<parameter>") matches a glob (any case) or a regex (the whole name, any case),
    the parameter alone or the full name."""
    param = field.partition("::")[2]
    if glob is not None:
        return fnmatch.fnmatchcase(field.lower(), glob.lower()) or fnmatch.fnmatchcase(param.lower(), glob.lower())
    return regex is not None and bool(regex.fullmatch(param) or regex.fullmatch(field))


def pick_fields(plots, paths: list[str], names: list[str], patterns: list[str], regexes: list[str] | None = None,
                derived_only: bool = False) -> list[str]:
    """The fields ("<input>::<parameter>") asked: those named (-p: in full, or the parameter alone), those
    matching a glob (--match) or a regex (--match-re) on the parameter or on the full name, any case; all of them
    with none of these, but none when derived_only (derived parameters are asked: only those)."""
    from testsuit.exploit.editor.extract import resolve_ref
    listing = plots.sources(paths)
    fields = listing["fields"]
    if listing.get("truncated"):
        print(f"warning: {listing['total']} parameters, only the first {len(fields)} are used", file=sys.stderr)
    skip = time_columns(plots, paths)
    if not names and not patterns and not regexes:
        return [] if derived_only else [f for f in fields if f not in skip]
    chosen: list[str] = []
    for ref in names:
        field = resolve_ref(ref, fields)
        if field not in chosen:
            chosen.append(field)
    for pattern in patterns:
        hits = [f for f in fields if f not in skip and hit(f, glob=pattern)]
        if not hits:
            raise UsageError(f"--match '{pattern}': no parameter matches")
        chosen += [f for f in hits if f not in chosen]
    for text, rx in zip(regexes or [], compile_regexes(regexes)):
        hits = [f for f in fields if f not in skip and hit(f, regex=rx)]
        if not hits:
            raise UsageError(f"--match-re '{text}': no parameter matches")
        chosen += [f for f in hits if f not in chosen]
    return chosen


# ── the commands ───────────────────────────────────────────────────────────────────────────────────

def cmd_fields(args, plots) -> int:
    listing = plots.sources(args.inputs)
    if not args.quiet:
        for src in listing["sources"]:
            bad = [f for f in src["files"] if f.get("error")]
            print(f"# {src['label']}: {len(src['files'])} file{'s' if len(src['files']) != 1 else ''}, "
                  f"{src['fields']} parameters" + (f", {len(bad)} unreadable" if bad else ""), file=sys.stderr)
            for f in bad:
                print(f"#   {f['name']}: {short(f['error'])}", file=sys.stderr)
    shown = 0
    skip = time_columns(plots, args.inputs)
    regexes = compile_regexes(args.match_re)
    for field in listing["fields"]:
        if field in skip:
            continue
        if (args.match or regexes) and not (any(hit(field, glob=p) for p in args.match or [])
                                           or any(hit(field, regex=rx) for rx in regexes)):
            continue
        print(field, file=OUT)
        shown += 1
    if listing.get("truncated"):
        print(f"warning: {listing['total']} parameters, only the first {len(listing['fields'])} are listed", file=sys.stderr)
    if not shown:
        print("no parameter found" + (" matching" if (args.match or args.match_re) and listing["fields"] else ""), file=sys.stderr)
    return OK if shown else FAILED


def run_job(args, jobs, start, output: str | None, collect_stats: bool = False):
    """Starts a job with start() and follows it to its end: (the last state of the job, its stats rows)."""
    progress = Progress(enabled=not (args.quiet or args.no_progress))
    try:
        job = start()
    except Exception as e:      # CriteriaError (a wrong request), whatever the loaders raise
        raise UsageError(str(e)) from e
    stats: list[dict] = []
    interrupted = False
    while True:
        try:
            job = jobs.get(job["id"], len(stats))
            stats += job.get("stats") or []
            if job["state"] != "running":
                break
            progress.update(job, output)
            time.sleep(POLL)
        except KeyboardInterrupt:
            if interrupted:
                raise
            interrupted = True
            jobs.stop(job["id"])
    job = jobs.get(job["id"], len(stats))
    stats += job.get("stats") or []
    progress.update(job, output, final=True)
    return job, stats


def new_jobs(args):
    from testsuit.exploit.editor.extract import ExtractJobs
    from testsuit.exploit.editor.plots import PlotData
    plots = PlotData()
    catalog = load_catalog(getattr(args, "testsuit_toml", None)) if declared(args) else None
    return plots, ExtractJobs(plots, catalog=catalog, tools=["extract", "inspect"], max_jobs=1,
                              memory_reserve=getattr(args, "memory_reserve", None) or "1GB")


def request(args, plots, jobs=None) -> dict:
    """The body of ExtractJobs.inspect (and start, without its output): the declared databases of the inputs made
    description files (jobs), the parameters picked, the derived ones, the dates, renaming and steps."""
    if jobs is not None:
        args.inputs = resolve_inputs(args, jobs)
    steps = [step_of(s) for s in args.step or []]
    check_scipy(steps)
    derived = [d for d in getattr(args, "derived", None) or [] if d["name"] or d["expression"]]
    fields = pick_fields(plots, args.inputs, args.param or [], args.match or [], args.match_re or [], derived_only=bool(derived))
    return {"paths": [str(Path(p)) for p in args.inputs], "fields": fields, "derived": derived,
            "modifiers": modifiers_of(args), "steps": steps}


def extract_body(args, plots, jobs) -> tuple[dict, str]:
    """(the body of ExtractJobs.start, the output as the progress names it) of the extract command."""
    body = request(args, plots, jobs)
    if args.destination:
        body.update({"format": "database", "destination": args.destination, "db": dict(args.db or {})})
        return body, args.destination
    fmt = args.format or ("csv" if args.output.lower().endswith(".csv") else "hdf5")
    body.update({"format": fmt, "output": args.output, "overwrite": args.overwrite, "append": bool(args.append)})
    output = str(Path(os.path.expanduser(args.output)).resolve())
    if not output.lower().endswith((".csv",) if fmt == "csv" else (".h5", ".hdf5")):
        output += ".csv" if fmt == "csv" else ".h5"
    return body, output


def jobfile_request(path: str | os.PathLike, plots, jobs) -> tuple[dict, str]:
    """(the body of ExtractJobs.start, the output) of a job file, as tsdata extract -c FILE reads it: the From file
    tab of the Extract tool runs the files Save JSON wrote. Its declared sources and destination are those of jobs
    (the app's testsuit.toml). UsageError: what is wrong in the file."""
    args = build_parser().parse_args(["extract", "-c", str(path)])
    apply_config(args)
    return extract_body(args, plots, jobs)


def jobfile_of(body: dict, databases: dict | None = None, catalog=None) -> tuple[dict, list[str]]:
    """The job file of an extraction of the app (the body of ExtractJobs.start), which tsdata extract -c FILE runs
    the same (and the From file tab of the Extract tool): (its content, warnings). databases: {path of an input:
    {source, values}}, the declared databases picked with Database... (their temporary files), written as
    {source: <name>, <the values of its blank fields>}. A secret typed in the form is not written: catalog (the
    declarations) names those, in the warnings."""
    from testsuit.datatools.processing import STEPS
    databases = databases or {}
    warnings: list[str] = []
    out: dict = {}

    def secrets(kind: str, name: str) -> None:
        if catalog is None:
            return
        try:
            entry = catalog.entry(kind, name)
        except Exception:       # an unknown name: tsdata says so when it runs
            return
        for f in entry.spec.fields:
            if f.get("secret") and f["key"] not in entry.values:
                warnings.append(f"'{entry.label}': its {f['label'].lower()} is not written to the file; add "
                                f"{f['key']}: env:<VARIABLE> to it, or declare it in testsuit.toml")

    inputs = []
    for path in body.get("paths") or []:
        db = databases.get(path)
        if db is None:
            inputs.append(str(path))
            continue
        inputs.append({"source": db["source"], **{k: str(v) for k, v in (db.get("values") or {}).items() if str(v or "").strip()}})
        secrets("sources", db["source"])
    out["inputs"] = inputs
    out["param"] = [str(f) for f in body.get("fields") or []]
    derived = [{"name": str(d.get("name") or "").strip(), "expression": str(d.get("expression") or "").strip()}
               for d in body.get("derived") or []]
    if any(d["name"] or d["expression"] for d in derived):
        out["derived"] = [d for d in derived if d["name"] or d["expression"]]
    mods = {k: str(v).strip() for k, v in (body.get("modifiers") or {}).items() if str(v or "").strip()}
    for key, name in (("minDate", "from"), ("maxDate", "to")):
        if key in mods:
            out[name] = mods[key]
    if mods.get("dateUnit", "s") != "s":
        out["date_unit"] = mods["dateUnit"]
    if mods.get("rename_fields_re_match"):
        out["rename"] = [mods["rename_fields_re_match"], mods.get("rename_fields_re_replace", "")]
    steps = []
    for step in body.get("steps") or []:
        spec = next((s for s in STEPS if s["type"] == step.get("type")), None)
        if spec is None:
            raise UsageError(f"step '{step.get('type')}': unknown")
        keys = [p["key"] for p in spec["params"]]
        steps.append({"type": spec["type"], **{k: str(v) for k, v in step.items() if k in keys and str(v or "").strip()}})
    if steps:
        out["step"] = steps
    if str(body.get("format") or "hdf5") == "database":
        out["destination"] = str(body.get("destination") or "")
        given = {k: str(v) for k, v in (body.get("db") or {}).items() if str(v or "").strip()}
        if catalog is not None:     # a secret typed is not written
            try:
                entry = catalog.entry("destinations", out["destination"])
                hidden = {f["key"] for f in entry.spec.fields if f.get("secret")}
                given = {k: v for k, v in given.items() if k not in hidden}
            except Exception:
                pass
        if given:
            out["db"] = given
        secrets("destinations", out["destination"])
    else:
        out["output"] = str(body.get("output") or "")
        out["format"] = str(body.get("format") or "hdf5")
        out["overwrite"] = bool(body.get("overwrite"))
        if body.get("append"):
            out["append"] = True
    return out, warnings


def report(job: dict, args, what: str) -> int:
    """The end of a job on stderr: what is done, the parameters that failed; the exit status."""
    errors, skipped = job.get("errors") or [], job.get("skipped") or []
    quiet = args.quiet
    if job["state"] == "stopped":
        print("stopped: the CSV file is not written" if job.get("format") == "csv" else
              f"stopped: {job['done']}/{job.get('total')} parameters {what}", file=sys.stderr)
        return STOPPED
    if job["state"] == "failed":
        print(f"failed: {short(job.get('error') or '')}", file=sys.stderr)
        return FAILED
    if not quiet:
        msg = f"done: {job['done']} parameter{'s' if job['done'] != 1 else ''} {what}"
        if job.get("output") and job.get("size") is not None:
            msg += f" to {job['output']} ({human_size(job['size'])})"
        print(msg + f" in {clock(job.get('elapsed'))}", file=sys.stderr)
        if skipped:
            print(f"  {len(skipped)} without data (within the dates given): " + ", ".join(map(str, skipped[:5])) +
                  (", ..." if len(skipped) > 5 else ""), file=sys.stderr)
    for e in errors[:20]:
        print(f"error: {e['field']}: {short(e['error'])}", file=sys.stderr)
    if len(errors) > 20:
        print(f"... and {len(errors) - 20} more errors", file=sys.stderr)
    return PARTIAL if errors else OK


def _when(sec) -> str:
    if sec is None:
        return "-"
    if abs(sec) < 1e8:      # not a date: a time since the start
        return f"{sec:.6g} s"
    try:
        return datetime.fromtimestamp(sec, timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    except (OverflowError, OSError, ValueError):
        return f"{sec:.6g}"


def _num(x) -> str:
    return "-" if x is None or (isinstance(x, float) and x != x) else f"{x:.6g}" if isinstance(x, (int, float)) else str(x)


def stats_table(rows: list[dict]) -> str:
    """The stats of Inspect as an aligned table (parameter, rows, missing, first, last, rate, gaps, min...)."""
    head = ["parameter", "rows", "missing", "first (UTC)", "last (UTC)", "rate Hz", "gaps", "min", "max", "mean", "std"]
    body = []
    for r in rows:
        name = r["field"] if r["column"] == r["field"].partition("::")[2] else f"{r['field']}[{r['column']}]"
        body.append([name, str(r["rows"]), str(r["missing"]), _when(r["first"]), _when(r["last"]), _num(r["rate"]),
                     str(r["gaps"]), _num(r["min"]), _num(r["max"]), _num(r["mean"]), _num(r["std"])])
    widths = [max(len(head[i]), *(len(b[i]) for b in body)) if body else len(head[i]) for i in range(len(head))]
    fmt = lambda cells: "  ".join(c.ljust(widths[i]) if i in (0, 3, 4) else c.rjust(widths[i])    # noqa: E731
                                  for i, c in enumerate(cells)).rstrip()
    return "\n".join([fmt(head), fmt(["-" * w for w in widths]), *(fmt(b) for b in body)])


def cmd_inspect(args, plots, jobs) -> int:
    body = request(args, plots, jobs)
    job, stats = run_job(args, jobs, lambda: jobs.inspect(body), None)
    if stats:
        if args.csv:
            keys = list(stats[0])
            with open(args.csv, "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=keys, extrasaction="ignore")
                w.writeheader()
                w.writerows(stats)
        if args.json:
            print(json.dumps(stats, indent=1, default=str), file=OUT)
        elif not args.csv:
            print(stats_table(stats), file=OUT)
    return report(job, args, "inspected")


def cmd_extract(args, plots, jobs) -> int:
    body, output = extract_body(args, plots, jobs)
    job, _ = run_job(args, jobs, lambda: jobs.start(body), output if not args.destination else None)
    return report(job, args, "written")


# ── the entry point ────────────────────────────────────────────────────────────────────────────────

def _plugins_text(loaded: list[str]) -> str:
    from testsuit.datatools.DataFileMgrs.formats import SUPPORTED_DATAFILE_EXTENSIONS
    text = "  all the extensions known: " + " ".join("." + e.lstrip(".") for e in SUPPORTED_DATAFILE_EXTENSIONS)
    text = "\n".join(textwrap.wrap(text, 112, subsequent_indent="      "))
    if loaded:
        text += "\n  formats of plugins loaded: " + ", ".join(loaded)
    return text


def build_parser(loaded_plugins: list[str] | None = None) -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="tsdata", description=DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog=EPILOG.replace("{plugins}", _plugins_text(loaded_plugins or [])))
    ap.add_argument("--version", action="version", version=f"tsdata {_version()}")
    sub = ap.add_subparsers(dest="command", metavar="{fields,inspect,extract}")

    def common(p, with_steps: bool):
        p.add_argument("inputs", nargs="*", metavar="INPUT", help="data files or folders, database description files (or inputs: of --config)")
        p.add_argument("-p", "--param", action="append", metavar="NAME",
                       help="a parameter to take: <input>::<parameter>, or the parameter alone if the inputs hold it "
                            "once (repeat for several); with none of -p, --match and --match-re, all of them")
        p.add_argument("--match", action="append", metavar="GLOB", help='parameters whose name matches, any case: "Temp*"')
        p.add_argument("--match-re", action="append", metavar="REGEX", help="parameters whose whole name matches the regex, "
                       'any case: "Temp_(in|out)_\\d+" (on the parameter, or on input::parameter; repeat for several)')
        p.add_argument("-q", "--quiet", action="store_true", help="no progress and no summary, only errors")
        p.add_argument("-c", "--config", metavar="FILE", help=CONFIG_HELP)
        p.add_argument("--testsuit-toml", metavar="FILE", help="the testsuit.toml declaring the databases named in the "
                       "inputs of the config file ({source: <name>}) and --destination (default: $TESTSUIT_CONFIG, "
                       "./testsuit.toml, the user's)")
        if with_steps:
            p.add_argument("--from", dest="date_from", metavar="DATE", help="first time kept (on the times of the source)")
            p.add_argument("--to", dest="date_to", metavar="DATE", help="last time kept (included)")
            p.add_argument("--date-unit", choices=["s", "ms", "us", "ns"],
                           help="the unit of the times read (default s: right for the files and databases)")
            p.add_argument("--rename", nargs=2, metavar=("MATCH", "REPLACE"), help=r"rename the parameters with a regex, "
                           r"as in --rename '.*/([^/]+)$' '\1'")
            p.add_argument("--step", action="append", metavar="STEP", help="a step applied to the parameters, in the order "
                           "given (see below; repeat)")
            p.add_argument("--derived", action="append", metavar="NAME=EXPR", help='a parameter computed from others, as '
                           'in dT=p("T_out") - p("T_in") (repeat); with no -p, --match or --match-re, only the derived ones')
            p.add_argument("--no-progress", action="store_true", help="no progress bar (the summary still shown)")
            p.add_argument("--memory-reserve", metavar="SIZE",
                           help="memory kept free: a parameter that would leave less waits (default 1GB)")
            p.add_argument("-v", "--verbose", action="store_true", help="show what the loaders log, at the end")

    f = sub.add_parser("fields", help="list the parameters of the inputs", description="List the parameters of the inputs, "
                       "one \"<input>::<parameter>\" per line on the standard output.")
    f.add_argument("inputs", nargs="*", metavar="INPUT")
    f.add_argument("-c", "--config", metavar="FILE", help=CONFIG_HELP)
    f.add_argument("--match", action="append", metavar="GLOB", help='only those matching: "Temp*"')
    f.add_argument("--match-re", action="append", metavar="REGEX", help="only those whose whole name matches the regex")
    f.add_argument("-q", "--quiet", action="store_true", help="do not describe the inputs on stderr")
    f.add_argument("--testsuit-toml", metavar="FILE", help="the testsuit.toml declaring the databases of the config file")

    i = sub.add_parser("inspect", help="rows, gaps, rate, min, max, mean and std of each parameter",
                       description="Statistics of each parameter, as a table (or --csv, --json), the steps and the date range "
                                   "applied first.")
    common(i, True)
    i.add_argument("--csv", metavar="FILE", help="write the rows to a CSV file instead of printing the table")
    i.add_argument("--json", action="store_true", help="print the rows as JSON")

    e = sub.add_parser("extract", help="write parameters to a new HDF5 or CSV file",
                       description="Write the parameters to a new HDF5 or CSV file, one parameter in memory at a time.")
    common(e, True)
    e.add_argument("-o", "--output", metavar="FILE", help="the file to write: .h5, .hdf5 or .csv (required)")
    e.add_argument("--format", choices=["hdf5", "csv"], help="the format (default: from the suffix of the output)")
    e.add_argument("--overwrite", action="store_true", help="replace the output if it exists: it is renamed <name>.old "
                   "while the new one is written, deleted once it is done, put back if the job fails or is stopped")
    e.add_argument("--append", action="store_true", help="add to the HDF5 output if it exists: a parameter already "
                   "there gets only data after its own (one that overlaps it, or comes before, is refused); the file "
                   "is replaced only once the job ends, a failure leaves it as it was")
    e.add_argument("--destination", metavar="NAME", help="write into this destination of testsuit.toml (a database) "
                   "instead of a file")
    e.add_argument("--db", action="append", metavar="KEY=VALUE", help="a blank field of the destination: --db database=lab "
                   "--db table=run12 (repeat)")
    sc = sub.add_parser("sample-config", help="write a sample config file for -c",
                        description="Write a sample job file, with every option, to edit and give to -c.")
    sc.add_argument("file", nargs="?", metavar="FILE", help="the file to write (default: print it)")
    sc.add_argument("--overwrite", action="store_true", help="replace the file if it exists")
    return ap


def cmd_sample_config(args) -> int:
    if not args.file:
        print(SAMPLE_CONFIG, end="", file=OUT)
        return OK
    target = Path(os.path.expanduser(args.file))
    if target.exists() and not args.overwrite:
        raise UsageError(f"'{args.file}' exists: use --overwrite to replace it")
    target.write_text(SAMPLE_CONFIG, encoding="utf-8")
    print(f"tsdata: sample config written to {args.file}", file=sys.stderr)
    return OK


def _version() -> str:
    try:
        from testsuit import __version__
        return str(__version__)
    except Exception:
        return "unknown"


def _console() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")      # a name a legacy console cannot show: a ?, not a crash
        except Exception:
            pass


class _Collect(logging.Handler):
    """Keeps what the loaders log (warnings and more), shown at the end: it would break the lines of the progress."""

    def __init__(self):
        super().__init__(level=logging.WARNING)
        self.records: list[str] = []

    def emit(self, record):
        line = f"{record.levelname.lower()}: {short(record.getMessage())}"
        if line not in self.records:
            self.records.append(line)


def main(argv: list[str] | None = None) -> int:
    _console()
    from testsuit.misc.logger import create_logger
    create_logger("testsuit", config={"consoleLevel": logging.WARNING})     # no console handler: _Collect has it all
    collect = _Collect()
    logging.getLogger().addHandler(collect)     # the root: the libraries' own warnings too, not on the lines of the progress
    logger = logging.getLogger("testsuit")
    loaded: list[str] = []
    try:
        from testsuit.plugins import load_plugins
        loaded = load_plugins()
    except Exception as e:      # a plugin that does not load does not stop the tool
        logger.warning(f"plugins: {e}")
    ap = build_parser(loaded)
    args = ap.parse_args(argv)
    if not args.command:
        ap.print_help()
        return USAGE
    code = FAILED
    global OUT
    OUT = sys.stdout
    sys.stdout = sys.stderr if getattr(args, "verbose", False) else open(os.devnull, "w", encoding="utf-8")
    try:
        if args.command == "sample-config":
            return cmd_sample_config(args)
        apply_config(args)
        plots, jobs = new_jobs(args) if args.command != "fields" or declared(args) else (None, None)
        if args.command == "fields":
            from testsuit.exploit.editor.plots import PlotData
            if jobs is not None:
                args.inputs = resolve_inputs(args, jobs)
            code = cmd_fields(args, plots or PlotData())
        elif args.command == "inspect":
            code = cmd_inspect(args, plots, jobs)
        else:
            code = cmd_extract(args, plots, jobs)
    except UsageError as e:
        print(f"tsdata: {e}", file=sys.stderr)
        code = USAGE
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        code = STOPPED
    except Exception as e:      # CriteriaError and what the loaders raise: said, not a traceback (-v: the traceback)
        print(f"tsdata: {e}", file=sys.stderr)
        if getattr(args, "verbose", False):
            raise
        code = FAILED if not e.__class__.__name__ == "CriteriaError" else USAGE
    finally:
        sys.stdout = OUT
    if collect.records and not getattr(args, "quiet", False):
        shown = collect.records if getattr(args, "verbose", False) else collect.records[:5]
        for line in shown:
            print(line, file=sys.stderr)
        if len(shown) < len(collect.records):
            print(f"... {len(collect.records) - len(shown)} more messages of the loaders (-v shows them all)", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
