import ast
from pathlib import Path

import pytest

from jira_tracker.acli import AcliError, ReadOnlyViolation, check_read_only, classify

from .conftest import fake_binary, runner

# Every acli write that exists today, taken from `acli jira workitem --help` and its subcommands, plus the commands
# that change the login or other products. None of them may reach the process.
WRITES = [
    ("jira", "workitem", "create", "--summary", "x", "--project", "STX", "--type", "Task"),
    ("jira", "workitem", "create-bulk", "--json", "items.json"),
    ("jira", "workitem", "edit", "--key", "STX-1", "--labels", "x"),
    ("jira", "workitem", "assign", "--key", "STX-1", "--assignee", "me"),
    ("jira", "workitem", "transition", "--key", "STX-1", "--status", "Done"),
    ("jira", "workitem", "delete", "--key", "STX-1"),
    ("jira", "workitem", "archive", "--key", "STX-1"),
    ("jira", "workitem", "unarchive", "--key", "STX-1"),
    ("jira", "workitem", "clone", "--key", "STX-1"),
    ("jira", "workitem", "link", "create", "--out", "STX-1", "--in", "STX-2"),
    ("jira", "workitem", "comment", "create", "--key", "STX-1", "--body", "hi"),
    ("jira", "workitem", "comment", "update", "--key", "STX-1", "--id", "1", "--body", "hi"),
    ("jira", "workitem", "comment", "delete", "--key", "STX-1", "--id", "1"),
    ("jira", "workitem", "watcher", "remove", "--key", "STX-1"),
    ("jira", "workitem", "attachment", "delete", "--id", "1"),
    ("jira", "project", "create", "--key", "X"),
    ("jira", "board", "delete", "--id", "1"),
    ("jira", "sprint", "create", "--name", "x"),
    ("jira", "filter", "delete", "--id", "1"),
    ("jira", "auth", "login"),
    ("jira", "auth", "logout"),
    ("auth", "logout"),
    ("confluence", "page", "create"),
    ("admin", "user", "delete"),
    ("rovodev", "run"),
    ("config", "gov-cloud"),
    (),
]

READS = [
    ("jira", "workitem", "view", "STX-1", "--json", "--fields", "summary,labels,customfield_10100"),
    ("jira", "workitem", "view", "STX-1"),
    ("jira", "workitem", "search", "--jql", 'project = STX AND labels = "x"', "--json"),
    (
        "jira",
        "workitem",
        "search",
        "--jql",
        "project = STX",
        "--limit",
        "50",
        "--fields",
        "key,summary",
    ),
]


@pytest.mark.parametrize("argv", WRITES, ids=lambda a: " ".join(a) or "no arguments")
def test_the_allowlist_rejects_every_write_and_everything_else(argv):
    with pytest.raises(ReadOnlyViolation):
        check_read_only(argv)


@pytest.mark.parametrize("argv", READS, ids=lambda a: " ".join(a)[:60])
def test_the_allowlist_accepts_the_two_read_commands(argv):
    check_read_only(argv)


@pytest.mark.parametrize(
    "argv",
    [
        ("jira", "workitem", "view"),  # no key
        ("jira", "workitem", "view", "stx-1"),  # not a key
        ("jira", "workitem", "view", "STX-1", "STX-2"),  # one key only
        ("jira", "workitem", "view", "STX-1", "--web"),  # opens a browser
        ("jira", "workitem", "view", "STX-1", "--json", "--json"),
        ("jira", "workitem", "view", "STX-1", "--fields"),  # a flag with no value
        ("jira", "workitem", "view", "STX-1", "--fields", "a b; rm -rf /"),
        ("jira", "workitem", "view", "STX-1", "--jql", "x"),  # a flag of the other command
        ("jira", "workitem", "view", "STX-1", "--fields=summary"),  # only the two-word form
        ("jira", "workitem", "search", "STX-1"),  # search takes no positional
        ("jira", "workitem", "search", "--limit", "0"),
        ("jira", "workitem", "search", "--limit", "10; id"),
        ("jira", "workitem", "search", "--web"),
        ("jira", "workitem", "search", "--jql", ""),
        ("jira", "workitem", "viewer", "STX-1"),  # a longer word is another command
    ],
    ids=str,
)
def test_a_read_command_with_a_bad_argument_is_rejected_too(argv):
    with pytest.raises(ReadOnlyViolation):
        check_read_only(argv)


