"""Make SATARK_PASSWORD_HASH for central's .env (docs/ESSI-Service-doc/51_FIELD_STREAMS_PLAN.md §8.2).

    py tools/field_password.py            # asks for the password (not echoed)

Put the printed line in central_manager/.env. Only the hash is stored; give the password itself to the Satark team
for their relay (VMS_RELAY_USERNAME / VMS_RELAY_PASSWORD), never in a committed file.
"""

import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "central_manager"))

from app.satark.auth import hash_password  # noqa: E402


def main() -> None:
    password = getpass.getpass("Satark relay password: ")
    if len(password) < 12:
        sys.exit("Use at least 12 characters.")
    if getpass.getpass("Again: ") != password:
        sys.exit("The two entries differ.")
    print(f"SATARK_PASSWORD_HASH={hash_password(password)}")


if __name__ == "__main__":
    main()
