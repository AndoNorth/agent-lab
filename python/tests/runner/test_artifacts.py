import json
import time

import pytest
from fastapi.testclient import TestClient

from agent_runner.api import create_app
from agent_runner.artifacts import ArtifactError, ArtifactStore
from agent_runner.harness.fake import FakeHarness
from agent_runner.jobs import JobManager

from .conftest import PATCHES

KEY = "engine-key"
RUN = "run-STX-1-aaaaaaaa"

INVESTIGATION = """---
tag: backend
size: small
base_sha: 0123456789abcdef
candidates: [a, b]
---
Findings at `src/a.go:10`.
"""

SPEC = """---
factory:
  domains: [backend]
  profile: backend
  hot_reload: false
  needs: [docker-stack]
  validation: run the unit tests
---
# Spec
Do the thing.
"""


def decisions(**kw) -> str:
    base = {
        "destination": "ship the change",
        "decisions": [
            {
                "id": "d1",
                "title": "Where",
                "options": [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}],
                "recommended": "a",
            }
        ],
    }
    return json.dumps({**base, **kw})


@pytest.fixture
def store(tmp_path):
    return ArtifactStore(tmp_path)


def put(store, name="spec.md", content=SPEC, **kw):
    kw.setdefault("writer", "session")
    kw.setdefault("step", "shape")
    return store.put(RUN, name, content, **kw)


def test_a_write_makes_a_version_with_its_hash_size_step_and_job(store):
    first = put(store, job_id="job-1")
    second = put(store, content=SPEC + "more\n")

    assert (first.version, second.version) == (1, 2)
    assert first.sha256 != second.sha256 and first.size == len(SPEC.encode())
    assert (first.step, first.job_id, first.writer) == ("shape", "job-1", "session")
    listing = store.listing(RUN)
    assert listing[0]["name"] == "spec.md" and listing[0]["current"] == 2
    assert [v["version"] for v in listing[0]["versions"]] == [1, 2]


def test_an_old_version_is_kept_unchanged_and_current_is_the_latest(store):
    put(store)
    put(store, content=SPEC + "more\n")

    assert store.get(RUN, "spec.md", 1)[1] == SPEC
    assert store.get(RUN, "spec.md")[1] == SPEC + "more\n"
    with pytest.raises(ArtifactError) as err:
        store.get(RUN, "spec.md", 9)
    assert err.value.status == 404


def test_each_name_has_one_writer(store):
    with pytest.raises(ArtifactError) as err:
        put(store, name="answers.json", content='{"round":1,"answers":[]}')
    assert err.value.status == 403
    with pytest.raises(ArtifactError) as err:
        put(store, writer="engine")
    assert err.value.status == 403
    put(store, name="run.json", content='{"run_id":"x"}', writer="engine", step="end")


@pytest.mark.parametrize(
    "name", ["notes.md", "../spec.md", "spec.md.bak", "visual-.html", "visual-A.html"]
)
def test_a_name_off_the_allow_list_is_refused(store, name):
    with pytest.raises(ArtifactError) as err:
        put(store, name=name)
    assert err.value.status == 400


def test_a_visual_is_stored_and_listed(store):
    put(store, name="visual-flow-1.html", content="<svg></svg>")
    assert store.listing(RUN)[0]["name"] == "visual-flow-1.html"


def test_size_and_version_caps(store):
    with pytest.raises(ArtifactError) as err:
        put(store, content=SPEC + "x" * 300_000)
    assert err.value.status == 413
    for i in range(20):
        put(store, content=SPEC + str(i))
    with pytest.raises(ArtifactError) as err:
        put(store, content=SPEC + "again")
    assert err.value.status == 409


def test_the_run_token_is_redacted_before_the_content_is_stored(store):
    secret = "sk-ant-oat01-supersecret"
    record = put(store, content=SPEC + f"token {secret}\n", redact=(secret,))
    assert secret not in store.get(RUN, "spec.md")[1]
    assert record.size == len((SPEC + "token [redacted]\n").encode())


@pytest.mark.parametrize(
    ("name", "content", "needle"),
    [
        ("decisions.json", "not json", "not valid json"),
        ("decisions.json", decisions(decisions=[]), None),
        ("decisions.json", decisions(extra=1), "extra"),
        ("investigation.md", "no front matter", "front matter is missing"),
        ("investigation.md", INVESTIGATION.replace("size: small", "size: huge"), "size"),
        ("spec.md", SPEC.replace("profile: backend", "profile: mobile"), "profile"),
        ("spec.md", "---\ntitle: x\n---\nbody", "factory"),
    ],
)
def test_content_that_breaks_its_schema_is_refused_with_the_reason(store, name, content, needle):
    if needle is None:
        put(store, name=name, content=content)
        return
    with pytest.raises(ArtifactError) as err:
        put(store, name=name, content=content)
    assert err.value.status == 422 and any(needle in d for d in err.value.detail)
    assert store.listing(RUN) == []


