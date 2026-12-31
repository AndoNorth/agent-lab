"""A spec's figures (docs/system-design/speccing-session.md, piece 7): the shaper writes a draw.io source, the engine
exports the image with the headless draw.io, keeps it under the store's size limit, and a person's note on a figure
sends it back to be redrawn."""

import dataclasses
import json
import stat
from pathlib import Path

import pytest

from agent_runner.artifacts import MAX_BYTES, ArtifactError, ArtifactStore, validate, writer_of
from agent_runner.figures import Exporter, FigureError
from agent_runner.harness import AdapterOutput
from agent_runner.spec import Spec

from .conftest import ROOT, write_out
from .test_shape_job import RUN, SPEC, job, run_shape, settle

# A figure of this repository's own design: real draw.io output, not a hand-made stand-in.
SOURCE = (ROOT / "docs/diagrams/09-spec-versions.drawio").read_text()


def rated(did: str) -> dict:
    return {
        "id": did,
        "title": f"Decide {did}",
        "options": [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}],
        "recommended": "a",
        "reason": "Matches src/app.py:12",
        "ratings": {"impact": 5, "undo_cost": 4, "uncertainty": 4},
        "status": "open",
        "answer": None,
    }


def draws(source: str, *, listed: bool = True, written: bool = True):
    """A session that writes one decision and the figure `flow`."""

    async def script(inp):
        body = {"destination": "Ship it", "decisions": [rated("d1")]}
        if listed:
            body["figures"] = [{"id": "flow", "title": "The flow"}]
        files = {"decisions.json": json.dumps(body), "spec.md": SPEC}
        if written:
            files["figure-flow.drawio"] = source
        write_out(inp, files)
        return AdapterOutput("done", "Done.")

    return script


def exporting(settings, how="fake"):
    return dataclasses.replace(settings, drawio_export=how)


def program(tmp_path: Path, body: str) -> str:
    """An export program as the engine runs it: `<program> <source> <image> <flags...>`."""
    path = tmp_path / "export.sh"
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return str(path)


async def test_the_engine_exports_a_drawn_figure_and_the_spec_names_the_pair(settings, store, sha):
    manager, _ = run_shape(exporting(settings), store, draws(SOURCE), None)
    result = await settle(manager, job(sha))

    assert result.outcome == "done"
    source, image = store.get(RUN, "figure-flow.drawio"), store.get(RUN, "figure-flow.drawio.svg")
    assert source[1] == SOURCE
    assert (source[0].writer, image[0].writer) == ("session", "engine")
    assert image[1].startswith("<?xml") and "<svg" in image[1]
    spec = Spec.model_validate_json(store.get(RUN, "spec.json")[1])
    assert [(f.id, f.source, f.image, f.changed) for f in spec.figures] == [
        ("flow", "figure-flow.drawio", "figure-flow.drawio.svg", False)
    ]
    assert result.artifacts[-1]["head"]["figures"] == ["flow"]


async def test_a_round_that_leaves_a_figure_alone_stores_it_once(settings, store, sha):
    manager, _ = run_shape(exporting(settings), store, draws(SOURCE), None)
    await settle(manager, job(sha))
    again = job(sha, job_id=f"{RUN}-shape-2", repo={"base": "main", "branch": "agent/shape-2"})
    await manager.start(again)
    from .conftest import finished

    assert (await finished(manager, again.job_id)).result.outcome == "done"

    versions = {e["name"]: e["current"] for e in store.listing(RUN)}
    assert versions["figure-flow.drawio"] == 1 and versions["figure-flow.drawio.svg"] == 1
    assert versions["spec.json"] == 2


async def test_a_figure_that_is_listed_but_not_written_is_refused_by_name(settings, store, sha):
    manager, _ = run_shape(exporting(settings), store, draws(SOURCE, written=False), None)
    result = await settle(manager, job(sha))

    assert result.outcome == "failed"
    assert "figure-flow.drawio: a figure is listed in decisions.json but it was not written" in (
        result.failure.message
    )


async def test_a_figure_written_but_not_listed_is_refused_and_told_how_to_list_it(
    settings, store, sha
):
    manager, _ = run_shape(exporting(settings), store, draws(SOURCE, listed=False), None)
    result = await settle(manager, job(sha))

    assert result.outcome == "failed"
    assert "does not list it: add it to `figures`" in result.failure.message


