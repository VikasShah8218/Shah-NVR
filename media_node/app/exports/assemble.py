"""Evidence export packages: build the ZIP on this node (docs/EVIDENCE_EXPORT_PLAN.md E1).

Central hands over the package once all its parts are exported: the parts on this node (EXPORTS_DIR/<job>/output.mp4)
and links (with a media token) to the parts on other nodes. Each part is copied into the ZIP (stored, no
compression: video does not compress; ZIP64 for big packages) while its SHA-256 is checked against central's value.
Then manifest.json and README.txt are added, the ZIP's own SHA-256 is reported and the local parts are removed.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import shutil
import time
import zipfile
from pathlib import Path

import httpx

from app.exports.service import EXPORT_DIR
from app.node.utils import CentralError, central, runtime
from settings.settings import settings

logger = logging.getLogger("node.exports.packages")
CHUNK = 1024 * 1024
REPORT_SECONDS = 3

README = """Shah-NVR evidence export
========================

Package   : {id}
Reference : {reference}
Exported  : {created_by}, {created_at} (UTC)
Period    : {start} -> {end} (UTC; this server's offset {offset})
Files     : {files} video file(s) in one folder per camera{missing}

manifest.json lists every file with its camera, start / end time, size and SHA-256 hash, the recording gaps of each
camera in the requested period, each camera's clock offset when it was last checked, and the custody steps (created,
each part exported by which node, assembled).
{signed}
To check that nothing was changed:
  1. Run the included tool (Python 3 + "pip install cryptography"):   python verify_export.py <this ZIP or folder>
     It checks the signature, every file's size and SHA-256, and that no file was added. Result: VALID / NOT VALID.
     Add --fingerprint "<key fingerprint>" to require the NVR's published key.
  2. Or by hand: compute the SHA-256 of each file (Windows: certutil -hashfile <file> SHA256; Linux / macOS:
     sha256sum <file>) and compare it with manifest.json.
The files are the original recording (no re-encoding) unless the manifest's "mode" says "compressed".
"""
SIGNED = """
manifest.sig is an Ed25519 signature of manifest.json made by the NVR's central server; public_key.pem is its public
key, fingerprint: {fingerprint}
Compare this fingerprint with the one the NVR operator publishes (Shah-NVR Exports page) to know the key is genuine.
"""
VERIFY_TOOL = Path(__file__).with_name("verify_export.py")  # identical copy of tools/verify_export.py (tests check)


class PackageCancelled(Exception):
    pass


def package_dir(package_id: str) -> Path:
    return EXPORT_DIR / f"pkg-{package_id}"


def readme(manifest: dict, signed: bool = True) -> str:
    p = manifest.get("package") or {}
    missing = manifest.get("missing_parts") or []
    return README.format(id=p.get("id"), reference=p.get("reference") or "-", created_by=p.get("created_by") or "-",
                         created_at=p.get("created_at"), start=p.get("requested_start"), end=p.get("requested_end"),
                         offset=p.get("server_utc_offset") or "", files=len(manifest.get("files") or []),
                         missing=(f"\nMissing   : {len(missing)} part(s) could not be exported (see manifest.json)"
                                  if missing else ""),
                         signed=SIGNED.format(fingerprint=(manifest.get("signature") or {}).get("key_fingerprint", "?"))
                         if signed else "\nThis package is NOT signed (central server older than E2).\n")


def _copy_into(zf: zipfile.ZipFile, name: str, chunks, expected: str | None, tick) -> int:
    """Write `chunks` as ZIP entry `name`; refuse it when the SHA-256 differs from central's value."""
    digest, size = hashlib.sha256(), 0
    with zf.open(name, "w", force_zip64=True) as dst:
        for chunk in chunks:
            dst.write(chunk)
            digest.update(chunk)
            size += len(chunk)
            tick(len(chunk))
    if expected and digest.hexdigest() != expected:
        raise RuntimeError(f"{name}: SHA-256 differs from the exported part (file changed or damaged)")
    return size


def _local_chunks(path: Path):
    with path.open("rb") as src:
        yield from iter(lambda: src.read(CHUNK), b"")


def _remote_chunks(client: httpx.Client, url: str):
    with client.stream("GET", url) as resp:
        if resp.status_code != 200:
            raise RuntimeError(f"the other node answered {resp.status_code} for a part")
        yield from resp.iter_bytes(CHUNK)


