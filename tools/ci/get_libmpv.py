"""Download libmpv-2.dll into nvr_desktop/bin/ (Windows CI, for the desktop QML smoke test).

    py tools/ci/get_libmpv.py

Same source as nvr_desktop/README.md ("libmpv"): the newest mpv-dev-x86_64 build of zhongfly/mpv-winbuild. That project
publishes daily and deletes old builds, so a fixed URL would break; CI caches the DLL instead. Does nothing when the DLL
is already there.
"""

import json
import os
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TARGET = ROOT / "nvr_desktop" / "bin" / "libmpv-2.dll"
API = "https://api.github.com/repos/zhongfly/mpv-winbuild/releases/latest"


def main() -> None:
    if TARGET.exists():
        print(f"{TARGET} already present")
        return
    headers = {"User-Agent": "ci"}
    if os.environ.get("GITHUB_TOKEN"):  # CI on GitHub: a higher API rate limit than anonymous
        headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    with urllib.request.urlopen(urllib.request.Request(API, headers=headers), timeout=60) as r:
        release = json.load(r)
    asset = next(a for a in release["assets"]
                 if a["name"].startswith("mpv-dev-x86_64-") and "-v3-" not in a["name"] and a["name"].endswith(".7z"))
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / asset["name"]
        print(f"downloading {asset['browser_download_url']}")
        urllib.request.urlretrieve(asset["browser_download_url"], archive)
        # Windows' own tar (libarchive) opens .7z; it is always present on Windows 10+ and on CI Windows images.
        subprocess.run([r"C:\Windows\System32\tar.exe", "-xf", str(archive), "-C", str(TARGET.parent),
                        "libmpv-2.dll"], check=True)
    if not TARGET.exists():
        sys.exit("libmpv-2.dll not found in the archive")
    print(f"{TARGET} ({TARGET.stat().st_size // 1_000_000} MB) from {release['tag_name']}")


if __name__ == "__main__":
    main()