async def test_a_note_on_a_figure_must_be_answered_with_a_redraw(settings, store, sha):
    manager, _ = run_shape(exporting(settings), store, draws(SOURCE), None)
    await settle(manager, job(sha))
    body = {
        "round": 1,
        "answers": [],
        "figure_notes": [{"figure_id": "flow", "text": "show the retry path"}],
    }
    store.put(RUN, "answers.json", json.dumps(body), writer="engine", step="answer_decisions")

    # The same source after a note is refused: twice, so the job fails and names the note.
    manager, _ = run_shape(exporting(settings), store, draws(SOURCE), None)
    again = job(sha, job_id=f"{RUN}-shape-2", repo={"base": "main", "branch": "agent/shape-2"})
    await manager.start(again)
    from .conftest import finished

    result = (await finished(manager, again.job_id)).result
    assert result.outcome == "failed" and "show the retry path" in result.failure.message

    redrawn = SOURCE.replace(
        "<root>", "<root><mxCell id='retry' value='Retry' vertex='1' parent='1'/>", 1
    )
    manager, _ = run_shape(exporting(settings), store, draws(redrawn), None)
    third = job(sha, job_id=f"{RUN}-shape-3", repo={"base": "main", "branch": "agent/shape-3"})
    await manager.start(third)
    assert (await finished(manager, third.job_id)).result.outcome == "done"
    assert store.get(RUN, "figure-flow.drawio")[0].version == 2
    assert store.get(RUN, "figure-flow.drawio.svg")[0].version == 2
    spec = Spec.model_validate_json(store.get(RUN, "spec.json")[1])
    assert spec.figures[0].changed is True


def test_an_export_over_the_store_limit_is_exported_again_smaller(tmp_path):
    big = "x" * (MAX_BYTES + 10)
    export = program(
        tmp_path,
        'case "$*" in *--optimize-svg*) echo "<svg>ok</svg>" > "$2";; '
        f'*) echo "<svg>{big}</svg>" > "$2";; esac\n',
    )

    assert Exporter(export).export(SOURCE) == "<svg>ok</svg>\n"


def test_an_export_still_over_the_limit_is_refused_with_its_size(tmp_path):
    big = "x" * (MAX_BYTES + 10)
    export = program(tmp_path, f'echo "<svg>{big}</svg>" > "$2"\n')

    with pytest.raises(FigureError, match=r"over the 256 KiB limit even optimised"):
        Exporter(export).export(SOURCE)


def test_no_exporter_refuses_a_figure_and_says_why():
    with pytest.raises(FigureError, match="no figure exporter"):
        Exporter("").export(SOURCE)


def test_only_the_engine_writes_an_image_and_only_a_session_writes_a_source():
    assert writer_of("figure-flow.drawio") == "session"
    assert writer_of("figure-flow.drawio.svg") == "engine"
    assert writer_of("figure-Flow.drawio") is None


@pytest.mark.parametrize(
    ("name", "content", "why"),
    [
        ("figure-a.drawio", "<mxfile><diagram/></mxfile>", "no cells"),
        ("figure-a.drawio", "<svg/>", "starts with <mxfile>"),
        ("figure-a.drawio", '<!DOCTYPE x [<!ENTITY a "b">]><mxfile/>', "doctype"),
        ("figure-a.drawio.svg", "<html>", "not an svg"),
        ("figure-a.drawio.svg", "<svg><script>alert(1)</script></svg>", "no script"),
    ],
)
def test_a_figure_file_that_is_not_what_its_name_says_is_refused(name, content, why):
    with pytest.raises(ArtifactError) as err:
        validate(name, content)
    assert why in " ".join(err.value.detail)


def test_the_store_accepts_a_real_source_and_refuses_an_image_from_a_session(tmp_path):
    store = ArtifactStore(tmp_path)
    store.put("r", "figure-flow.drawio", SOURCE, writer="session", step="shape")
    with pytest.raises(ArtifactError) as err:
        store.put("r", "figure-flow.drawio.svg", "<svg/>", writer="session", step="shape")
    assert err.value.status == 403
