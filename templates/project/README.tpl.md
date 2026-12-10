# <namespace> AI project configuration

This directory contains the directives, skills and profiles owned by the project.

`setup.yaml` declares developer-local setup providers without storing secrets. Developers reconcile them with
`.ai-evo/bin/ai-evo-skills workspace setup`; private values remain under `.ai-evo-work`.

Shared commands live under `skills/catalog/commands` and shared recipe entrypoints directly under
`skills/catalog/recipes`. Recipe-only steps belong to `skills/catalog/recipes/_steps`; nested technical recipes
belong to `skills/catalog/recipes/_iterations`. The underscore collections are validated and expanded through
parent recipes but are not published as native skills.

`skills/catalog/recipe-input-glossary.yaml` defines project command and recipe input keys, their logical types and optional
finite choices. `catalog validate` checks its structure and rejects command or recipe input keys absent from it.
Projects initialized before this file was
introduced may add it when ready.
