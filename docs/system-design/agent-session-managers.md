# Agent session managers

The engine starts agent sessions on an execution host through a dispatch channel (`docs/glossary.md`).
The session manager behind it is **herdr-core**, reached with `hc`, and the engine is built and tested against it.

Other agent servers can fill the same role, and some were tried before herdr-core was chosen: OpenHands, Orca and t3code.
They stay as alternatives, and herdr-core is one solution, not a requirement of the concept: a deployment that wants another one writes a harness for it (`docs/guides/adding-a-provider.md`) and the engine does not change.
The setup notes from those earlier trials are not kept; the git history has them.
