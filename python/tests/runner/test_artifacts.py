import json
import time

import pytest
from fastapi.testclient import TestClient

from agent_runner.api import create_app
from agent_runner.artifacts import ArtifactError, ArtifactStore, validate
from agent_runner.harness.fake import FakeHarness
from agent_runner.jobs import JobManager
from agent_runner.spec import Option, Proposed, Ratings, SpecFactory, render_md
from agent_runner.spec import build as build_spec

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


def test_the_run_list_names_each_run_with_stored_artifacts_for_the_metrics_rebuild(client):
    """Story #190: the wrapper rebuilds metrics.db from every run the store holds."""
    assert client.get("/artifacts").json() == {"runs": []}
    write(client, "run.json", '{"run_id": "x"}')
    events = write(client, "workspace-events.json", "[]")
    assert events.status_code == 201 and events.json()["writer"] == "engine"
    assert client.get("/artifacts").json() == {"runs": [RUN]}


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


# --- spec.json: the contract of docs/system-design/speccing-session.md (Interactive speccing, piece 1) ----------------

FACTORY = SpecFactory(domains=["ticket-agent"], profile="backend", validation="run the unit tests")


def proposal(n: int, impact: int, undo: int, unc: int, **kw) -> Proposed:
    """A shaper decision for an invented hook-dispatcher ticket, with two options and a recommendation."""
    return Proposed(
        id=f"d{n}",
        title=f"Decision {n}",
        ratings=Ratings(impact=impact, undo_cost=undo, uncertainty=unc),
        options=[
            Option(id="a", label="Option A", tradeoffs="Simple."),
            Option(id="b", label="Option B", tradeoffs="Fair."),
        ],
        recommended="a",
        reason="The existing dispatcher does it this way.",
        **kw,
    )


def spec_of(decisions: list[Proposed], **kw):
    kw.setdefault("version", 1)
    kw.setdefault("parent", None)
    return build_spec(
        decisions,
        template="decision-cards",
        destination="pipeline",
        summary="Add a retry budget to the hook dispatcher.",
        factory=FACTORY,
        **kw,
    )


def spec_json(spec) -> str:
    return spec.model_dump_json(exclude_none=True)


def test_the_cut_asks_exactly_the_decisions_at_or_above_the_floor_and_at_most_ten():
    # 24 decisions: scores 50 down to 4. Twelve score at or above the floor of 12.
    ratings = (
        [(5, 5, 5)] * 2 + [(4, 3, 3)] * 4 + [(3, 2, 2)] * 6 + [(2, 2, 1)] * 6 + [(1, 2, 2)] * 6
    )
    decisions = [proposal(i + 1, *r) for i, r in enumerate(ratings)]

    cut = {d.id: d for d in spec_of(decisions).decisions}
    asked = [d for d in cut.values() if d.tier == "ask" and d.status == "open"]
    held = [d for d in cut.values() if d.status == "held"]

    assert len(asked) == 10 and len(held) == 2
    assert {d.id for d in asked} == {f"d{i}" for i in range(1, 11)}
    assert {d.id for d in held} == {"d11", "d12"}
    assert all(d.tier == "agent" and d.answer == "a" for d in cut.values() if d.score < 12)
    assert cut["d1"].score == 50 and cut["d1"].rank == 1 and cut["d24"].score == 4


def test_a_ticket_with_three_meaningful_decisions_asks_three():
    decisions = [proposal(1, 5, 4, 4), proposal(2, 4, 3, 3), proposal(3, 3, 3, 3)] + [
        proposal(i, 1, 1, 2) for i in range(4, 9)
    ]
    spec = spec_of(decisions)
    assert [d.id for d in spec.decisions if d.status == "open"] == ["d1", "d2", "d3"]
    assert spec.counts.model_dump() == {"asked": 3, "agent": 5, "fact": 0, "reopened": 0}


def test_ties_break_by_decision_id_not_text_order():
    spec = spec_of([proposal(10, 3, 2, 2), proposal(2, 3, 2, 2)])
    assert [(d.id, d.rank) for d in sorted(spec.decisions, key=lambda d: d.rank)] == [
        ("d2", 1),
        ("d10", 2),
    ]


def test_a_must_ask_decision_is_asked_whatever_its_score_and_takes_a_place_first():
    low_adr = proposal(30, 1, 1, 1, reverses=True)
    decisions = [proposal(i, 5, 5, 5) for i in range(1, 11)] + [low_adr]
    cut = {d.id: d for d in spec_of(decisions).decisions}

    assert cut["d30"].tier == "ask" and cut["d30"].status == "open" and cut["d30"].rank == 1
    assert cut["d10"].status == "held"
    assert spec_of(decisions).blocking() == ["d30"]


def test_the_approaches_decision_is_placed_before_other_must_ask_decisions():
    decisions = [proposal(1, 5, 5, 5, touches=True), proposal(2, 1, 1, 1, approaches=True)]
    assert [d.id for d in sorted(spec_of(decisions).decisions, key=lambda d: d.rank)] == [
        "d2",
        "d1",
    ]


