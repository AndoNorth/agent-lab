# Run pipelines on the Start page

## Sub-features

- The Pipeline select lists the runnable pipelines of `GET /webhook/targets` (`pipelines`), with `default_pipeline` chosen.
- With one pipeline the select does not show, and an untouched select sends no `pipeline`, so a plain start request is unchanged.
- Choosing a pipeline sends `pipeline` in the start request, and the run's view carries that pipeline.
- A repo whose registry entry names a `pipeline` preselects it, and the start request still names none, so the wrapper applies it.
- The page has no horizontal scroll at 390px.

## How to get to it (user POV)

Open the Start page on a stack whose workspace defines several runnable pipelines.
The Budget card shows a Pipeline select above the budget presets.

## Driving it with Playwright

`verify.spec.ts`, the journey "Run pipelines: Start offers the pipelines the workspace defines, and the chosen one starts the run".
It compares the select with the targets route, catches the start request, and reads the run's pipeline from the API.
It skips itself on a stack that offers one pipeline and on the JIRA tracker.

## Gotchas

- Select by the label `Pipeline`.
- The mock stack reads pipelines from `workspace-template/pipelines` through `SFCT_PIPELINES_DIR`.
- The run is left at the decisions gate and cancelled at the end, because an open run keeps its ticket busy.

## Spec template and auto mode

- A pipeline with a shaping phase makes the Start page show a Spec template select (the targets route's `spec_templates`, the pipeline's own `spec_template` chosen) and an Auto mode checkbox. A pipeline without one shows neither.
- An untouched template select sends no `spec_template`. A picked one sends it, and auto mode sends `auto_spec: true`. The run's `pipeline.spec_template` is what the session follows.
- Journey: "Spec templates: Start offers a template and auto mode for a shaping pipeline, and the run keeps what was chosen".
