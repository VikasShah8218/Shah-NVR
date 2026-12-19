"""Which version of the product is running (docs/VERSIONING_PLAN.md).

Read once, at import: after a `git pull` without a restart the old code is still running, so the old version must
still be reported. Looked up from this file upwards, the nearest folder wins:
1. `BUILD.json` {"version", "commit", "built_at"}: release bundles and the desktop exe (no Git there);
2. `VERSION` + the commit, read from the `.git` files. `git` itself is not run: a service may run as another Windows
   user, and Git then refuses the folder ("dubious ownership").
Nothing found: 0.0.0 without a commit, and a warning. Never an error: the version must not stop the app.

The same file is in central_manager/utilities, media_node/utilities and nvr_desktop/app/core (the parts do not import
from each other). Change all three; central_manager/tests/test_version.py fails when they differ.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path

UNKNOWN = "0.0.0"
SEMVER = re.compile(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)")
COMMIT = re.compile(r"[0-9a-f]{7,64}")


@dataclass(frozen=True)
class Build:
    version: str = UNKNOWN
    commit: str | None = None  # 7 characters
    built_at: str | None = None  # bundles only

    @property
    def full(self) -> str:
        """`1.0.0+61c3017`: what programs send to each other."""
        return f"{self.version}+{self.commit}" if self.commit else self.version

    @property
    def label(self) -> str:
        """`1.0.0 (61c3017)`: what people read."""
        return f"{self.version} ({self.commit})" if self.commit else self.version


def _text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8-sig").strip()  # -sig: Windows editors may add a BOM
    except (OSError, UnicodeDecodeError):
        return None


def _short(commit: object) -> str | None:
    return commit[:7] if isinstance(commit, str) and COMMIT.fullmatch(commit) else None


def git_commit(folder: Path) -> str | None:
    """The checked-out commit of the repository in `folder`: branch, detached tag, packed refs or a worktree."""
    git = folder / ".git"
    if git.is_file():  # worktree: "gitdir: <path>"
        pointer = _text(git) or ""
        if not pointer.startswith("gitdir:"):
            return None
        git = folder / pointer.removeprefix("gitdir:").strip()
    head = _text(git / "HEAD")
    if not head:
        return None
    if not head.startswith("ref:"):
        return _short(head)
    ref = head.removeprefix("ref:").strip()
    common = _text(git / "commondir")  # a worktree keeps its branches in the main .git
    for base in (git, git / common) if common else (git,):
        if commit := _short(_text(base / ref)):
            return commit
        for line in (_text(base / "packed-refs") or "").splitlines():
            commit, _, name = line.partition(" ")
            if name == ref:
                return _short(commit)
    return None


def _from_bundle(text: str) -> Build | None:
    try:
        data = json.loads(text)
    except ValueError:
        return None
    version = data.get("version") if isinstance(data, dict) else None
    if not isinstance(version, str) or not SEMVER.fullmatch(version):
        return None
    built_at = data.get("built_at")
    return Build(version, _short(data.get("commit")), built_at if isinstance(built_at, str) else None)


def load(start: Path, levels: int = 4) -> Build:
    for folder in [start, *start.parents][:levels]:
        if (text := _text(folder / "BUILD.json")) and (build := _from_bundle(text)):
            return build
        if (text := _text(folder / "VERSION")) and SEMVER.fullmatch(text):
            return Build(text, git_commit(folder))
    return Build()


BUILD = load(Path(__file__).resolve().parent)


def log_version(logger: logging.Logger, name: str) -> None:
    logger.info("%s %s", name, BUILD.label)
    if BUILD.version == UNKNOWN:
        logger.warning("No VERSION or BUILD.json found: this copy cannot tell its version")
