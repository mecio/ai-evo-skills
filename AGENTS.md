# Agent instructions

## Testing

Run tests after the implementation is complete. Run only the tests that cover the changed behavior and its directly affected integration boundaries. Do not run the full test suite.

## Known problematic use cases

Before implementing a feature or changing an existing workflow, review `.worklogs/problematic-use-cases/README.md` and the cases relevant to the affected behavior. Preserve their stated invariants and run their focused regression tests alongside the tests for the new behavior. If a change exposes another recurring failure mode, document it in that directory, link it from the index, and add a meaningful regression test when practical. Keep this check scoped to cases affected by the change.

## Catalog skill references

When core code needs to invoke or identify a project catalog command (`*-cmd-*`) or recipe (`*-recipe-*`), resolve its name through a project-owned mapping under `.ai-evo-prj/skills/config/`. Do not hardcode a catalog namespace or skill name in the core. Validate the mapped skill against the catalog and report a missing or invalid mapping explicitly. Keep catalog-specific names in the example catalog and its configuration; direct skill names supplied by a user are not core mappings.
