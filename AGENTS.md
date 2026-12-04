# Agent instructions

## Testing

Run tests after the implementation is complete. Run only the tests that cover the changed behavior and its directly affected integration boundaries. Do not run the full test suite.

## Catalog skill references

When core code needs to invoke or identify a project catalog command (`*-cmd-*`) or recipe (`*-recipe-*`), resolve its name through a project-owned mapping under `.ai-evo-prj/skills/config/`. Do not hardcode a catalog namespace or skill name in the core. Validate the mapped skill against the catalog and report a missing or invalid mapping explicitly. Keep catalog-specific names in the example catalog and its configuration; direct skill names supplied by a user are not core mappings.
