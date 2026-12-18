"""Vendor tool: make the license signing key and issue license keys (docs/LICENSING_PLAN.md L6).

NEVER ship this tool or the private key to a customer. The private key stays offline and backed up; if it leaks,
anyone can make keys, if it is lost, no new keys can be made for installed software.

  py tools/license_issue.py keygen [--key PATH]
      Makes the vendor key pair once and prints the public key to paste into
      central_manager/app/license/public_key.py.
  py tools/license_issue.py issue --tier medium --days 365 --customer "Name" [--machine AB12-CD34]
                                  [--extra EVIDENCE,ESSI] [--cameras 64] [--nodes 8|unlimited] [--key PATH]
      Prints a key and appends it to the register (CSV next to the private key).
  py tools/license_issue.py inspect <key>
      Decodes a key and checks it against the public key in the product (no private key needed).

Default private key: %USERPROFILE%\\.shah-nvr-vendor\\license_vendor_key.pem (or NVR_LICENSE_VENDOR_KEY).
"""

from __future__ import annotations

import argparse
import csv
import os
import secrets
import sys
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "central_manager"))

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

from app.license import codec, features, machine  # noqa: E402

DEFAULT_KEY = Path(os.environ.get("NVR_LICENSE_VENDOR_KEY")
                   or Path.home() / ".shah-nvr-vendor" / "license_vendor_key.pem")
REGISTER_FIELDS = ["issued_at", "serial", "customer", "tier", "issued", "valid_days", "expires", "machine",
                   "extra", "cameras", "nodes", "key"]


def load_private(path: Path) -> Ed25519PrivateKey:
    if not path.exists():
        sys.exit(f"No vendor key at {path}. Run 'keygen' once, or pass --key.")
    key = serialization.load_pem_private_key(path.read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        sys.exit(f"{path} is not an Ed25519 key")
    return key


def public_pem(key: Ed25519PrivateKey) -> str:
    return key.public_key().public_bytes(serialization.Encoding.PEM,
                                         serialization.PublicFormat.SubjectPublicKeyInfo).decode()


def cmd_keygen(args) -> None:
    path = Path(args.key)
    if path.exists():
        sys.exit(f"{path} already exists: a new key pair would make every issued key useless. Not overwritten.")
    path.parent.mkdir(parents=True, exist_ok=True)
    key = Ed25519PrivateKey.generate()
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption())
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(pem)
    print(f"Private key written to {path}\nBACK IT UP OFFLINE (two copies). Never put it in git or on a server.\n")
    print("Public key for central_manager/app/license/public_key.py:\n")
    print(public_pem(key))


def _register(path: Path, row: dict) -> Path:
    reg = path.with_name("issued_licenses.csv")
    new = not reg.exists()
    with reg.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=REGISTER_FIELDS)
        if new:
            w.writeheader()
        w.writerow(row)
    return reg


def cmd_issue(args) -> None:
    tier = features.TIER_BY_NAME.get(args.tier.lower())
    if tier is None or tier.id == features.TRIAL_ID:
        sys.exit("--tier must be small, medium or large")
    extra = [x.strip().upper() for x in (args.extra or "").split(",") if x.strip()]
    unknown = [x for x in extra if x not in features.BITS]
    if unknown:
        sys.exit(f"Unknown feature(s) {unknown}; known: {', '.join(features.BITS)}")
    nodes = 0
    if args.nodes:
        nodes = codec.NODES_UNLIMITED if args.nodes.lower() == "unlimited" else int(args.nodes)
        if not 0 < nodes < codec.NODES_UNLIMITED:
            sys.exit("--nodes must be 1-254 or 'unlimited'")
    if not 0 <= args.cameras <= 65535:
        sys.exit("--cameras must be 0-65535")
    mach = machine.parse_code(args.machine) if args.machine else b"\0\0\0\0"
    issued = date.fromisoformat(args.issued) if args.issued else date.today()
    payload = codec.Payload(tier=tier.id, serial=args.serial or secrets.randbelow(2**32 - 1) + 1, issued=issued,
                            valid_days=args.days, extra_features=features.to_bits(extra), cameras=args.cameras,
                            nodes=nodes, machine=mach)
    path = Path(args.key)
    text = codec.sign(payload, load_private(path))
    expires = payload.expires_at.date().isoformat() if payload.expires_at else "never"
    reg = _register(path, {
        "issued_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "serial": payload.serial,
        "customer": args.customer, "tier": tier.name, "issued": issued.isoformat(), "valid_days": args.days,
        "expires": expires, "machine": args.machine or "", "extra": ",".join(extra), "cameras": args.cameras,
        "nodes": args.nodes or "", "key": text})
    print(f"Customer : {args.customer}\nTier     : {tier.name}\nSerial   : {payload.serial}\n"
          f"Valid    : {issued.isoformat()} -> {expires}\nMachine  : {args.machine or 'any'}\n"
          f"Register : {reg}\n\n{text}")


def cmd_inspect(args) -> None:
    from app.license.public_key import public_key

    try:
        p = codec.verify(args.text, public_key())
    except codec.LicenseError as exc:
        sys.exit(f"NOT VALID: {exc.message}")
    tier = features.TIERS.get(p.tier)
    print(f"VALID (signed by the vendor key built into the product)\n"
          f"Tier     : {tier.name if tier else p.tier}\nSerial   : {p.serial}\nIssued   : {p.issued}\n"
          f"Expires  : {p.expires_at.date() if p.expires_at else 'never'}\n"
          f"Machine  : {machine.code_of(p.machine) if p.bound else 'any'}\n"
          f"Extra    : {', '.join(sorted(features.from_bits(p.extra_features))) or '-'}\n"
          f"Cameras  : {p.cameras or 'tier default'}\n"
          f"Nodes    : {'unlimited' if p.nodes == codec.NODES_UNLIMITED else (p.nodes or 'tier default')}")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("keygen")
    g.add_argument("--key", default=str(DEFAULT_KEY))
    i = sub.add_parser("issue")
    i.add_argument("--tier", required=True, help="small | medium | large")
    i.add_argument("--days", type=int, required=True, help="validity in days; 0 = never expires")
    i.add_argument("--customer", required=True)
    i.add_argument("--machine", help="machine code from the License page, e.g. AB12-CD34; omit = any machine")
    i.add_argument("--extra", help="comma-separated extra features on top of the tier")
    i.add_argument("--cameras", type=int, default=0, help="camera limit instead of the tier's")
    i.add_argument("--nodes", help="node limit instead of the tier's, or 'unlimited'")
    i.add_argument("--issued", help="issue date YYYY-MM-DD (default today)")
    i.add_argument("--serial", type=int, help="serial (default random)")
    i.add_argument("--key", default=str(DEFAULT_KEY))
    n = sub.add_parser("inspect")
    n.add_argument("text")
    args = ap.parse_args(argv)
    {"keygen": cmd_keygen, "issue": cmd_issue, "inspect": cmd_inspect}[args.cmd](args)


if __name__ == "__main__":
    main()
