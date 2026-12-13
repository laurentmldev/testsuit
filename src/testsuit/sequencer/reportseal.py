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


"""Sealed run reports (SPEC section 11.2): a report, once written, can be shown to be the one the sequencer issued.

A seal is the last line of an HTML report, an HTML comment ``<!--tsq-seal {...}-->``: the SHA-256 of everything
before it, the run, when, and an Ed25519 signature by the sequencer's key over those (``alg: none`` without a key, when
signing is off). A zip export holds ``SEAL.json`` instead: the SHA-256 of each of its files, signed the same way.
Each seal is also recorded as issued (``storage.results/reports/issued.jsonl``). Verifying (``tsq report-verify``,
``POST /reports/verify``, the UI) checks the checksum, the signature, whether the key is this sequencer's and whether
it issued that report.

An embedded checksum alone only detects an accident: whoever edits the page can compute it again. The signature can
only be made with the sequencer's private key; the public key (``GET /reports/public-key``) and its fingerprint,
printed in each report, let anyone check it offline; the record of issued reports answers even without the key.
"""
from __future__ import annotations

import base64
import hashlib
import html
import json
import logging
import threading
import zipfile
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger(__name__)

MARK = "\n<!--tsq-seal "
END = "-->\n"
ZIP_SEAL = "SEAL.json"
CONTEXT = b"tsq-report-seal-v1\n"


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _canonical(seal: dict) -> bytes:
    return CONTEXT + json.dumps({k: v for k, v in seal.items() if k != "sig"}, sort_keys=True,
                                separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def fingerprint(raw_public: bytes) -> str:
    return "SHA256:" + base64.b64encode(hashlib.sha256(raw_public).digest()).decode().rstrip("=")


class Signer:
    """The sequencer's report key: made at first use (PEM, mode 600) unless signing is off or ``cryptography`` is
    missing (then reports carry their checksum only)."""

    def __init__(self, key_file: Path | None, sign: bool = True):
        self.key_file = key_file
        self.sign = sign
        self._key = None
        self._loaded = False
        self._lock = threading.Lock()

    def key(self):
        with self._lock:
            if self._loaded:
                return self._key
            self._loaded = True
            if not self.sign or self.key_file is None:
                return None
            try:
                from cryptography.hazmat.primitives import serialization
                from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
            except ImportError:
                log.warning("reports are not signed: the cryptography package is missing")
                return None
            if self.key_file.is_file():
                key = serialization.load_pem_private_key(self.key_file.read_bytes(), None)
                if not isinstance(key, Ed25519PrivateKey):
                    raise ValueError(f"{self.key_file}: not an Ed25519 private key")
            else:
                key = Ed25519PrivateKey.generate()
                self.key_file.parent.mkdir(parents=True, exist_ok=True)
                pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                        serialization.NoEncryption())
                self.key_file.touch(mode=0o600)
                self.key_file.write_bytes(pem)
                log.info(f"report signing key made: {self.key_file}")
            self._key = key
            return key

    def raw_public(self) -> bytes | None:
        key = self.key()
        if key is None:
            return None
        from cryptography.hazmat.primitives import serialization
        return key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)

    def public_pem(self) -> str | None:
        key = self.key()
        if key is None:
            return None
        from cryptography.hazmat.primitives import serialization
        return key.public_key().public_bytes(serialization.Encoding.PEM,
                                             serialization.PublicFormat.SubjectPublicKeyInfo).decode()

    def fingerprint(self) -> str | None:
        raw = self.raw_public()
        return fingerprint(raw) if raw else None

    def make(self, fields: dict) -> dict:
        """A seal of fields (sha256 or files, run...), signed when there is a key."""
        raw = self.raw_public()
        seal = {"v": 1, "alg": "Ed25519" if raw else "none", **fields, "at": _now()}
        if raw:
            seal["key"] = base64.b64encode(raw).decode()
            seal["fp"] = fingerprint(raw)
            seal["sig"] = base64.b64encode(self.key().sign(_canonical(seal))).decode()
        return seal


