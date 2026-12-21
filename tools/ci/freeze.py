"""Rewrite tools/ci/constraints.txt from the Python environment that runs this script (the dev env: workon nvr).

    py tools/ci/freeze.py

Run it after upgrading a library in the dev env, then commit the file (and the regenerated OpenAPI files, if the
upgrade changed them). Editable / local packages are left out. Tool pins that the dev env does not have (e.g. ruff) are
kept from the old file.
"""

import re
import subprocess
import sys
from pathlib import Path

FILE = Path(__file__).resolve().parent / "constraints.txt"
HEADER = """# Exact library versions for CI (pip install -c tools/ci/constraints.txt ...): the versions the code is developed
# and tested with, so a new release upstream cannot break CI or change the OpenAPI files by itself.
# Update after upgrading the dev environment: py tools/ci/freeze.py
"""


def name(line: str) -> str:
    return re.split(r"[=<>@ ]", line, maxsplit=1)[0].lower().replace("_", "-")


def main() -> None:
    frozen = subprocess.run([sys.executable, "-m", "pip", "freeze"], capture_output=True, text=True, check=True).stdout
    lines = [ln for ln in frozen.splitlines() if ln and not ln.startswith("-e") and "@ " not in ln]
    have = {name(ln) for ln in lines}
    old = FILE.read_text(encoding="utf-8").splitlines() if FILE.exists() else []
    kept = [ln for ln in old if ln and not ln.startswith("#") and name(ln) not in have]
    FILE.write_text(HEADER + "\n".join(lines + kept) + "\n", encoding="utf-8", newline="\n")
    print(f"{FILE}: {len(lines)} from this environment, {len(kept)} kept ({', '.join(kept) or 'none'})")


if __name__ == "__main__":
    main()
