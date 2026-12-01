---
name: acme-cmd-implement-work
description: >-
  Apply an approved specification to Acme code. Do not create or change tests, run suites, or create commits.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Implement work

## Purpose

Make the change specified by a self-contained specification after coverage tests have been created. Leave suite execution, review, verification, and commits to later recipe commands.

## Interface

```yaml ai-evo-interface
execution-policy:
  workspace: read-write
  network: auto
inputs:
  conversation_summary:
    description: Additional context for generic invocations; may be empty when the specification is self-contained.
    default: ""
  work_specification:
    description: Concrete work to integrate or create, including scope, required behavior, and limits.
    required: true
  acceptance_criteria:
    description: Additional criteria; may be empty when already included in the specification.
    default: ""
  constraints:
    description: Additional technical or operational constraints.
    default: ""
  authorization:
    description: Additional operational constraints; does not authorize commits or remote operations.
    default: ""
```

## Procedure

1. When given an `ai-evo-execution-handoff`, use its resolved inputs, policy, and profile and perform steps 5–8 directly, without calling the planner or `runtime command execute`.
2. Otherwise run `.ai-evo/bin/ai-evo-skills runtime command plan acme-cmd-implement-work` with the current AI adapter, all received inputs, and any `--ai-effort-profile`.
3. Stop if planning or validation fails.
4. Apply the returned working directory, mode, CLI arguments, `prompt_delivery`, `policy_instructions`, and profile instructions. In `delegated` mode, pass the full resolved plan on standard input to `.ai-evo/bin/ai-evo-skills runtime command execute` and return its output; in `current` mode, continue.
5. Check Git status in the current worktree before editing, read `entrypoint.md` and relevant directives, then compare the handoff with current code. Preserve preexisting changes and report concrete conflicts among specification, repository, and directives.
6. Implement all application code within the authorized scope and update directly affected documentation. Do not create or change tests, including coverage tests already produced. Consolidation tests, suites, review, and verification belong to later commands.
7. Do not commit or publish changes. The specification may narrow this operation but cannot expand it to version control or remote operations. If an unresolved functional choice appears, leave the worktree consistent and report options, consequences, and a recommendation to the coordinating AI.
8. Return a concise report of changes, reasons, affected files, limits, and remaining decisions. Do not claim criteria or tests that later commands must check have passed.

## Expected output

A complete application change in the worktree and a report linking each file to the specification, without test files or results, review, verification, or commits.

## Constraints

- The specification must be self-contained, selective, and free of unrelated details.
- The developer's latest corrections override incompatible earlier instructions.
- The executor must not expand the objective or reopen confirmed decisions on its own.
- Preserve preexisting worktree changes.
- Operate only in the worktree where the command was planned; invoke the recipe from another worktree to work there.
- Exclude secrets, credentials, and unnecessary content from the handoff.
- The coordinating AI remains responsible for verifying and communicating the final result.

## Success criteria

- The executor receives the applicable objective, context, specification, acceptance criteria, constraints, and authorization.
- The implementation follows relevant directives and preserves existing work.
- Each planned change is applied or accompanied by a concrete limit for consolidation to verify.
- Unproven choices are reported with alternatives and consequences instead of assumed.
- The report lets the coordinating AI inspect the work without reconstructing the conversation.

## Examples

```text
/acme-cmd-implement-work work_specification="..."
```
