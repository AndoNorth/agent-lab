from pathlib import Path

import pytest
from ruamel.yaml import YAML

import targets
from targets import TargetError

TEXT = """
default: a
targets:
  - {id: a, name: A, kind: sandbox, base: main}
  - {id: b, name: B, project: g/p, mirror: b-mirror, workdirs: [".", "ui/app"], read_repos: [a], write: false}
"""


def test_shipped_registry_parses_and_ships_only_the_sandbox():
    reg = targets.load()

    assert reg.default == "sandbox"
    assert reg.get(None).id == "sandbox"
    assert [t.id for t in reg.targets] == ["sandbox"]


def test_a_deployment_file_replaces_the_shipped_registry(tmp_path, monkeypatch):
    deployment = tmp_path / "targets.yaml"
    deployment.write_text(TEXT)
    monkeypatch.setenv("SFCT_TARGETS_FILE", str(deployment))

    reg = targets.load()

    assert reg.default == "a"
    assert reg.get("b").project == "g/p"


def test_get_unknown_target_is_refused():
    with pytest.raises(TargetError, match="unknown target"):
        targets.parse(TEXT).get("nope")


def test_public_view_hides_project_and_mirror():
    pub = targets.parse(TEXT).get("b").public()

    assert pub == {
        "id": "b",
        "name": "B",
        "kind": "real",
        "workdirs": [".", "ui/app"],
        "write": False,
    }


@pytest.mark.parametrize(
    "bad",
    [
        "targets: []",
        "targets: [{id: 'Bad Id'}]",
        "targets: [{id: a, kind: weird}]",
        "targets: [{id: a, project: '../x'}]",
        "targets: [{id: a, mirror: 'a/b'}]",
        "targets: [{id: a}, {id: a}]",
        "default: z\ntargets: [{id: a}]",
        "targets: [{id: a, read_repos: [z]}]",
    ],
)
def test_invalid_registry_is_refused(bad):
    with pytest.raises(TargetError):
        targets.parse(bad)


@pytest.mark.parametrize(
    "ok,expected",
    [(None, ""), ("", ""), (".", ""), ("ui/app", "ui/app"), ("ui//app/", "ui/app")],
)
def test_workdir_is_normalised(ok, expected):
    assert targets.check_workdir(ok) == expected


@pytest.mark.parametrize(
    "bad", ["/etc", "~/x", "../x", "a/../b", "a\\b", "a b", "x" * 300, "-rf;ls"]
)
def test_workdir_rejects_escapes_and_odd_characters(bad):
    with pytest.raises(TargetError):
        targets.check_workdir(bad)


def test_resolve_workdir_requires_an_existing_directory_inside_the_checkout(tmp_path):
    (tmp_path / "ui").mkdir()
    (tmp_path / "file.txt").write_text("x")

    assert targets.resolve_workdir(tmp_path, "ui") == (tmp_path / "ui").resolve()
    assert targets.resolve_workdir(tmp_path, None) == tmp_path.resolve()
    with pytest.raises(TargetError, match="does not exist"):
        targets.resolve_workdir(tmp_path, "missing")
    with pytest.raises(TargetError, match="does not exist"):
        targets.resolve_workdir(tmp_path, "file.txt")


def test_resolve_workdir_refuses_a_symlink_out_of_the_checkout(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "link").symlink_to(outside)

    with pytest.raises(TargetError, match="leaves the repository"):
        targets.resolve_workdir(repo, "link")


def _ci_commands(ci: Path) -> tuple[str, ...]:
    """The run steps of CI's python and web jobs, each prefixed with the directory the job works in."""
    jobs = YAML(typ="safe").load(ci.read_text())["jobs"]
    commands = {
        job: [f"cd {job} && {step['run']}" for step in jobs[job]["steps"] if "run" in step]
        for job in ("python", "web")
    }
    # CI installs web dependencies in its setup-vp action, which is not a run step. A run's clone has none, so the
    # verify list installs them first.
    return (*commands["python"], "cd web && vp install", *commands["web"])


def test_agent_lab_layer_target_verifies_with_the_commands_ci_runs():
    # The layer's targets file must load in the engine, and its verify list must stay the python and web commands of
    # .github/workflows/ci.yml, so a change to either one is noticed.
    repo = Path(__file__).resolve().parents[3]

    reg = targets.load(repo / "workspaces" / "agent-lab" / "targets.yaml")

    assert reg.get(None).id == "agent-lab"
    assert reg.get("agent-lab").verify == _ci_commands(repo / ".github" / "workflows" / "ci.yml")


def test_verify_list_is_read_in_order_from_a_registry():
    reg = targets.parse("targets:\n  - {id: a, name: A, verify: [first, second]}\n")

    assert reg.get("a").verify == ("first", "second")


# Intent: GitHub issue #176, a target's mr templates are checked at load.
MR = "targets: [{id: a, mr: {%s}}]"


def test_an_mr_block_parses_with_its_defaults():
    t = targets.parse(
        MR
        % "title: '{type}({context}): [#{number}] {title}', default_type: fix, default_context: web, label_types: {bug: fix}"
    ).get("a")

    assert t.mr.title == "{type}({context}): [#{number}] {title}"
    assert t.mr.label_types == (("bug", "fix"),)


@pytest.mark.parametrize(
    "bad",
    [
        "title: '{nope}: {title}'",
        "title: '{title}', body_prefix: 'Closes {issue}.'",
        "title: '{title.x}'",
        "title: '{title:>9}'",
        "title: '{title'",
        "title: '{type}: {title}', default_context: web",
        "",
    ],
)
def test_an_mr_template_with_an_unknown_placeholder_is_refused(bad):
    with pytest.raises(TargetError):
        targets.parse(MR % bad)


def test_the_shipped_agent_lab_contexts_equal_this_repos_title_contexts():
    import title_check

    path = Path(targets.__file__).resolve().parent.parent / "workspaces/agent-lab/targets.yaml"

    mr = targets.load(path).get("agent-lab").mr

    assert list(mr.contexts) == title_check.load_contexts()
    assert list(mr.types) == title_check.TYPES


def test_a_default_context_or_type_the_repo_does_not_list_is_refused():
    base = "title: '({context}) {title}', default_context: %s, contexts: [web], %s"

    with pytest.raises(TargetError, match="mr.contexts"):
        targets.parse(MR % (base % ("nope", "default_type: fix")))
    with pytest.raises(TargetError, match="mr.types"):
        targets.parse(MR % (base % ("web", "default_type: bug, types: [fix]")))


# Intent (issue #174): a target may require a green base, and by default a red base only shows.
def test_a_target_requires_a_green_base_only_when_it_says_so():
    reg = targets.parse(
        "targets:\n  - {id: a, name: A}\n  - {id: b, name: B, baseline: {require_green: true}}\n"
    )

    assert reg.get("a").baseline_require_green is False
    assert reg.get("b").baseline_require_green is True