def test_at_most_ten_decisions_may_be_open_and_a_recommendation_must_be_an_option(store):
    one = json.loads(decisions())["decisions"][0]
    many = [{**one, "id": f"d{i}"} for i in range(11)]
    with pytest.raises(ArtifactError, match="invalid_artifact"):
        put(store, name="decisions.json", content=decisions(decisions=many))
    with pytest.raises(ArtifactError):
        put(
            store,
            name="decisions.json",
            content=decisions(decisions=[{**one, "recommended": "zzz"}]),
        )
    put(
        store,
        name="decisions.json",
        content=decisions(decisions=[{**one, "id": str(i)} for i in range(10)]),
    )


def test_answers_need_an_option_or_text(store):
    bad = json.dumps({"round": 1, "answers": [{"decision_id": "d1"}]})
    with pytest.raises(ArtifactError):
        put(store, name="answers.json", content=bad, writer="engine", step="answer")
    ok = json.dumps(
        {
            "round": 1,
            "answers": [{"decision_id": "d1", "option_id": "a", "kept_recommendation": True}],
        }
    )
    put(store, name="answers.json", content=ok, writer="engine", step="answer")


def test_an_invalid_run_id_is_refused(store):
    with pytest.raises(ArtifactError) as err:
        store.listing("../etc")
    assert err.value.status == 400


def test_stale_runs_are_reported_and_never_deleted(store, tmp_path):
    put(store)
    manifest = tmp_path / "runs" / RUN / "manifest.json"
    data = json.loads(manifest.read_text())
    data["spec.md"][0]["at"] = time.time() - 100 * 86400
    manifest.write_text(json.dumps(data))
    put(store, name="run.json", content='{"a":1}', writer="engine", step="end")

    assert store.stale_runs(90) == []
    assert store.stale_runs(0.0001, now=time.time() + 100 * 86400) == [RUN]
    assert (tmp_path / "runs" / RUN / "spec.v1.md").exists()


@pytest.fixture
def client(settings, tmp_path):
    app = create_app(
        JobManager(settings, FakeHarness(PATCHES)),
        ArtifactStore(tmp_path / "art"),
        artifact_key=KEY,
    )
    with TestClient(app) as client:
        yield client


def write(client, name, content, key=KEY):
    return client.put(
        f"/artifacts/{RUN}/{name}",
        json={"content": content, "step": "answer"},
        headers={"X-Artifact-Key": key} if key else {},
    )


def test_the_engine_writes_and_anyone_on_the_network_reads(client):
    ok = write(client, "run.json", '{"run_id": "x"}')
    assert ok.status_code == 201 and ok.json()["version"] == 1 and ok.json()["writer"] == "engine"

    listing = client.get(f"/artifacts/{RUN}").json()["artifacts"]
    one = client.get(f"/artifacts/{RUN}/run.json").json()
    assert [a["name"] for a in listing] == ["run.json"]
    assert one["content"] == '{"run_id": "x"}' and one["sha256"]
    assert client.get(f"/artifacts/{RUN}/run.json?version=2").status_code == 404
    assert client.get(f"/artifacts/{RUN}/spec.md").status_code == 404


def test_the_write_needs_the_artifact_key_and_the_engine_name(client):
    assert write(client, "run.json", "{}", key=None).status_code == 403
    assert write(client, "run.json", "{}", key="wrong").status_code == 403
    assert write(client, "spec.md", SPEC).status_code == 403
    bad = write(client, "feedback.json", '{"gate": "nope"}')
    assert bad.status_code == 422 and bad.json()["error"] == "invalid_artifact"


def test_a_runner_with_no_key_set_refuses_every_write(settings, tmp_path):
    app = create_app(JobManager(settings, FakeHarness(PATCHES)), ArtifactStore(tmp_path / "a"))
    with TestClient(app) as client:
        assert write(client, "run.json", "{}", key="anything").status_code == 403
        assert write(client, "run.json", "{}", key="").status_code == 403


def test_artifacts_are_unavailable_without_a_store(settings):
    with TestClient(create_app(JobManager(settings, FakeHarness(PATCHES)))) as client:
        assert client.get(f"/artifacts/{RUN}").status_code == 503


def test_a_version_file_that_already_exists_is_never_overwritten(store, tmp_path):
    put(store)
    stray = tmp_path / "runs" / RUN / "spec.v2.md"
    stray.write_text("left behind")

    with pytest.raises(ArtifactError) as err:
        put(store, content=SPEC + "more\n")

    assert err.value.status == 409 and stray.read_text() == "left behind"
    assert [v["version"] for v in store.listing(RUN)[0]["versions"]] == [1]
