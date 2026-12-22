# Component map

Document project components, their responsibilities, public APIs and canonical paths. Keep this file
informative: source code, manifests and tests remain authoritative.

| Need | Owner | Where to inspect |
| --- | --- | --- |
| Validate a recipe request from any adapter | Core `RecipeEntry` | `.ai-evo/docs/recipe-runtime.md` and the recipe input schema |
| Advance steps and area boundaries | Core `RecipeCoordinator` | Recipe `flow` and the ordered runtime journal |
| Decide station phases, outputs and checkpoints | Project recipe | `skills/catalog/recipes/<recipe>/recipe.yaml` and its `references/` contracts |
| Route a conversation to a station | Project routing, transported by the core | `skills/config/conversation-routing.yaml` |
| Present a validated outcome or confirmation | Active adapter and core gates | `.ai-evo/docs/conversation-channels.md` |

Replace the placeholders with this project's components as they are adopted.
