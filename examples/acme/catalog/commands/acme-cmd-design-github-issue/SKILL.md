---
name: acme-cmd-design-github-issue
description: Discuss an issue one question at a time and produce an approved GitHub issue draft with publication authorization.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Conversational design of a GitHub issue

## Purpose

Discuss an issue one question at a time and produce an approved GitHub issue draft with publication authorization.

## Interface

```yaml ai-evo-interface
output-schema: references/output.schema.json
execution-policy:
  workspace: read-only
  network: disabled
input-schema: references/input.schema.json
output-template: references/output.tpl.json
output-markdown: references/output.md.tpl
execution: references/execution.json
```

## Procedure

1. Start from the initial description and ask one question at a time. Summarize each answer only when needed to clarify the next point.
2. Explore the objective, people or systems involved, current and expected behavior, boundaries, exclusions, constraints, dependencies, risks, and acceptance criteria. Do not analyze code or turn assumptions into requirements without discussion.
3. When scope is sufficient, propose a concise title and complete issue description with context, objective, requirements, acceptance criteria, constraints, non-goals, and decisions.
4. Ask whether the text is acceptable. Apply corrections and repeat until the developer explicitly approves title and description.
5. Show the approved text and ask separately for explicit authorization to create the issue on GitHub. Without an affirmative answer, do not produce publishable output or make remote calls.
6. Return only schema-valid JSON, containing the approved title and description verbatim and `creation_authorized: true`.

## Expected output

A JSON draft with approved title and description and `creation_authorized: true`, matching `references/output.schema.json` exactly.

## Constraints

- Do not ask a list of questions or skip discussion of boundaries.
- Do not create issues, comments, branches, commits, or files.
- Do not use unconfirmed conversation information as requirements.

## Success criteria

Title and description are approved and remote creation is explicitly authorized.

## Examples

```text
$acme-cmd-design-github-issue
```

### Validated completion

For current-AI execution, finalize the resolved plan and native output with
`runtime command finalize --plan plan.json --input native.stdout --artifacts-dir result-01`.
Return stdout only on exit 0; exit 3 is a pause. Preserve artifacts and never repeat
effects merely to correct formatting. Delegated execution finalizes automatically.