@pytest.mark.parametrize("argv", WRITES[:12], ids=lambda a: " ".join(a))
def test_a_rejected_command_never_starts_a_process(tmp_path, argv):
    acli = runner(fake_binary(tmp_path, "echo '{}'"))

    with pytest.raises(ReadOnlyViolation):
        acli.run(*argv)

    assert not (tmp_path / "calls.log").exists()


def test_an_allowed_command_runs_the_binary_with_those_arguments_only(tmp_path):
    acli = runner(fake_binary(tmp_path, 'echo \'{"key": "STX-1"}\''))

    assert acli.run("jira", "workitem", "view", "STX-1", "--json") == '{"key": "STX-1"}\n'
    assert (tmp_path / "calls.log").read_text() == "jira workitem view STX-1 --json\n"


def test_acli_gets_no_secret_of_this_service(tmp_path, monkeypatch):
    monkeypatch.setenv("AIATM_INTEGRATION_KEY", "do-not-leak")
    monkeypatch.setenv("AIATM_FAKE_ACLI_JIRA_URL", "http://mock")
    acli = runner(fake_binary(tmp_path, "env"))

    seen = acli.run("jira", "workitem", "view", "STX-1")

    assert "do-not-leak" not in seen
    assert "AIATM_FAKE_ACLI_JIRA_URL=http://mock" in seen


def test_a_failing_acli_is_an_error_with_a_kind(tmp_path):
    acli = runner(fake_binary(tmp_path, "echo 'Error: issue does not exist (404)' >&2; exit 1"))

    with pytest.raises(AcliError) as err:
        acli.run("jira", "workitem", "view", "STX-9")

    assert err.value.kind == "not_found" and "404" in err.value.message


def test_a_slow_acli_times_out(tmp_path):
    acli = runner(fake_binary(tmp_path, "sleep 5"), timeout_s=0.2)

    with pytest.raises(AcliError) as err:
        acli.run("jira", "workitem", "view", "STX-1")

    assert err.value.kind == "timeout"


def test_a_missing_binary_is_unavailable(tmp_path):
    with pytest.raises(AcliError) as err:
        runner(str(tmp_path / "nope")).run("jira", "workitem", "view", "STX-1")

    assert err.value.kind == "unavailable"


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("Error: 429 Too Many Requests", "rate_limit"),
        ("the work item does not exist", "not_found"),
        ("Error: unauthorized, run acli jira auth login", "auth"),
        ("connection reset", "unavailable"),
    ],
)
def test_classify(text, kind):
    assert classify(text) == kind


def test_the_login_is_copied_privately_and_the_original_is_untouched(tmp_path):
    login = tmp_path / "ro-login"
    login.mkdir()
    (login / "jira_config.yaml").write_text("profiles: []\n")
    login.chmod(0o555)
    home = tmp_path / "home"
    try:
        acli = runner(
            fake_binary(tmp_path, "cat $HOME/.config/acli/jira_config.yaml"),
            login_dir=login,
            home=home,
        )
        copied = home / ".config" / "acli" / "jira_config.yaml"

        assert acli.run("jira", "workitem", "view", "STX-1") == "profiles: []\n"
        assert oct(copied.stat().st_mode & 0o777) == "0o600"
    finally:
        login.chmod(0o755)


def test_a_missing_login_stops_the_service_at_start(tmp_path):
    with pytest.raises(AcliError, match="no acli login"):
        runner("acli", login_dir=tmp_path / "absent", home=tmp_path / "home")


def test_only_the_runner_starts_processes():
    """The read-only rule has one home: no other module of the service can start a process or reach acli by itself."""
    package = Path(__file__).resolve().parents[2] / "jira_tracker"
    risky = {"subprocess", "os.system", "os.popen", "os.exec", "asyncio.create_subprocess"}
    offenders = []
    for path in package.glob("*.py"):
        if path.name == "acli.py":
            continue
        source = ast.unparse(ast.parse(path.read_text()))
        offenders += [f"{path.name}: {name}" for name in risky if name in source]
    assert offenders == []
