# <namespace> AI project configuration

This directory contains the directives, skills and profiles owned by the project.

`setup.yaml` declares developer-local setup providers without storing secrets. Developers reconcile them with
`.ai-evo/bin/ai-evo-skills workspace setup`; private values remain under `.ai-evo-work`.

Shared commands live under `skills/catalog/commands` and shared recipe entrypoints directly under
`skills/catalog/recipes`. Recipe-only steps belong to `skills/catalog/recipes/_steps`; nested technical recipes
belong to `skills/catalog/recipes/_iterations`. The underscore collections are validated and expanded through
parent recipes but are not published as native skills.

Each recipe declares its input schema. Optionally group its steps in `flow.areas` and declare allowed
`flow.transitions`; the core validates the map and each boundary using the runtime journal. To expose a
workflow station through a conversational adapter, map its recipe in
`skills/config/conversation-routing.yaml` only after the recipe implements the required phase inputs,
structured outcomes, checkpoints and gates. The adapter transports the turn; the recipe owns the station flow.

`skills/catalog/recipe-input-glossary.yaml` defines project command and recipe input keys, their logical types and optional
finite choices. `catalog validate` checks its structure and rejects command or recipe input keys absent from it.
Projects initialized before this file was
introduced may add it when ready.
