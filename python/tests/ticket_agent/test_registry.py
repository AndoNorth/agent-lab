from pathlib import Path

import pytest

from ticket_agent.registry import Registry, RegistryError, load, overlapping, spec_parts


def write(tmp_path, name, text):
    (tmp_path / name).write_text(text)


def test_both_files_load_as_ids_whether_strings_or_mappings(tmp_path):
    write(tmp_path, "domains.yaml", "domains:\n  - backend\n  - id: ui\n    description: web\n")
    write(tmp_path, "locks.yaml", "locks: []\n")

    registry = load(tmp_path)

    assert registry.domains == {"backend", "ui"} and registry.locks == frozenset()


def test_a_missing_file_declares_nothing(tmp_path):
    assert load(tmp_path) == Registry()


@pytest.mark.parametrize(
    "text",
    [
        "domains: backend\n",
        "other: []\n",
        "domains:\n  - id: a\n  - id: a\n",
        "domains:\n  - {x: 1}\n",
    ],
)
def test_a_malformed_file_is_refused_with_its_name(tmp_path, text):
    write(tmp_path, "domains.yaml", text)

    with pytest.raises(RegistryError, match="domains.yaml"):
        load(tmp_path)


def test_unknown_needs_block_and_unknown_domains_only_warn():
    registry = Registry(frozenset({"backend", "ui"}), frozenset({"docker-stack"}))
    ok = {"domains": ["backend"], "needs": ["docker-stack"]}
    odd = {"domains": ["backend", "x"], "needs": ["y"]}

    assert registry.problems(ok) == [] and registry.warnings(ok) == []
    assert registry.problems(odd) == ["unknown need y; the workspace declares docker-stack"]
    assert registry.warnings(odd) == [
        "domain x is not in the workspace registry (declares backend, ui); "
        "add it to domains.yaml to track overlaps by name"
    ]


def test_overlap_matches_unregistered_domains_by_name():
    others = [{"run_id": "a", "domains": ["i18n"]}]

    assert overlapping(["i18n"], others) == [{"run_id": "a", "domains": ["i18n"]}]


def test_overlap_lists_only_runs_that_share_a_domain():
    others = [
        {"run_id": "a", "domains": ["backend", "ui"]},
        {"run_id": "b", "domains": ["docs"]},
    ]

    assert overlapping(["backend", "db"], others) == [{"run_id": "a", "domains": ["backend"]}]
    assert overlapping([], others) == []


def test_a_spec_splits_into_its_factory_block_and_a_body_without_front_matter():
    factory, body = spec_parts("---\nfactory:\n  domains: [backend]\n---\n\n## Goal\n\nx\n")

    assert factory == {"domains": ["backend"]} and body == "## Goal\n\nx"


@pytest.mark.parametrize("content", ["## no front matter", "---\ntitle: x\n---\n\nbody"])
def test_a_spec_without_a_factory_block_is_refused(content):
    with pytest.raises(RegistryError):
        spec_parts(content)


def test_the_template_registry_declares_the_domains_the_fake_shaper_names_and_no_locks():
    template = Path(__file__).resolve().parents[3] / "workspace-template"

    registry = load(template)

    assert "backend" in registry.domains and registry.locks == frozenset()
    assert registry.problems({"domains": ["backend", "ui"], "needs": []}) == []
