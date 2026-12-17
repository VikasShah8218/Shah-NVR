#!/usr/bin/env python3
"""Verify a Shah-NVR evidence export (a package ZIP, or the folder it was unpacked into).

    python verify_export.py <package.zip | folder> [--public-key key.pem] [--fingerprint HEX]

Checks:
  1. manifest.sig is a valid Ed25519 signature of manifest.json, made by the key in public_key.pem
     (or by the key given with --public-key / the fingerprint given with --fingerprint);
  2. every file listed in manifest.json is present, with the listed size and SHA-256;
  3. no other file was added (besides this tool, README.txt and the key / signature files).
Prints VALID or NOT VALID with the reasons. Exit code: 0 valid, 1 not valid, 2 cannot read the input.

The signature only proves where the package came from if the key is the NVR's: compare the fingerprint printed here
with the one the NVR operator publishes (Shah-NVR Exports page), or pass --public-key / --fingerprint.

Needs Python 3.9+ and the `cryptography` package (pip install cryptography). Standard library otherwise.
This one file is the single source: Shah-NVR copies it into every package and into the desktop app unchanged.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import sys
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Callable, Iterator

FORMAT = "shah-nvr-evidence-export/1"
MANIFEST, SIGNATURE, PUBLIC_KEY = "manifest.json", "manifest.sig", "public_key.pem"
HELPERS = {MANIFEST, SIGNATURE, PUBLIC_KEY, "README.txt", "verify_export.py"}
CHUNK = 1024 * 1024


def canonical(manifest: dict) -> bytes:
    """The exact bytes that are signed: sorted keys, no spaces, UTF-8. manifest.json may be pretty-printed."""
    return json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def fingerprint(public_key_pem: bytes | str) -> str:
    """SHA-256 of the raw 32-byte Ed25519 public key, as 16 groups of 4 hex digits."""
    from cryptography.hazmat.primitives import serialization

    pem = public_key_pem.encode() if isinstance(public_key_pem, str) else public_key_pem
    raw = serialization.load_pem_public_key(pem).public_bytes(serialization.Encoding.Raw,
                                                              serialization.PublicFormat.Raw)
    digest = hashlib.sha256(raw).hexdigest().upper()
    return " ".join(digest[i:i + 4] for i in range(0, 64, 4))


def _norm_fp(value: str) -> str:
    return "".join(ch for ch in value.upper() if ch in "0123456789ABCDEF")


@dataclass
class Result:
    valid: bool = False
    problems: list[str] = field(default_factory=list)
    signature_ok: bool = False
    files_checked: int = 0
    files_listed: int = 0
    missing_parts: int = 0
    fingerprint: str = ""
    key_source: str = ""  # "package" or the --public-key file
    fingerprint_matched: bool = False  # the key matches the expected (published) fingerprint
    reference: str = ""
    package_id: str = ""
    created_by: str = ""
    period: str = ""

    def report(self) -> str:
        lines = ["VALID" if self.valid else "NOT VALID", ""]
        if self.package_id:
            lines += [f"Package    : {self.package_id}", f"Reference  : {self.reference or '-'}",
                      f"Created by : {self.created_by or '-'}", f"Period     : {self.period}"]
        lines.append(f"Files      : {self.files_checked} of {self.files_listed} checked")
        if self.missing_parts:
            lines.append(f"Not in package: {self.missing_parts} part(s) the NVR could not export (listed in manifest)")
        lines.append(f"Signature  : {'valid' if self.signature_ok else 'NOT valid'}")
        if self.fingerprint:
            lines.append(f"Key        : {self.fingerprint}")
            if self.fingerprint_matched:
                lines.append("             (matches the expected fingerprint)")
            elif self.key_source == "package":
                lines.append("             (key taken from the package: compare it with the NVR operator's published key)")
        if self.problems:
            lines += ["", "Problems:"] + [f"  - {p}" for p in self.problems]
        return "\n".join(lines)


class _Source:
    """Read files from a ZIP or a folder by their package path ("Cam_1/2026-07-17_0000-0100.mp4")."""

    def __init__(self, path: Path):
        self.path = path
        self.zip = zipfile.ZipFile(path) if path.is_file() else None
        if self.zip is None and not path.is_dir():
            raise FileNotFoundError(path)

    def names(self) -> set[str]:
        if self.zip is not None:
            return {i.filename for i in self.zip.infolist() if not i.is_dir()}
        return {p.relative_to(self.path).as_posix() for p in self.path.rglob("*") if p.is_file()}

    def _safe(self, name: str) -> str:
        pure = PurePosixPath(name)
        if pure.is_absolute() or ".." in pure.parts or "\\" in name:
            raise ValueError(f"unsafe path in manifest: {name}")
        return name

    def read(self, name: str) -> bytes | None:
        try:
            return b"".join(self.chunks(name))
        except (KeyError, FileNotFoundError):
            return None

    def size(self, name: str) -> int:
        name = self._safe(name)
        return self.zip.getinfo(name).file_size if self.zip is not None else (self.path / name).stat().st_size

    def chunks(self, name: str) -> Iterator[bytes]:
        name = self._safe(name)
        with (self.zip.open(name) if self.zip is not None else open(self.path / name, "rb")) as f:
            while chunk := f.read(CHUNK):
                yield chunk

    def close(self) -> None:
        if self.zip is not None:
            self.zip.close()


def _check_signature(result: Result, manifest: dict, signature: bytes | None, key_pem: bytes | None) -> None:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    if signature is None:
        result.problems.append(f"{SIGNATURE} is missing: the package is not signed")
        return
    if key_pem is None:
        result.problems.append(f"{PUBLIC_KEY} is missing and no --public-key was given")
        return
    try:
        key = serialization.load_pem_public_key(key_pem)
        if not isinstance(key, Ed25519PublicKey):
            raise ValueError("not an Ed25519 key")
        result.fingerprint = fingerprint(key_pem)
        key.verify(base64.b64decode(signature.strip(), validate=True), canonical(manifest))
        result.signature_ok = True
    except InvalidSignature:
        result.problems.append("the signature does not match manifest.json (manifest changed, or another key)")
    except (ValueError, TypeError) as exc:
        result.problems.append(f"cannot read the signature or key: {exc}")


def verify(path: str | Path, public_key: str | Path | None = None, expected_fingerprint: str | None = None,
           progress: Callable[[int, int], None] | None = None) -> Result:
    """Verify a package. `progress(done_bytes, total_bytes)` is called while hashing. Never raises for a bad package:
    the reasons are in Result.problems. Raises FileNotFoundError when `path` does not exist."""
    result = Result()
    source = _Source(Path(path))
    try:
        raw = source.read(MANIFEST)
        if raw is None:
            result.problems.append(f"{MANIFEST} is missing: this is not a Shah-NVR evidence package")
            return result
        try:
            manifest = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            result.problems.append(f"{MANIFEST} is not valid JSON: {exc}")
            return result
        if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
            result.problems.append(f"unknown manifest format (expected {FORMAT})")
            return result
        info = manifest.get("package") or {}
        result.package_id, result.reference = str(info.get("id") or ""), str(info.get("reference") or "")
        result.created_by = str(info.get("created_by") or "")
        result.period = f"{info.get('requested_start', '?')} -> {info.get('requested_end', '?')} (UTC)"
        result.missing_parts = len(manifest.get("missing_parts") or [])

        if public_key is not None:
            key_pem = Path(public_key).read_bytes()
            result.key_source = str(public_key)
        else:
            key_pem = source.read(PUBLIC_KEY)
            result.key_source = "package"
        _check_signature(result, manifest, source.read(SIGNATURE), key_pem)
        if expected_fingerprint and result.fingerprint:
            if _norm_fp(expected_fingerprint) == _norm_fp(result.fingerprint):
                result.fingerprint_matched = result.signature_ok
            else:
                result.signature_ok = False
                result.problems.append("the package was signed with a different key than the expected fingerprint")

        files = [f for f in manifest.get("files") or [] if isinstance(f, dict)]
        result.files_listed = len(files)
        present = source.names()
        listed = {str(f.get("path")) for f in files}
        for extra in sorted(present - listed - HELPERS):
            result.problems.append(f"extra file not in the manifest: {extra}")
        total = sum(int(f.get("size_bytes") or 0) for f in files)
        done = 0
        for f in files:
            name = str(f.get("path"))
            if name not in present:
                result.problems.append(f"missing file: {name}")
                continue
            try:
                if source.size(name) != int(f.get("size_bytes") or 0):
                    result.problems.append(f"size differs: {name}")
                    done += int(f.get("size_bytes") or 0)
                    continue
                digest = hashlib.sha256()
                for chunk in source.chunks(name):
                    digest.update(chunk)
                    done += len(chunk)
                    if progress:
                        progress(done, total)
            except ValueError as exc:
                result.problems.append(str(exc))
                continue
            if digest.hexdigest().lower() != str(f.get("sha256") or "").lower():
                result.problems.append(f"SHA-256 differs (file changed): {name}")
                continue
            result.files_checked += 1
        result.valid = result.signature_ok and not result.problems
        return result
    finally:
        source.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify a Shah-NVR evidence export package.")
    parser.add_argument("package", help="the package ZIP, or the folder it was unpacked into")
    parser.add_argument("--public-key", help="PEM file of the NVR's public key (instead of the one in the package)")
    parser.add_argument("--fingerprint", help="expected key fingerprint (as shown on the NVR's Exports page)")
    args = parser.parse_args(argv)
    try:
        import cryptography  # noqa: F401
    except ImportError:
        print("This tool needs the 'cryptography' package: pip install cryptography", file=sys.stderr)
        return 2
    try:
        result = verify(args.package, args.public_key, args.fingerprint)
    except (OSError, zipfile.BadZipFile) as exc:
        print(f"Cannot read {args.package}: {exc}", file=sys.stderr)
        return 2
    print(result.report())
    return 0 if result.valid else 1


if __name__ == "__main__":
    sys.exit(main())
