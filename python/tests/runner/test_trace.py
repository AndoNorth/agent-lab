import json

from agent_runner.trace import (
    MAX_ARG_CHARS,
    MAX_RESULT_CHARS,
    Redactor,
    TraceEntry,
    TraceSink,
    read_trace,
)


def call(**kw) -> TraceEntry:
    return TraceEntry(
        kind="tool_call",
        tool="Read",
        category="read",
        summary="Read a.py",
        args={"file_path": "a.py"},
        **kw,
    )


def test_the_sink_numbers_and_stamps_entries_and_returns_the_seq():
    sink = TraceSink(clock=lambda: 12.3456)

    first = sink(call())
    second = sink(
        TraceEntry(kind="tool_result", tool="Read", summary="ok", result="body", ok=True, ref=first)
    )

    assert (first, second) == (1, 2)
    assert [(e.seq, e.ts, e.ref) for e in sink.entries] == [(1, 12.346, None), (2, 12.346, 1)]
    assert sink.tool_calls == 1


def test_arguments_and_results_are_truncated_and_summaries_made_one_line():
    sink = TraceSink()

    sink(
        TraceEntry(
            kind="tool_call",
            tool="Write",
            summary="Write\n  a.py  now",
            args={"content": "x" * 5000, "n": 3},
        )
    )
    sink(TraceEntry(kind="tool_result", result="y" * 9000, ok=True))

    call_entry, result_entry = sink.entries
    assert call_entry.summary == "Write a.py now"
    assert (
        len(call_entry.args["content"]) < MAX_ARG_CHARS + 40
        and "more characters" in call_entry.args["content"]
    )
    assert call_entry.args["n"] == "3"
    assert len(result_entry.result) < MAX_RESULT_CHARS + 40


def test_secrets_are_redacted_by_value_and_by_shape_everywhere_in_an_entry():
    sink = TraceSink(redact=Redactor(["ghp_thisisthegittokenvalue"]))

    sink(
        TraceEntry(
            kind="tool_call",
            summary="Bash: echo ghp_thisisthegittokenvalue",
            args={
                "command": "curl -H 'Authorization: Bearer abcdefghijklmnop12345' sk-ant-api03-abcdefgh"
            },
        )
    )
    sink(
        TraceEntry(
            kind="tool_result", result="token=github_pat_11AAAAAAAAAAAAAAAAAAAA_xyz", ok=True
        )
    )

    blob = json.dumps([e.model_dump() for e in sink.entries])
    for secret in (
        "ghp_thisisthegittokenvalue",
        "abcdefghijklmnop12345",
        "sk-ant-api03",
        "github_pat_11AAAA",
    ):
        assert secret not in blob
    assert "***" in blob and "Bearer ***" in blob


def test_a_short_secret_is_not_redacted_because_it_would_blank_ordinary_text():
    assert Redactor(["abc"])("abc def") == "abc def"


def test_the_trace_is_appended_to_a_file_as_it_grows_and_a_cut_line_is_skipped(tmp_path):
    path = tmp_path / "job" / "trace.jsonl"
    sink = TraceSink(path)

    sink(call())
    assert [e.seq for e in read_trace(path)] == [1]
    sink(call())
    with path.open("a") as handle:
        handle.write('{"seq": 3, "kind": "tool_ca')

    assert [e.seq for e in read_trace(path)] == [1, 2]
    assert read_trace(tmp_path / "missing.jsonl") == []


def test_entries_past_the_cap_are_counted_but_not_stored(monkeypatch):
    monkeypatch.setattr("agent_runner.trace.MAX_ENTRIES", 2)
    sink = TraceSink()

    seqs = [sink(call()) for _ in range(4)]

    assert seqs == [1, 2, 3, 4] and len(sink.entries) == 2
