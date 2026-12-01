---
name: acme-cmd-verify-impl
description: Statically verify that an implementation matches its assigned specification. Use in generic delegation to check changes and scope; this does not produce or replace test evidence.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Verify implementation

## Purpose

Check the executor's work against the original handoff, confirming claimed changes, scope, and statically verifiable criteria in current code. Separately identify criteria that require tests or execution and cannot be confirmed here.

## Interface

```yaml ai-evo-interface
execution-policy:
  workspace: read-write
  network: auto
inputs:
  implementation_report:
    description: Report from acme-cmd-implement-work without test results.
    required: true
  conversation_summary:
    description: Additional context for generic invocations; may be empty with a self-contained specification.
    default: ""
  work_specification:
    description: Operational specification assigned to the executor.
    required: true
  acceptance_criteria:
    description: Additional criteria; may be empty when included in the specification.
    default: ""
  constraints:
    description: Additional technical or operational constraints.
    default: ""
```

## Procedure

1. With an `ai-evo-execution-handoff`, use resolved inputs, policy, and profile and perform steps 5–9 directly, without calling the planner or `runtime command execute`.
2. Otherwise run `.ai-evo/bin/ai-evo-skills runtime command plan acme-cmd-verify-impl` with the current adapter, all inputs, and any `--ai-effort-profile`.
3. Stop if planning or validation fails.
4. Apply the returned working directory, mode, CLI arguments, `prompt_delivery`, `policy_instructions`, and profile instructions. In `delegated` mode, pass the full plan on standard input to `.ai-evo/bin/ai-evo-skills runtime command execute` and return its output; in `current` mode, continue.
5. Read `entrypoint.md`, relevant directives, and Git status. Inspect the files and diff named in `implementation_report`, preserving and distinguishing identifiable preexisting changes.
6. Compare every part of `work_specification` and every statically verifiable criterion with present code, configuration, documentation, and tests. Do not accept a report claim when the worktree permits direct verification.
7. Explicitly classify criteria depending on tests, lint, builds, or services as `execution-required`. Do not run these checks, look for their results in the implementation report, or treat absence of evidence as success.
8. Classify the result as `implementation-consistent`, `correction-required`, or `user-decision-required`. For each deviation give priority, file and lines, violated criterion, impact, and recommended correction. For a functional decision, give alternatives, consequences, and a recommendation.
9. Return a self-contained report with classification, statically verified criteria, `execution-required` criteria, findings, and remaining risks. Do not change the worktree.

## Expected output

A Markdown report tying results to the specification, confirming or challenging claimed changes, and separating statically verified criteria from `execution-required` criteria.

## Constraints

- Operate read-only.
- Do not accept an unverifiable claim from an earlier report as proof.
- Do not attribute preexisting changes to the executor without evidence.
- Do not rerun passing tests when code and environment are unchanged.
- Do not directly correct found deviations.

## Success criteria

- Each criterion is statically confirmed, challenged, or justified as `execution-required`.
- Findings cite precise current-code locations.
- The result distinguishes observed facts, report claims, and functional decisions.
- The worktree remains unchanged.

## Examples

```text
$acme-cmd-verify-impl implementation_report="..." work_specification="..."
```