def build_zip(package: dict, report) -> tuple[Path, int, str]:
    """Runs in a worker thread. `report(done_bytes, total_bytes)` returns True when the package was cancelled."""
    files = package["files"]
    total = sum(int(f.get("size_bytes") or 0) for f in files) or 1
    folder = package_dir(str(package["id"]))
    folder.mkdir(parents=True, exist_ok=True)
    partial, final = folder / "package.partial.zip", folder / "package.zip"
    need = int(total * 1.05) + settings.EXPORT_MIN_FREE_BYTES
    if shutil.disk_usage(EXPORT_DIR).free < need:
        raise RuntimeError("Not enough free disk space on this node to build the package ZIP")
    done, last = [0], [time.monotonic()]

    def tick(n: int) -> None:
        done[0] += n
        if time.monotonic() - last[0] >= REPORT_SECONDS:
            last[0] = time.monotonic()
            if report(done[0], total):
                raise PackageCancelled()

    partial.unlink(missing_ok=True)
    with httpx.Client(timeout=httpx.Timeout(60, connect=10)) as client, \
            zipfile.ZipFile(partial, "w", zipfile.ZIP_STORED, allowZip64=True) as zf:
        for f in files:
            if f["local"]:
                source = EXPORT_DIR / str(f["job_id"]) / "output.mp4"
                if not source.is_file():
                    raise RuntimeError(f"{f['path']}: the exported part is missing on this node")
                chunks = _local_chunks(source)
            elif f.get("url"):
                chunks = _remote_chunks(client, f["url"])
            else:
                raise RuntimeError(f"{f['path']}: the node holding this part is unknown")
            _copy_into(zf, f["path"], chunks, f.get("sha256"), tick)
        signature, public_key = package.get("signature"), package.get("public_key_pem")
        signed = bool(signature and public_key)
        zf.writestr("manifest.json", json.dumps(package["manifest"], indent=2, ensure_ascii=False))
        if signed:  # E2: signed by central (the key never leaves central)
            zf.writestr("manifest.sig", signature + "\n")
            zf.writestr("public_key.pem", public_key)
        zf.writestr("README.txt", readme(package["manifest"], signed))
        if VERIFY_TOOL.is_file():
            zf.write(VERIFY_TOOL, "verify_export.py")
    digest = hashlib.sha256()
    for chunk in _local_chunks(partial):
        digest.update(chunk)
    os.replace(partial, final)
    (folder / "metadata.json").write_text(json.dumps({"name": package["zip_name"], "created": time.time()}),
                                          encoding="utf-8")
    return final, final.stat().st_size, digest.hexdigest()


async def package_tick() -> None:
    if runtime.node_id is None:
        return
    try:
        package = await central.package_claim(runtime.node_id)
    except CentralError as exc:
        logger.debug("Cannot claim package work: %s", exc)
        return
    if not package:
        return
    package_id = str(package["id"])
    loop = asyncio.get_running_loop()

    def report(done: int, total: int) -> bool:  # worker thread -> central through the event loop
        future = asyncio.run_coroutine_threadsafe(
            central.package_progress(package_id, runtime.node_id, min(99.0, done * 100 / total)), loop)
        try:
            return bool(future.result(timeout=30).get("cancelled"))
        except Exception:  # noqa: BLE001 - a missed progress report is not a failure; the lease covers 5 min
            return False

    try:
        logger.info("Package %s: building the ZIP (%d files)", package_id, len(package["files"]))
        _, size, digest = await asyncio.to_thread(build_zip, package, report)
        await central.package_complete(package_id, runtime.node_id, size, digest)
        for f in package["files"]:  # the parts now live in the ZIP
            if f["local"]:
                shutil.rmtree(EXPORT_DIR / str(f["job_id"]), ignore_errors=True)
        logger.info("Package %s ready (%s bytes)", package_id, size)
    except PackageCancelled:
        logger.info("Package %s cancelled", package_id)
        shutil.rmtree(package_dir(package_id), ignore_errors=True)
    except CentralError as exc:
        logger.warning("Package %s lost central contact: %s", package_id, exc)  # the lease runs out: claimed again
    except (OSError, RuntimeError, ValueError, httpx.HTTPError, zipfile.BadZipFile) as exc:
        logger.warning("Package %s failed: %s", package_id, exc)
        shutil.rmtree(package_dir(package_id), ignore_errors=True)
        try:
            await central.package_fail(package_id, runtime.node_id, str(exc))
        except CentralError:
            pass
