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

"""Results datapack (README section 10.1): the run folder packed with the layout of the datapack.

- ``data/<component>/input/``: the inputs, unchanged; ``data/<component>/output/``: what was collected, and
  ``step_<step>.log``, the log of each step run on that slot, ``logs/`` linking to it (``copy_step_logs``);
  the zip holds the content under both paths, its symbolic links followed;
- ``logs/``: the log of every step; ``selftest.yml``, ``run.yml`` and the completed ``baseline.yml``.

The BagIt manifests are recomputed over everything. Files over ``large_files.threshold`` and
already compressed formats are stored without compression; zip64 is used as needed. With
``large_files.mode: external``, files over the threshold stay next to the zip, in
``<name>_results.data/``, listed in BagIt's ``fetch.txt``.

Once the run folder is gone (``retention.runs``), ``unpack_results`` brings it back from the zip when its
files are browsed; it is kept another retention period from then.
"""
from __future__ import annotations

import os
import shutil
import zipfile
from pathlib import Path

from testsuit.datatools.datapack.datapack_tools import WORKSPACE_DIFF, _sha256, write_bag  # noqa: F401

COMPRESSED = (".gz", ".zst", ".xz", ".bz2", ".zip", ".7z", ".png", ".jpg", ".jpeg", ".mp4", ".h5", ".parquet")

LAB_DIFF = "data/_sequencer/lab.diff"   # the local changes of the lab when the run ended (a non-conformity)


def pack_results(bag: Path, output_dir: Path, name: str, threshold: int, mode: str = "zip",
                 software: str = "testsuit sequencer") -> Path:
    """Write the results zip of a run folder; return its path."""
    output_dir.mkdir(parents=True, exist_ok=True)
    zip_path = output_dir / f"{name}.zip"
    external_dir = output_dir / f"{name}.data"
    for stale in ("fetch.txt",):
        (bag / stale).unlink(missing_ok=True)
    tsq_tmp = bag / ".tsq"
    if tsq_tmp.exists():                              # process control files of steps run on the sequencer host
        shutil.rmtree(tsq_tmp, ignore_errors=True)
    write_bag(bag, name, software)

    external: list[tuple[Path, str]] = []
    if mode == "external":
        for path in sorted((bag / "data").rglob("*")):
            if path.is_file() and path.stat().st_size > threshold:
                external.append((path, path.relative_to(bag).as_posix()))
        if external:
            lines = [f"{external_dir.name}/{rel} {path.stat().st_size} {rel}\n" for path, rel in external]
            (bag / "fetch.txt").write_text("".join(lines), encoding="utf-8")
            # fetch.txt is a tag file: recompute the tag manifest with it
            tags = sorted(p for p in bag.rglob("*") if p.is_file() and p.relative_to(bag).parts[0] != "data"
                          and p.name != "tagmanifest-sha256.txt")
            (bag / "tagmanifest-sha256.txt").write_text(
                "".join(f"{_sha256(p)}  {p.relative_to(bag).as_posix()}\n" for p in tags), encoding="utf-8")

    tmp = zip_path.with_suffix(".zip.part")
    external_rel = {rel for _, rel in external}
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
        archive.writestr(name + "/", "")
        for path in sorted(bag.rglob("*")):
            rel = path.relative_to(bag).as_posix()
            arcname = f"{name}/{rel}"
            if path.is_dir():
                archive.writestr(arcname + "/", "")
            elif rel not in external_rel:
                stored = path.stat().st_size > threshold or path.suffix.lower() in COMPRESSED
                archive.write(path, arcname, compress_type=zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED)
    os.replace(tmp, zip_path)
    for path, rel in external:
        target = external_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
    return zip_path


def step_log_name(step: str, phase: str | None = None) -> str:
    """The name of a step's log copied into its slot's output folder: ``step_<step>.log``, or
    ``step_<phase>.<step>.log`` when the step id comes back on the slot in several phases."""
    name = f"{phase}.{step}" if phase else step
    return "step_" + "".join("_" if c in '/\\:*?"<>|' else c for c in name) + ".log"


def copy_step_logs(bag: Path, records) -> list[str]:
    """Move the log of each step run on a slot (``logs/<phase>/<step>[<slot>].log``) to
    ``data/<slot>/output/step_<step>.log``, a relative symbolic link left in its place (a copy where links
    cannot be made), at the end of the run: next to what was collected from that
    component, after every collect, phase input and exploit step has read the output folders. records: the
    step records (``StepRecord`` or their dicts). Return the paths written, relative to the run folder."""
    entries = []
    for rec in records:
        rec = rec if isinstance(rec, dict) else rec.as_dict()
        if rec.get("slot") and rec.get("log") and (bag / rec["log"]).is_file():
            entries.append((rec["phase"], rec["id"], rec["slot"], rec["log"]))
    phases: dict[tuple[str, str], set[str]] = {}
    for phase, step, slot, _ in entries:
        phases.setdefault((slot, step), set()).add(phase)
    written = []
    for phase, step, slot, log in entries:
        folder = bag / "data" / slot / "output"
        target = folder / step_log_name(step, phase if len(phases[(slot, step)]) > 1 else None)
        if not target.resolve().is_relative_to((bag / "data").resolve()):
            continue
        folder.mkdir(parents=True, exist_ok=True)
        source = bag / log
        os.replace(source, target)
        try:                                      # the pipeline's view of the logs stays: a link to it
            source.symlink_to(os.path.relpath(target, source.parent))
        except OSError:                           # no symbolic links here (Windows without the right): a copy
            shutil.copyfile(target, source)
        written.append(target.relative_to(bag).as_posix())
    return written


RESTORED = ".restored"          # in storage.runs/<run>/: when the run folder was unpacked again from its results zip


def external_files(folder: Path) -> set[str]:
    """The files of a run folder its results zip leaves out (``large_files.mode: external``): the paths
    BagIt's ``fetch.txt`` lists, relative to the folder."""
    try:
        lines = (folder / "fetch.txt").read_text(encoding="utf-8").splitlines()
    except OSError:
        return set()
    return {parts[2] for parts in (line.split(" ", 2) for line in lines) if len(parts) == 3}


def unpack_results(zip_path: Path, folder: Path, min_free: int = 0) -> Path:
    """Unpack a results zip into the run folder it was packed from, gone (retention): its top folder left out.
    The files it left out (``large_files.mode: external``) are linked from ``<name>.data/`` next to it: a hard
    link (no copy) where the file system allows it, else a symbolic one. Raise OSError when less than min_free
    bytes would be left free."""
    work = folder.parent / f".restoring-{folder.name}"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    try:
        with zipfile.ZipFile(zip_path) as archive:
            need = sum(i.file_size for i in archive.infolist())
            free = shutil.disk_usage(work).free
            if free - need < min_free:
                raise OSError(f"unpacking {zip_path.name} needs {need} bytes, {free} are free"
                              f" ({min_free} kept free: storage.min_free_space)")
            root = archive.namelist()[0].split("/")[0]
            for info in archive.infolist():
                rel = info.filename[len(root) + 1:]
                target = (work / rel).resolve()
                if not rel or not target.is_relative_to(work.resolve()):
                    continue
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)
        for rel in sorted(external_files(work)):
            source = zip_path.parent / f"{zip_path.stem}.data" / rel
            target = (work / rel).resolve()
            if not source.is_file() or not target.is_relative_to(work.resolve()) or target.exists():
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.link(source, target)
            except OSError:
                target.symlink_to(source.resolve())
        os.replace(work, folder)
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise
    (folder.parent / RESTORED).touch()
    return folder
