import subprocess

import pytest

import engine_version


@pytest.mark.parametrize(
    ("described", "expected"),
    [
        ("v0.1.0-0-g1a2b3c4", "0.1.0"),
        ("v1.12.3-7-g1a2b3c4", "1.12.3+7.g1a2b3c4"),
        ("b850e9d", "0.0.0+gb850e9d"),
        ("", "0.0.0+unknown"),
        ("not a version", "0.0.0+unknown"),
    ],
)
def test_describe_output_becomes_a_semver_string(described, expected):
    assert engine_version.from_describe(described) == expected


@pytest.mark.parametrize(("given", "expected"), [("v2.0.1", "2.0.1"), ("v1.2.3", "1.2.3")])
def test_a_build_arg_wins_over_git_and_drops_a_leading_v(monkeypatch, tmp_path, given, expected):
    monkeypatch.setenv("SFCT_ENGINE_VERSION", given)
    assert engine_version.engine_version(tmp_path) == expected


def test_a_bare_v_build_arg_falls_back_to_git(monkeypatch, tmp_path):
    monkeypatch.setenv("SFCT_ENGINE_VERSION", "v")

    def git(*a):
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t", *a],
            cwd=tmp_path,
            check=True,
            capture_output=True,
        )

    git("init", "-q", "-b", "main")
    git("commit", "-q", "--allow-empty", "-m", "feat: one (#1)")
    git("tag", "v0.1.0")
    assert engine_version.engine_version(tmp_path) == "0.1.0"


def test_the_version_is_read_from_the_tags_of_a_checkout(monkeypatch, tmp_path):
    monkeypatch.delenv("SFCT_ENGINE_VERSION", raising=False)

    def git(*a):
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t", *a],
            cwd=tmp_path,
            check=True,
            capture_output=True,
        )

    git("init", "-q", "-b", "main")
    git("commit", "-q", "--allow-empty", "-m", "feat: one (#1)")
    assert engine_version.engine_version(tmp_path).startswith("0.0.0+g")
    git("tag", "v0.1.0")
    assert engine_version.engine_version(tmp_path) == "0.1.0"
    git("commit", "-q", "--allow-empty", "-m", "fix: two (#2)")
    assert engine_version.engine_version(tmp_path).startswith("0.1.0+1.g")


def test_no_git_and_no_build_arg_is_unknown_not_a_crash(monkeypatch, tmp_path):
    monkeypatch.delenv("SFCT_ENGINE_VERSION", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    assert engine_version.engine_version(tmp_path) == engine_version.UNKNOWN
