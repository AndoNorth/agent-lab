"""The AI workspace's domain and lock vocabulary, which an approved spec's `factory` block is checked against.

`domains.yaml` lists the domains a spec may name and `locks.yaml` the lock types it may need. Each file is a mapping
with one list, of ids or of mappings with an `id`, so a deployment can add a description or a mode beside the id.
"""

from dataclasses import dataclass, field
from pathlib import Path

from ruamel.yaml import YAML


class RegistryError(ValueError):
    """A registry file that does not load: the operator fixes the workspace, so the message names the file."""


@dataclass(frozen=True)
class Registry:
    domains: frozenset[str] = field(default_factory=frozenset)
    locks: frozenset[str] = field(default_factory=frozenset)

    def problems(self, factory: dict) -> list[str]:
        """What blocks a spec's `factory` block, one sentence each. An empty list means it is accepted.

        Only unknown locks block, because locks gate concurrency. Unknown domains are `warnings`."""
        found = []
        missing = sorted(set(factory.get("needs") or []) - self.locks)
        if missing:
            found.append(
                f"unknown need {', '.join(missing)}; the workspace declares {_listed(self.locks)}"
            )
        return found

    def warnings(self, factory: dict) -> list[str]:
        """What a reviewer should know about a spec's `factory` block without it blocking approval."""
        unknown = sorted(set(factory.get("domains") or []) - self.domains)
        if not unknown:
            return []
        return [
            f"domain {', '.join(unknown)} is not in the workspace registry (declares "
            f"{_listed(self.domains)}); add it to domains.yaml to track overlaps by name"
        ]


def _listed(values: frozenset[str]) -> str:
    return ", ".join(sorted(values)) if values else "none"


def _ids(path: Path, key: str) -> frozenset[str]:
    if not path.is_file():
        return frozenset()
    data = YAML(typ="safe").load(path.read_text()) or {}
    items = data.get(key) if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise RegistryError(f"{path.name} needs a `{key}` list")
    ids = [item.get("id") if isinstance(item, dict) else item for item in items]
    if not all(isinstance(i, str) and i for i in ids):
        raise RegistryError(f"{path.name}: every entry needs an id")
    if len(set(ids)) != len(ids):
        raise RegistryError(f"{path.name}: ids must be unique")
    return frozenset(ids)


def load(directory: str | Path) -> Registry:
    root = Path(directory)
    return Registry(_ids(root / "domains.yaml", "domains"), _ids(root / "locks.yaml", "locks"))


def overlapping(domains: list[str], others: list[dict]) -> list[dict]:
    """The other runs whose domains share one with this spec, each with the shared domains."""
    mine = set(domains)
    return [
        {"run_id": o["run_id"], "domains": sorted(mine & set(o["domains"]))}
        for o in others
        if mine & set(o["domains"])
    ]


def spec_parts(content: str) -> tuple[dict, str]:
    """The `factory` block and the body of a stored spec, the body without its front matter."""
    end = content.find("\n---", 4) if content.startswith("---\n") else -1
    if end < 0:
        raise RegistryError("the spec has no front matter")
    head = YAML(typ="safe").load(content[4:end]) or {}
    factory = head.get("factory") if isinstance(head, dict) else None
    if not isinstance(factory, dict):
        raise RegistryError("the spec has no factory block")
    return factory, content[end + 4 :].strip()
