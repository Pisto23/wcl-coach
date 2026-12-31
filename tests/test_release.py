"""Release check: which release merging to master makes."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

import wcl_coach

SCRIPT = Path(__file__).resolve().parents[1] / ".github" / "scripts" / "release_version.py"
_spec = importlib.util.spec_from_file_location("release_version", SCRIPT)
rv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rv)


def test_higher_version_is_released():
    p = rv.plan("1.1.0", ["v1.0.0"])
    assert p == {"version": "1.1.0", "tag": "v1.1.0", "release": True, "prerelease": False, "latest": "v1.0.0"}
    assert rv.message(p) == "Merging to master publishes release v1.1.0 (latest: v1.0.0)."


def test_released_version_makes_no_release():
    p = rv.plan("1.0.0", ["v0.9.0", "v1.0.0"])
    assert not p["release"]
    assert "Bump __version__" in rv.message(p)


def test_first_release():
    p = rv.plan("1.0.0", [])
    assert p["release"] and p["latest"] is None
    assert "(the first one)" in rv.message(p)


def test_versions_compare_as_versions_not_text():
    assert rv.plan("1.10.0", ["v1.9.0", "v1.2.0"])["release"]
    with pytest.raises(ValueError, match="v1.10.0"):
        rv.plan("1.9.1", ["v1.10.0"])


def test_version_going_backwards_fails():
    with pytest.raises(ValueError, match="not higher than the latest release v1.2.0"):
        rv.plan("1.1.0", ["v1.0.0", "v1.2.0"])


def test_prerelease():
    p = rv.plan("1.1.0rc1", ["v1.0.0"])
    assert p["release"] and p["prerelease"]
    assert "pre-release v1.1.0rc1" in rv.message(p)
    assert rv.plan("1.1.0", ["v1.0.0", "v1.1.0rc1"])["release"]  # the final release comes after its rc


@pytest.mark.parametrize("version, hint", [("abc", "not a valid version"), ("v1.1.0", "'1.1.0'"),
                                           ("1.1.0-rc1", "'1.1.0rc1'")])
def test_invalid_or_unusual_spelling_fails(version, hint):
    with pytest.raises(ValueError, match=hint):
        rv.plan(version, ["v1.0.0"])


def test_tags_not_made_by_releases_are_ignored():
    assert rv.plan("1.1.0", ["v1.0.0", "vnext", "very-old"])["latest"] == "v1.0.0"


def test_version_is_read_from_the_package():
    assert rv.read_version() == wcl_coach.__version__


def test_github_outputs(tmp_path, monkeypatch, capsys):
    out, summary = tmp_path / "out", tmp_path / "summary"
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setattr(rv, "read_version", lambda: "1.1.0rc1")
    monkeypatch.setattr(rv, "release_tags", lambda: [])
    assert rv.main() == 0
    assert out.read_text().splitlines() == [
        "version=1.1.0rc1", "tag=v1.1.0rc1", "release=true", "prerelease=true", "latest=",
    ]
    assert "pre-release v1.1.0rc1" in summary.read_text()
    assert capsys.readouterr().out.startswith("::notice title=Release::")


def test_error_annotation(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    monkeypatch.setattr(rv, "read_version", lambda: "0.9.0")
    monkeypatch.setattr(rv, "release_tags", lambda: ["v1.0.0"])
    assert rv.main() == 1
    assert capsys.readouterr().out.startswith("::error file=wcl_coach/__init__.py,title=Version::")
