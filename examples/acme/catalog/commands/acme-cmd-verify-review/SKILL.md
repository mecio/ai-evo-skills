---
name: acme-cmd-verify-review
description: Verify findings and evidence from a prior code review against the current diff and code.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Verify a code review

## Purpose

Critically evaluate a prior review, discard findings unsupported by code, and produce a verified final report.

## Interface

```yaml ai-evo-interface
execution-policy:
  workspace: read-write
  network: auto
inputs:
  work_specification:
    description: Optional ready specification; when present, supplies the verified layer's parent.
    default: ""
  implementation_instructions:
    description: Explicit instructions authorizing the implementation.
    default: ""
  previous_review:
    description: Path to an earlier review for checking closure of open findings.
    default: ""
  review:
    description: Complete report from the preceding review.
    required: true
  target:
    description: Review scope; current includes branch commits and local changes relative to the base.
    default: "current"
  base:
    description: Comparison base; when empty use the immediately underlying stacked branch, otherwise the normal Git base.
    default: ""
  focus:
    description: Review scope; general selects relevant directives, full-directives considers all, and security deepens security analysis.
    default: "general"
```

## Procedure

1. With an `ai-evo-execution-handoff`, use resolved inputs, policy, and profile and perform steps 5–10 directly, without calling the planner or `runtime command execute`.
2. Otherwise run `.ai-evo/bin/ai-evo-skills runtime command plan acme-cmd-verify-review` with the current AI adapter, inputs, and any `--ai-effort-profile`.
3. Stop if planning or validation fails.
4. Apply the returned working directory, mode, CLI arguments, `prompt_delivery`, `policy_instructions`, and profile instructions. In `delegated` mode, pass the full plan on standard input to `.ai-evo/bin/ai-evo-skills runtime command execute` and return its output; in `current` mode, continue.
5. If `work_specification` is set, require `ready` status and use its declared parent as base. Authorized scope is the union of specification and `implementation_instructions`: list explicitly requested changes under “Developer-requested changes.” They are not scope findings, but still require correctness and isolation checks. Apply directives according to focus: for `general`, select through the entrypoint and matrix; for `full-directives`, read all and apply those compatible with the worktree; for `security`, always include `acme-database-e-sicurezza.md` and examine security risks beyond normally relevant directives.
6. If `base` is empty, resolve it before verification. For a stacked branch, use the immediately underlying branch from stack data or the nearest work branch whose tip is a strict ancestor of the reviewed tip. Exclude the target, its matching remote-tracking ref, and refs at the same commit. Use the normal integration base only if there is no underlying stacked branch; stop if several bases remain plausible. Check that it matches the base in the earlier report.
7. If `previous_review` is set, compare each open finding with current code and state whether it is closed, still present, or no longer reproducible. Interpret `target=current` as branch commits plus relevant staged, unstaged, and untracked changes relative to the resolved base. Compare every finding with that set and current code.
8. Discard observations that cannot be reproduced or lack specific evidence.
9. Run only checks required by the effort profile and concrete risk.
10. Produce the final review without changing the working tree.

## Expected output

A final Markdown code review identifying resolved target and base, with confirmed findings by priority, file and line references, completed checks, and remaining risks.

## Constraints

- Do not present an unverified finding as certain.
- Do not change the working tree.
- Do not repeat passing tests when code and environment are unchanged.

## Success criteria

- Every published finding has been checked against current code.
- The result distinguishes completed checks, limits, and remaining risks.
- The worktree remains unchanged.
- All mandatory effort-profile directives are followed.

## Examples

```text
$acme-cmd-verify-review review="<prior report>"
```
