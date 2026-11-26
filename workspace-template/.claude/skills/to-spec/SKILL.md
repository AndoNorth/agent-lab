---
name: to-spec
description: Turn the ticket, the investigation and the answered decisions into a spec. No interview, only synthesis. Use when writing the spec of a shaped ticket.
---

Adapted from `to-spec` in Matt Pocock's skills (MIT, see `../LICENSE-mattpocock-skills`).
The spec is your reply, not a tracker issue: the factory stores it, shows it to a person and, once approved, hands it to the builder as its plan.

## Process

1. Explore the repository to understand the current state. Use the product's vocabulary from `intent/`, and respect the ADRs in `adr/` for the area you touch.
2. Pick the seam at which the change will be tested. Prefer an existing seam, and the highest one that works. The ideal number of seams is one.
3. Write the spec with the sections below, and fold in every answered decision. A decision nobody answered stays open, and the spec says which part it blocks.

## Sections

- **Problem Statement**: the problem from the user's perspective.
- **Solution**: the solution from the user's perspective.
- **User Stories**: a numbered list, each as "As an actor, I want a feature, so that benefit", covering every aspect of the change.
- **Implementation Decisions**: the modules built or changed, their interfaces, schema or contract changes, and the answered decisions. Do not name file paths or paste code: they go stale. The exception is a short snippet that states a decision more exactly than prose can, such as a state machine or a type shape.
- **Testing Decisions**: what a good test is here (external behaviour, never implementation details), which modules are tested, and the closest prior art in the repository.
- **Out of Scope**: what this spec leaves alone.
- **Further Notes**: anything else the builder needs.

## The factory block

The spec starts with front matter that holds a `factory` block.
Its `domains` must be listed in the workspace's `domains.yaml`, `needs` in `locks.yaml`, and `validation` is the strategy, not a test plan.
The exact reply format comes with the task and is checked by the factory, which refuses a spec with an unknown value.