def seal_text(page: str, seal_fields: dict, signer: Signer) -> tuple[str, dict]:
    """The page with its seal as last line, and the seal."""
    body = page.encode("utf-8")
    seal = signer.make({**seal_fields, "sha256": hashlib.sha256(body).hexdigest()})
    return page + MARK + json.dumps(seal, separators=(",", ":"), ensure_ascii=False).replace("--", "-\\u002d") + END, seal


def seal_zip(path: Path, seal_fields: dict, signer: Signer) -> dict:
    """Add SEAL.json to a zip export: the SHA-256 of each of its files, signed."""
    files = {}
    with zipfile.ZipFile(path) as z:
        for info in z.infolist():
            if not info.is_dir() and info.filename != ZIP_SEAL:
                h = hashlib.sha256()
                with z.open(info) as f:
                    for chunk in iter(lambda: f.read(1 << 20), b""):
                        h.update(chunk)
                files[info.filename] = h.hexdigest()
    seal = signer.make({**seal_fields, "files": files,
                        "sha256": hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()})
    with zipfile.ZipFile(path, "a") as z:
        z.writestr(ZIP_SEAL, json.dumps(seal, indent=1, ensure_ascii=False))
    return seal


def _check_signature(seal: dict) -> bool | None:
    """True or False for a signed seal, None when it carries no signature."""
    if seal.get("alg") != "Ed25519" or not seal.get("sig") or not seal.get("key"):
        return None
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError:
        return None
    try:
        key = Ed25519PublicKey.from_public_bytes(base64.b64decode(seal["key"]))
        key.verify(base64.b64decode(seal["sig"]), _canonical(seal))
        return fingerprint(base64.b64decode(seal["key"])) == seal.get("fp")
    except (InvalidSignature, ValueError, TypeError):
        return False


def verify_bytes(data: bytes) -> dict:
    """What a report's seal says: {sealed, intact, signed, signature_ok, sha256, seal, problems}; ``intact``: its
    contents are those sealed; ``signature_ok``: the seal was signed by the key it names (None: not signed)."""
    out: dict = {"sealed": False, "intact": False, "signed": False, "signature_ok": None, "sha256": None,
                 "seal": None, "problems": []}
    if data[:4] == b"PK\x03\x04":
        import io
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
            seal = json.loads(z.read(ZIP_SEAL))
        except (zipfile.BadZipFile, KeyError, ValueError):
            out["problems"].append("a zip without a seal (SEAL.json)")
            return out
        out.update(sealed=True, seal=seal, sha256=seal.get("sha256"))
        names = {i.filename for i in z.infolist() if not i.is_dir() and i.filename != ZIP_SEAL}
        expected = seal.get("files") or {}
        for name in sorted(names | set(expected)):
            if name not in expected:
                out["problems"].append(f"{name}: added after the seal")
            elif name not in names:
                out["problems"].append(f"{name}: removed after the seal")
            elif hashlib.sha256(z.read(name)).hexdigest() != expected[name]:
                out["problems"].append(f"{name}: changed after the seal")
        if hashlib.sha256(json.dumps(expected, sort_keys=True).encode()).hexdigest() != seal.get("sha256"):
            out["problems"].append("the list of files of the seal does not match its checksum")
        out["intact"] = not out["problems"]
    else:
        text = data.decode("utf-8", "replace")
        at = text.rfind(MARK)
        if at < 0:
            out["problems"].append("no seal: not a sealed testsuit report, or its last line was removed")
            return out
        try:
            seal = json.loads(text[at + len(MARK):].rstrip().removesuffix("-->"))
        except ValueError:
            out["problems"].append("its seal does not read")
            return out
        body = text[:at].encode("utf-8")
        sha = hashlib.sha256(body).hexdigest()
        out.update(sealed=True, seal=seal, sha256=seal.get("sha256"))
        if sha != seal.get("sha256"):
            out["problems"].append("its contents changed after the seal")
        out["intact"] = not out["problems"]
    sig = _check_signature(out["seal"])
    out["signed"] = sig is not None
    out["signature_ok"] = sig
    if sig is False:
        out["problems"].append("its signature is not valid")
        out["intact"] = False
    return out


