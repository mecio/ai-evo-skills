---
name: acme-cmd-review
description: Run a read-only code review of a target against its resolved base and produce verifiable findings.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Code review

## Purpose

Review code without writing, limited to the specified target and comparison base, and return verifiable findings.

## Interface

```yaml ai-evo-interface
execution-policy:
  workspace: read-write
  network: auto
inputs:
  issue:
    description: Issue number or URL limiting the review; empty disables this filter.
    default: ""
  work_specification:
    description: Optional ready specification supplying the layer parent and constraints.
    default: ""
  implementation_instructions:
    description: Explicit instructions authorizing the implementation.
    default: ""
  previous_review:
    description: Path to an earlier review; explicitly check closure of its open findings when present.
    default: ""
  target:
    description: Review scope; current includes branch commits and local changes relative to the base.
    default: "current"
  base:
    description: Comparison base; when empty use the immediately underlying stacked branch, otherwise the normal Git base.
    default: ""
  focus:
    description: Review scope; general selects relevant directives, full-directives considers all, and security deepens security analysis.
    default: "general"
  constraints:
    description: Additional developer constraints.
    default: ""
```

## Procedure

1. With an `ai-evo-execution-handoff`, use resolved inputs, policy, and profile and perform steps 5–9 directly, without calling the planner, `runtime command execute`, or another AI instance.
2. Otherwise run `.ai-evo/bin/ai-evo-skills runtime command plan acme-cmd-review` with the current adapter, inputs, and any `--ai-effort-profile`.
3. Stop if planning or validation fails.
4. Apply the returned working directory, mode, CLI arguments, `prompt_delivery`, `policy_instructions`, and profile instructions. In `delegated` mode, pass the full plan on standard input to `.ai-evo/bin/ai-evo-skills runtime command execute` and return its output; in `current` mode, continue.
5. Check Git status in the resolved directory. If policy limits Bash, perform Git reads only through `.ai-evo/bin/ai-evo-git-read` and use native reading and search tools for files.
6. If `issue` is set, restrict the review to that issue's work. If `previous_review` is set, read it and explicitly verify closure of open findings or repeat them with updated evidence. If `work_specification` is set, require `ready` status and use its parent and constraints. Authorized scope is the union of specification and `implementation_instructions`: list explicit developer-requested changes under “Developer-requested changes” and check correctness and isolation without flagging them as out of scope. Work covered by neither remains a scope finding. Apply received objective, target, base, focus, and constraints. If `base` is empty, resolve it first: for a stacked branch use the immediately underlying branch from stack data or the nearest work branch whose tip is a strict ancestor of the reviewed tip, excluding target, matching remote-tracking ref, and refs at the same commit. Use the normal integration base only when no underlying stacked branch exists; stop if multiple bases remain plausible. For `general`, select directives through the entrypoint and matrix; for `full-directives`, read all and apply compatible ones; for `security`, always include `acme-database-e-sicurezza.md` and examine security risks beyond normally relevant directives. Do not paste readable worktree files or inventory the repository. Interpret `target=current` as branch commits plus relevant staged, unstaged, and untracked changes relative to the resolved base.
7. Produce findings ordered by priority, with files and lines, completed checks, and open points. Do not change the working tree.
8. Expand analysis only for concrete dependencies; do not inventory the repository.
9. Return the final report under the profile output policy, without diffs, full files, or passing logs.

## Expected output

A Markdown report identifying resolved target and base, with a summary, findings by priority, specific evidence, needed tests, errors, and open points. Exclude diffs, full files, and passing logs.

## Constraints

- Treat the worktree as read-only.
- Expand search only for concrete dependencies.
- The coordinating AI remains responsible for the final result.

## Success criteria

- The command exits with code 0.
- The report contains verifiable findings or explains why none were found.
- The worktree remains unchanged.
- All mandatory effort-profile directives are followed.

## Examples

```text
/acme-cmd-review
```
