# Agent instructions

## Testing

Run tests after the implementation is complete. Run only the tests that cover the changed behavior and its directly affected integration boundaries. Do not run the full test suite.

## Known problematic use cases

Before implementing a feature or changing an existing workflow, review `.worklogs/problematic-use-cases/README.md` and the cases relevant to the affected behavior. Preserve their stated invariants and run their focused regression tests alongside the tests for the new behavior. If a change exposes another recurring failure mode, document it in that directory, link it from the index, and add a meaningful regression test when practical. Keep this check scoped to cases affected by the change.

## Catalog skill references

When core code needs to invoke or identify a project catalog command (`*-cmd-*`) or recipe (`*-recipe-*`), resolve its name through a project-owned mapping under `.ai-evo-prj/skills/config/`. Do not hardcode a catalog namespace or skill name in the core. Validate the mapped skill against the catalog and report a missing or invalid mapping explicitly. Keep catalog-specific names in the example catalog and its configuration; direct skill names supplied by a user are not core mappings.

## One route per workflow station

Every command exposed by Discord, CLI, Codex, Claude, or another adapter that starts, advances, resumes, or completes a project workflow station must resolve the project-owned mapping and invoke that station's recipe. The recipe owns command order, typed inputs and outputs, pauses, resumes, and checkpoints. Do not implement a parallel catalog-command sequence in an adapter or the core for the same station. The core transports the request, checks identity, authorization, gates, session and attempt, and presents the result through the active adapter; the project catalog owns the station flow.

Model interactive turns as phases of the same recipe with schema-validated inputs and outputs and a stable pending session and attempt. Never use an adapter command to skip recipe steps or gates. When fixing one adapter route, check the other entrypoints for that station. Apply the same rule and repair parallel paths when working on another station. Add focused adapter-to-core-to-recipe tests and preserve the direct recipe path. Core service commands that do not execute a station, such as help, status, and context selection, remain core operations.