class Reports:
    """The sequencer's sealed reports: its signer and the record of what it issued."""

    def __init__(self, key_file: Path | None, registry: Path | None, sign: bool = True):
        self.signer = Signer(key_file, sign)
        self.registry = registry
        self._lock = threading.Lock()

    @classmethod
    def of(cls, config) -> Reports:
        return cls(config.signing_key, config.storage_path("results") / "reports" / "issued.jsonl", config.reports.sign)

    def _record(self, seal: dict, kind: str, name: str = "") -> None:
        if self.registry is None:
            return
        entry = {"sha256": seal.get("sha256"), "run": seal.get("run"), "sections": seal.get("sections"),
                 "at": seal.get("at"), "kind": kind, **({"plan": seal["plan"]} if seal.get("plan") else {}),
                 **({"name": name} if name else {})}
        with self._lock:
            self.registry.parent.mkdir(parents=True, exist_ok=True)
            with open(self.registry, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def issued(self, sha256: str | None) -> dict | None:
        if not sha256 or self.registry is None or not self.registry.is_file():
            return None
        with open(self.registry, encoding="utf-8") as f:
            for line in f:
                if sha256 in line:
                    try:
                        entry = json.loads(line)
                    except ValueError:
                        continue
                    if entry.get("sha256") == sha256:
                        return entry
        return None

    def verifier_html(self) -> str:
        """The standalone verifier (``verify.html``): one page that checks a report in a browser, with no server nor
        network, this sequencer's fingerprint filled in."""
        page = (Path(__file__).parent / "verify.html").read_text(encoding="utf-8")
        return page.replace("__TSQ_FINGERPRINT__", html.escape(self.signer.fingerprint() or ""))

    def integrity_note(self) -> str:
        fp = self.signer.fingerprint()
        how = ("Check it without any server in the standalone verifier (<code>verify.html</code>, given by the sequencer: "
               "Verify a report) or with <code>tsq report-verify --offline &lt;file&gt;</code>. "
               "Any change to this file breaks its seal.")
        if fp:
            return (f'<div class="integrity">This report is sealed: signed by the sequencer\'s key '
                    f"<code>{html.escape(fp)}</code>. {how}</div>")
        return f'<div class="integrity">This report is sealed with its checksum (not signed). {how}</div>'

    def seal_page(self, page: str, run_id: str, sections: str = "", kind: str = "page") -> str:
        sealed, seal = seal_text(page, {"run": run_id, "sections": sections}, self.signer)
        self._record(seal, kind)
        return sealed

    def seal_plan(self, page: str, plan: str, sections: str = "") -> str:
        """Seal the test plan of a test definition (SPEC section 5.2.2): ``plan`` names it, ``<workspace>:<path>``."""
        sealed, seal = seal_text(page, {"plan": plan, "sections": sections}, self.signer)
        self._record(seal, "plan")
        return sealed

    def seal_file(self, path: Path, run_id: str, sections: str = "") -> dict:
        """Seal an export written on disk (an HTML file or a zip)."""
        fields = {"run": run_id, "sections": sections}
        if path.suffix == ".zip":
            seal = seal_zip(path, fields, self.signer)
        else:
            sealed, seal = seal_text(path.read_text(encoding="utf-8"), fields, self.signer)
            path.write_text(sealed, encoding="utf-8")
        self._record(seal, "export", path.name)
        return seal

    def verify(self, data: bytes) -> dict:
        """verify_bytes, and whether this sequencer signed and issued it: {..., ours, issued}."""
        out = verify_bytes(data)
        seal = out.get("seal") or {}
        fp = self.signer.fingerprint()
        out["ours"] = bool(fp and seal.get("fp") == fp) if out["signed"] else None
        out["issued"] = self.issued(out.get("sha256")) if out["intact"] else None
        out["fingerprint"] = fp
        return out