def test_a_fact_sits_outside_the_cut():
    fact = Proposed(
        id="d9",
        title="Language",
        fact=True,
        ratings=Ratings(impact=5, undo_cost=5, uncertainty=1),
        answer="Python",
        citation="python/ticket_agent/workflows.py:17",
    )
    spec = spec_of([fact, proposal(1, 3, 3, 3)])
    got = {d.id: d for d in spec.decisions}
    assert got["d9"].tier == "fact" and got["d9"].rank is None and got["d9"].status == "closed"
    assert spec.counts.fact == 1 and spec.counts.asked == 1


def test_a_stored_spec_round_trips_and_its_versions_chain(store):
    first = spec_of([proposal(1, 5, 4, 4), proposal(2, 1, 1, 2)])
    put(store, "spec.json", spec_json(first), writer="engine")
    second = spec_of([proposal(1, 5, 4, 4)], version=2, parent=1)
    put(store, "spec.json", spec_json(second), writer="engine")

    assert [v["version"] for v in store.listing(RUN)[0]["versions"]] == [1, 2]
    assert json.loads(store.get(RUN, "spec.json", 1)[1])["decisions"][1]["tier"] == "agent"
    with pytest.raises(ArtifactError) as err:
        put(store, "spec.json", spec_json(spec_of([proposal(1, 5, 4, 4)])), writer="engine")
    assert err.value.status == 409
    with pytest.raises(ArtifactError) as err:
        put(store, "spec.json", spec_json(first), writer="session")
    assert err.value.status == 403


def mutate(**edits):
    """The stored form of a cut spec with a decision edited, to drive each refusal."""
    data = json.loads(spec_json(spec_of([proposal(1, 5, 4, 4), proposal(2, 1, 1, 2)])))
    which = edits.pop("which", 0)
    for k, v in edits.items():
        if v is None:
            data["decisions"][which].pop(k, None)
        else:
            data["decisions"][which][k] = v
    return json.dumps(data)


@pytest.mark.parametrize(
    ("which", "edit", "message"),
    [
        (0, {"options": []}, "at least two options"),
        (0, {"recommended": None}, "recommendation"),
        (0, {"reason": ""}, "needs a reason"),
        (1, {"options": []}, "at least two options"),
        (1, {"recommended": None}, "recommendation"),
        (1, {"reason": ""}, "needs a reason"),
        (1, {"touches": True}, "must-ask mark"),
        (1, {"answer": "b"}, "recommendation as the answer"),
        (0, {"score": 3}, "score must be"),
        (
            0,
            {"ratings": {"impact": 6, "undo_cost": 4, "uncertainty": 4}},
            "less than or equal to 5",
        ),
        (0, {"status": "closed"}, "answer and who gave it"),
    ],
)
def test_the_contract_refuses_a_decision_that_breaks_its_rules(store, which, edit, message):
    with pytest.raises(ArtifactError) as err:
        put(store, "spec.json", mutate(which=which, **edit), writer="engine")
    assert err.value.status == 422
    assert message in " ".join(err.value.detail)


def test_a_fact_with_no_citation_is_refused(store):
    fact = Proposed(
        id="d9",
        title="Language",
        fact=True,
        ratings=Ratings(impact=2, undo_cost=3, uncertainty=1),
        answer="Python",
        citation="python/x.py:1",
    )
    data = json.loads(spec_json(spec_of([fact])))
    data["decisions"][0]["citation"] = " "
    with pytest.raises(ArtifactError) as err:
        put(store, "spec.json", json.dumps(data), writer="engine")
    assert "needs a citation" in " ".join(err.value.detail)


def test_a_must_ask_decision_is_not_closed_by_the_agent():
    data = json.loads(spec_json(spec_of([proposal(1, 5, 4, 4, reverses=True)])))
    data["decisions"][0].update(status="closed", answer="a", answered_by="agent")
    with pytest.raises(ArtifactError) as err:
        validate("spec.json", json.dumps(data))
    assert "only in auto mode" in " ".join(err.value.detail)
    data["decisions"][0]["answered_by"] = "person"
    validate("spec.json", json.dumps(data))


def test_counts_and_version_lineage_are_checked():
    data = json.loads(spec_json(spec_of([proposal(1, 5, 4, 4)])))
    with pytest.raises(ArtifactError):
        validate("spec.json", json.dumps({**data, "counts": {**data["counts"], "asked": 2}}))
    with pytest.raises(ArtifactError):
        validate("spec.json", json.dumps({**data, "version": 2}))


def test_the_rendered_spec_md_carries_the_factory_block_implement_reads():
    spec = spec_of(
        [proposal(1, 1, 1, 2), proposal(2, 5, 4, 4)],
        requirements=["A hook that fails 3 times is parked."],
    )
    md = render_md(spec)
    validate("spec.md", md)
    assert "## Requirements\n\n- A hook that fails 3 times is parked." in md
    assert "**Decision 1**: Option A (agent" in md and "Decision 2" not in md
