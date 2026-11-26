---
name: grill-with-docs
description: Find the decisions a person has to make before a ticket can be built, by working the design tree against the product's own vocabulary and past decisions. Use when shaping a ticket into decisions.
---

Adapted from `grill-with-docs`, `grilling` and `domain-modeling` in Matt Pocock's skills (MIT, see `../LICENSE-mattpocock-skills`).
The interview is replaced by a reply: you cannot ask, so you put each question to the person as an open decision with a recommendation.

## Map the design tree

Every decision branches into the decisions that hang off it.
The frontier is every decision whose prerequisites are already settled, which means the questions you can put to the person now without guessing at answers you do not have.
Open the whole frontier in one round, at most ten decisions.
A decision that depends on one still open belongs in a later round, so keep it in `fog` until it is sharp enough to decide.

- Word each decision so that accepting your recommendation is the easy path, and give every option its trade-off.
- Find facts yourself. If a fact is in the repository, the investigation, `intent/` or `adr/`, read it and fold it in, and never ask the person for it.
- The decisions are the person's. Recommend, and never close one they did not answer.
- A round that follows answers reshapes the tree: close what was answered, fold it into the spec, and promote the fog that the answers made sharp.

## Use the product's own words

- Read `intent/` for what the product is for and its vocabulary.
- When the ticket uses a term that conflicts with that vocabulary, or an overloaded one, make the term a decision and propose the precise one.
- When the ticket says how something works and the code disagrees, make the contradiction a decision.
- Stress-test boundaries with a concrete scenario before you settle on an option.

## Record what is hard to reverse

Put a decision in `adr_candidates` only when all three are true: it is hard to reverse, it would surprise a reader without context, and it is a real trade-off between alternatives you can name.
Read `adr/` first, and do not propose what an ADR there already settled.
The factory does not write the ADR: a person does, once the spec is approved.

## Finished

The tree is done when the frontier is empty: every branch visited, nothing assumed silently.
The reply format, including `decisions.json`, comes with the task and is checked by the factory.
