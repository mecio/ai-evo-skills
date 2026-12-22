# <namespace> AI entrypoint

Before working on the project, preserve existing changes and read only the project directives relevant to the
current task. Use the component map as an index and verify behavior against source code, manifests and tests.

Name every recipe `<namespace>-recipe-<name>`, every command `<namespace>-cmd-<name>` and every recipe-only
step `<namespace>-step-<name>`. Use complete skill names in planner calls and `uses` references. Pass only
`<name>` to `create command`, `create step` and `create recipe`;
do not add aliases for old recipe names.

Treat `skills/catalog/recipes/_steps` and `skills/catalog/recipes/_iterations` as recipe internals. Invoke and
plan only commands plus public or personal recipe entrypoints; internal artifacts are reached through `uses`.

When coordinating recipes, use `.ai-evo/bin/ai-evo-skills runtime recipe advance` with the planned recipe and ordered
result journal before executing each step. It evaluates conditions and resolves skipped outputs. Skip records
are not failures; stop on execution or runtime validation failures. See `.ai-evo/docs/recipe-runtime.md`.
The core validates entry inputs through the recipe schema and enforces declared `flow` area transitions.
Keep station phases, checkpoint order and final outputs in the project recipe. Route an adapter request
to that recipe through the project-owned `skills/config/conversation-routing.yaml` only when its managed
turns and gates are implemented.
