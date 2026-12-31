"""Which release a merge to master makes – shared by the PR check and the release job.

The version is only set in wcl_coach/__init__.py (pyproject.toml reads it from there). It is
compared with the v* tags of earlier releases:

- its tag exists already      -> no release, the version just wasn't bumped
- higher than every release   -> release v<version> once the PR is merged
- not higher than the latest  -> error, the version went backwards

In GitHub Actions the result goes to the step outputs (version, tag, release, prerelease, latest)
and the job summary.
"""
from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

from packaging.version import InvalidVersion, Version

ROOT = Path(__file__).resolve().parents[2]
INIT = ROOT / "wcl_coach" / "__init__.py"


def read_version(path: Path = INIT) -> str:
    """__version__ from the file, without importing the package (and its dependencies)."""
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "__version__" for t in node.targets):
            return ast.literal_eval(node.value)
    raise ValueError(f"no __version__ in {path.relative_to(ROOT)}")


def release_tags() -> list[str]:
    out = subprocess.run(["git", "tag", "--list", "v*"], cwd=ROOT, capture_output=True, text=True, check=True)
    return out.stdout.split()


def plan(version: str, tags: list[str]) -> dict:
    """What merging this version does, given the tags of earlier releases. ValueError if it can't be released."""
    try:
        v = Version(version)
    except InvalidVersion:
        raise ValueError(f"'{version}' is not a valid version – use e.g. 1.2.0 or 1.2.0rc1") from None
    if str(v) != version:
        raise ValueError(f"write the version as '{v}', not '{version}'")

    released: dict[Version, str] = {}
    for t in tags:
        try:
            released[Version(t[1:])] = t
        except InvalidVersion:
            continue  # a tag that wasn't made by a release
    tag = f"v{version}"
    latest = max(released, default=None)
    result = {"version": version, "tag": tag, "prerelease": v.is_prerelease,
              "latest": released[latest] if latest is not None else None}
    if tag in tags:
        return {**result, "release": False}
    if latest is not None and v <= latest:
        raise ValueError(f"version {version} is not higher than the latest release {released[latest]}")
    return {**result, "release": True}


def message(p: dict) -> str:
    if p["release"]:
        kind = "pre-release" if p["prerelease"] else "release"
        since = f" (latest: {p['latest']})" if p["latest"] else " (the first one)"
        return f"Merging to master publishes {kind} {p['tag']}{since}."
    return (f"{p['version']} is released already – merging makes no release. "
            "Bump __version__ in wcl_coach/__init__.py for a new one.")


def main() -> int:
    try:
        p = plan(read_version(), release_tags())
    except ValueError as e:
        print(f"::error file=wcl_coach/__init__.py,title=Version::{e}" if os.environ.get("GITHUB_ACTIONS") else e)
        return 1
    msg = message(p)
    print(f"::notice title=Release::{msg}" if os.environ.get("GITHUB_ACTIONS") else msg)
    if out := os.environ.get("GITHUB_OUTPUT"):
        with open(out, "a", encoding="utf-8") as f:
            for key in ("version", "tag", "release", "prerelease", "latest"):
                value = p[key]
                f.write(f"{key}={str(value).lower() if isinstance(value, bool) else value or ''}\n")
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as f:
            f.write(f"### Release\n\n{msg}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
