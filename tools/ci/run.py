"""One entry point for every automatic check, so a laptop and every CI server run exactly the same commands.

    py tools/ci/run.py <step> [<step> ...]      e.g.  py tools/ci/run.py version lint central
    py tools/ci/run.py local                    every step that needs no database (run before pushing)

Steps
    version     VERSION is a valid version and CHANGELOG.md has its heading; with --tag v1.2.3, the tag matches VERSION
    lint        ruff (real errors only, see ruff.toml)
    central     central_manager tests
    node        media_node tests
    desktop     nvr_desktop tests (the QML smoke runs only when nvr_desktop/bin/libmpv-2.dll exists)
    web         nvr_client unit tests, lint, type check and build (needs `npm ci` first)
    openapi     regenerates the OpenAPI files and web API types; fails if they differ from the committed ones
    migrations  central migrations from zero on the EMPTY PostgreSQL in DATABASE_URL; the result must equal the models
    secrets     secret scan of the whole git history (needs the gitleaks binary on PATH; false positives: .gitleaksignore)
    audit       known security holes in the installed Python libraries (pip-audit) and the web libraries (npm audit)

The CI files only install tools and call this script; the checks themselves live here.
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PY = sys.executable
NPM = shutil.which("npm") or "npm"


def run(cmd: list[str], cwd: Path = ROOT, env: dict | None = None) -> subprocess.CompletedProcess:
    where = cwd.relative_to(ROOT) if cwd.is_relative_to(ROOT) else cwd
    print(f"\n$ {' '.join(cmd)}    (in {where})", flush=True)
    result = subprocess.run(cmd, cwd=cwd, env={**os.environ, **(env or {})})
    if result.returncode:
        raise SystemExit(f"FAILED ({result.returncode}): {' '.join(cmd)}")
    return result


def step_version(tag: str | None) -> None:
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise SystemExit(f"VERSION must look like 1.2.3, found {version!r}")
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    if not re.search(rf"^## \[{re.escape(version)}\]", changelog, re.M):
        raise SystemExit(f"CHANGELOG.md has no '## [{version}]' heading")
    if tag and tag != f"v{version}":
        raise SystemExit(f"tag {tag} does not match VERSION {version} (expected v{version})")
    print(f"version {version} OK" + (f", tag {tag} OK" if tag else ""))


def step_lint() -> None:
    run([PY, "-m", "ruff", "check", "."])


def pytest(folder: str) -> None:
    run([PY, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=ROOT / folder)


def step_web() -> None:
    web = ROOT / "nvr_client"
    run([NPM, "test"], cwd=web)
    run([NPM, "run", "lint"], cwd=web)
    run([NPM, "run", "build"], cwd=web)


def step_openapi() -> None:
    run([PY, "tools/export_openapi.py"])
    run([NPM, "run", "gen:api"], cwd=ROOT / "nvr_client")
    paths = ["nvr_client/openapi", "nvr_client/src/api"]
    # Content only: CRLF vs LF (Windows checkout vs generated file) is not a change.
    diff = ["git", "--no-pager", "diff", "--ignore-cr-at-eol"]
    changed = subprocess.run([*diff, "--name-only", "--", *paths], cwd=ROOT,
                             capture_output=True, text=True, check=True).stdout.strip()
    new = subprocess.run(["git", "ls-files", "--others", "--exclude-standard", "--", *paths], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout.strip()
    changed = "\n".join(x for x in (changed, new) if x)
    if changed:
        subprocess.run([*diff, "--stat", "--", *paths], cwd=ROOT)
        raise SystemExit("The API changed but the OpenAPI files / web API types were not regenerated:\n"
                         f"{changed}\nFix: py tools/export_openapi.py, then cd nvr_client && npm run gen:api, commit.")
    print("OpenAPI files and web API types are up to date")


def step_migrations() -> None:
    if not os.environ.get("DATABASE_URL", "").startswith("postgres"):
        raise SystemExit("migrations needs DATABASE_URL pointing at an EMPTY PostgreSQL test database")
    # In a copy: aerich may write its model state into the newest migration file, and the repo must stay untouched.
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "central_manager"
        shutil.copytree(ROOT / "central_manager", copy, ignore=shutil.ignore_patterns("__pycache__", "data", ".env"))
        run([PY, "-m", "aerich", "upgrade"], cwd=copy)
        run([PY, str(ROOT / "tools" / "ci" / "check_schema.py")], cwd=copy)


def step_secrets() -> None:
    gitleaks = shutil.which("gitleaks")
    if not gitleaks:
        raise SystemExit("secrets needs the gitleaks binary on PATH")
    run([gitleaks, "git", ".", "--redact", "--no-banner", "--gitleaks-ignore-path", ".gitleaksignore"])


def step_audit() -> None:
    failed = []
    for cmd, cwd in (([PY, "-m", "pip_audit", "--skip-editable"], ROOT),
                     ([NPM, "audit", "--omit=dev", "--audit-level=high"], ROOT / "nvr_client")):
        try:
            run(cmd, cwd=cwd)
        except SystemExit as e:
            failed.append(str(e))
    if failed:
        raise SystemExit("\n".join(failed))


LOCAL = ["version", "lint", "central", "node", "desktop", "web", "openapi"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("steps", nargs="+", choices=[*LOCAL, "migrations", "secrets", "audit", "local"])
    parser.add_argument("--tag", help="release tag being built (version step)")
    args = parser.parse_args()
    steps = [s for name in args.steps for s in (LOCAL if name == "local" else [name])]
    for name in steps:
        print(f"\n===== {name} =====", flush=True)
        {
            "version": lambda: step_version(args.tag),
            "lint": step_lint,
            "central": lambda: pytest("central_manager"),
            "node": lambda: pytest("media_node"),
            "desktop": lambda: pytest("nvr_desktop"),
            "web": step_web,
            "openapi": step_openapi,
            "migrations": step_migrations,
            "secrets": step_secrets,
            "audit": step_audit,
        }[name]()
    print(f"\nALL OK: {', '.join(steps)}")


if __name__ == "__main__":
    main()
