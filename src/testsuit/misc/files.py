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

"""File and path helpers."""
from collections.abc import Callable
import os,hashlib,platform,subprocess,re

def expandPath(path: str) -> str:
    """Absolute, symlink-free version of path, with '~' expanded (and cygwin paths converted on Windows)."""
    respath=os.path.expanduser(path)

    # try to robustify cygwin paths
    if platform.system().startswith("Windows"):
        respath=subprocess.run(["cygpath","-wa",respath],stdout=subprocess.PIPE,text=True).stdout.strip()
        from colorama import init as colorama_init  # here: tsdata (no colorama) reads text files with this module
        colorama_init() # call to subprocess breaks shell colors. TODO: find better way to fix it ...

    return os.path.realpath(respath)


def toBashPath(p: str | os.PathLike) -> str:
    """Convert a Windows path to a format understood by Cygwin/Git Bash (ex: C:\\a\\b -> /cygdrive/c/a/b).
    Returned unchanged on other systems."""
    if platform.system() != "Windows":
        return str(p)
    s = str(p)
    if len(s) >= 2 and s[1] == ':':
        s = '/' + s[0].lower() + s[2:].replace('\\', '/')

    if s.startswith("/"): s="/cygdrive"+s
    return s

def getAbsFilePath(curPath: str, dirname: str | None = None) -> str:
    """Real path of curPath; a relative curPath is taken relative to dirname.

    Paths starting with os.sep, '$', '~' or 'C:' are considered absolute (they are not expanded).
    """
    curPathStr=str(curPath)
    if curPathStr[0]!=os.sep and curPathStr[0]!='$' and curPathStr[0]!='~' and not curPathStr.startswith("C:"):
        return os.path.realpath(dirname+os.sep+curPathStr)
    return os.path.realpath(curPathStr)

def normalizeFileName(name: str) -> str:
    """Replace whitespace and characters unsafe in file names (,/\\%@!:;<>~&#*$^) by '_'."""
    return re.sub(r"[\s,/\\%@!:;<>~&#*$^]","_",str(name))

# from https://stackoverflow.com/questions/1094841/get-a-human-readable-version-of-a-file-size
def sizeof_fmt(num: float, suffix: str = "B") -> str:
    """Human readable size, ex: sizeof_fmt(2048) -> '2.0KB'."""
    for unit in ("", "K", "M", "G", "T", "P", "E", "Z"):
        if abs(num) < 1024.0:
            return f"{num:3.1f}{unit}{suffix}"
        num /= 1024.0
    return f"{num:.1f}Yi{suffix}"

######################
## from https://stackoverflow.com/questions/27187490/how-to-efficiently-traverse-a-directory-and-get-the-sha256-checksum-for-each-fil
def processFolderFiles(root_path: str, processFileCb: Callable[[str, str], object]) -> bool | None:
    """Call processFileCb(file_path, root_path) on each file under root_path (recursively).

    :return: True if all files were processed, False as soon as the callback returns None or False,
        None if root_path is not readable
    """
    if not os.access(root_path,os.R_OK):
        print("ERROR: provided path not reachable for files walk: '"+str(root_path)+"'")
        return None

    for root, _dirs, files in os.walk(root_path):
        for name in files:
            file_path = os.path.join(root, name)
            if os.path.isfile(file_path):
                rst=processFileCb(file_path, root_path)
                if rst in (None, False):
                    return False

    return True

## from https://stackoverflow.com/questions/27187490/how-to-efficiently-traverse-a-directory-and-get-the-sha256-checksum-for-each-fil
def checksumFile(path: str, root_path: str, block_size: int = 4096) -> str | None:
    """Append "<path>\\t<sha256>" to the file '<root_path>.sha256'.

    :return: the checksum file path, or None if a file could not be read or written
    """
    checksumFilePath=root_path+".sha256"
    try:
        with open(path, 'rb') as rf:
            h = hashlib.sha256()
            for chunk in iter(lambda: rf.read(block_size), b''):
                h.update(chunk)

        with open(checksumFilePath, 'a') as wf:
            wf.write(path+"\t"+h.hexdigest()+"\n")

        return checksumFilePath

    except OSError:
        return None


