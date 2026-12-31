# Spec template: decision cards

The default. It reads as a stack of cards, the way a person is asked to decide in Infinitary: the answer first, then the decisions that need them.

## What the spec holds

- **Answer first.** The spec's summary leads, in a few sentences: what will be built and what is still open.
- **Decisions as cards.** Each decision that needs a person is a card with its options. A card holds:
  - a tradeoff for each option, on named qualities where high is better (such as ship fast, maintainability, reliability), a few words in each cell;
  - a tag on the recommended option and on the option that is as built;
  - one line of reasoning, which the view folds away until it is opened;
  - a write-in, which the view offers on every asked decision.
- **A figure for each part that has a flow, a state or a layout**, as a `visual` on the decision it explains.
- **The rest.** Every small decision the agent settles is kept in the full list behind the cards, with its reason, so a person can review and reopen it.

## How it maps to `spec.json`

| Template part | Field |
| ------------- | ----- |
| the answer | `summary` |
| a card | a `decision` with `options`, `recommended`, `reason` and `ratings` |
| a tradeoff cell | an option's `tradeoff` |
| a figure | `figures`, or a decision's `visual` |

The template changes how the shaping session composes the decisions and never the contract: `spec.json` is the same as for any other template, so the steps after shaping do not read the template.