def checksumFolder(path: str) -> bool | None:
    """Write the sha256 of every file under path into '<path>.sha256' (see processFolderFiles for the return value)."""
    return processFolderFiles(path,checksumFile)


# ── Windows path length ─────────────────────────────────────────────────
# Windows refuses a path of 260 characters or more (MAX_PATH, with its ending null) unless long paths are enabled
# for the machine (LongPathsEnabled), which Python supports: a copy or a write then fails with "the path is not
# found" (WinError 3) or "the file name is too long" (WinError 206), which says nothing of the length.
WINDOWS_MAX_PATH = 260
LONG_PATHS_HELP = ("enable long paths for Windows (once, in a terminal run as administrator: reg add "
                   "HKLM\\SYSTEM\\CurrentControlSet\\Control\\FileSystem /v LongPathsEnabled /t REG_DWORD /d 1 /f, "
                   "then restart the program), or use a shorter results folder (results_path of the exploit_runner "
                   "configuration; in the testsuit app, results of the [exploit] section of testsuit.toml, such as "
                   "C:/xr), or shorter folder and file names")


def windows_long_paths_enabled() -> bool:
    """Whether the paths of 260 characters or more are allowed on this Windows machine (LongPathsEnabled)."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\FileSystem") as key:
            return bool(winreg.QueryValueEx(key, "LongPathsEnabled")[0])
    except (ImportError, OSError):
        return False


def path_too_long_hint(paths, windows: bool | None = None, long_paths: bool | None = None) -> str | None:
    """What to do when the longest of paths is too long for Windows (long paths not enabled); None when it is not,
    or not on Windows. windows, long_paths: the OS and its setting, read from this machine when not given."""
    if windows is None:
        windows = os.name == "nt"
    if not windows:
        return None
    longest = max((str(p) for p in paths), key=len, default="")
    if len(longest) < WINDOWS_MAX_PATH:
        return None
    if long_paths is None:
        long_paths = windows_long_paths_enabled()
    if long_paths:
        return None
    return (f"path too long for Windows: {len(longest)} characters (at most {WINDOWS_MAX_PATH - 1} unless long paths "
            f"are enabled): {longest}. To fix it: {LONG_PATHS_HELP}.")


def explain_path_error(e: BaseException, windows: bool | None = None, long_paths: bool | None = None) -> str | None:
    """What to do when e (an OSError, or a shutil.Error listing the files a copy failed on) comes from a path too
    long for Windows; None otherwise."""
    paths = []
    if isinstance(e, OSError):
        paths += [p for p in (e.filename, getattr(e, "filename2", None)) if p]
    errors = e.args[0] if e.args and isinstance(e.args[0], list) else []
    for item in errors:          # shutil.Error: [(src, dst, why)...]
        if isinstance(item, tuple):
            paths += [str(p) for p in item[:2]]
    return path_too_long_hint(paths, windows, long_paths) if paths else None


# ── text files of any encoding ──────────────────────────────────────────────────────────────────────────────────
# Files written on Windows are often in its ANSI code page (cp1252: "°" is the byte 0xb0), not UTF-8.

def decode_text(data: bytes) -> str:
    """The text of the bytes of a file: UTF-8 (a BOM dropped), else Windows' cp1252, else latin-1 (never fails)."""
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            pass
    return data.decode("latin-1")


def read_text_any(path: str | os.PathLike) -> str:
    """The text of a file written in UTF-8 or in Windows' cp1252 (see decode_text)."""
    with open(path, "rb") as f:
        return decode_text(f.read())


def to_utf8(path: str | os.PathLike) -> bool:
    """Rewrite a text file in UTF-8 when it is not (a BOM dropped too). True when it was rewritten."""
    with open(path, "rb") as f:
        data = f.read()
    try:
        data.decode("utf-8")
        if not data.startswith(b"\xef\xbb\xbf"):
            return False
    except UnicodeDecodeError:
        pass
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(decode_text(data))
    return True
