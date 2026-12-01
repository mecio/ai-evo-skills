# Commands that use project scripts

[Back to the README](../README.md)

A command can instruct its executing AI to call an existing script, inspect the exit status and return
either its exact machine-readable output or an evidence-based report. Use scripts for mechanical work:
resolving configuration, normalizing names, validating constraints and running established test tools.
Use the AI for judgment: analyzing requirements, interpreting failures, implementing changes and reviewing code.

```mermaid
flowchart LR
    A[Coordinator] -->|Resolved task and inputs| B[Command AI]
    B -->|Arguments or stdin| C[Project script]
    C -->|stdout, stderr, exit status| B
    B -->|Command output| A
    A -->|Declared input reference| D[Next command]
```

The recipe engine runs catalog **commands and steps**, not arbitrary shell steps. `uses` names a command, step or recipe;
there is no recipe `run:` field or `executor: shell`. A deterministic script does not make an AI's entire
response deterministic: define how its output must be returned and checked at the command boundary.
See the [runnable context helper and test workflow](../examples/runtime-tests/README.md) and the
[Acme internal output-check step](../examples/acme/README.md).

## Location and ownership

Keep project-owned helpers under `.ai-evo-prj/scripts/`, with their configuration under
`.ai-evo-prj/skills/config/`. Existing application tools can remain under paths such as `scripts/run-unit-tests`.
Document the working directory, interpreter, dependencies and path in the command's `Procedure`.

AI Evo Skills command and step directories may contain `SKILL.md` and `references/` for supporting documents and schemas. Although the general Agent Skills format
allows bundled resources, this project's validator rejects a `scripts/` subdirectory inside a command.
Keep helpers outside command directories and use paths resolved from the application root. With shared
specifications, the script may live outside the application checkout; use the caller's Git root to identify
the worktree, not the resolved location of the script itself.

`workspace init` and `workspace publish` do not install project tools or grant permission to execute them. `catalog validate` checks the
skill contract and declared output schemas, not the behavior of referenced scripts or their dependencies. Version and test helpers
alongside the specifications or application that owns them.

## Define the script and command contracts

| Contract | What to declare |
|---|---|
| Inputs | Named options, argv elements, stdin JSON or a documented input file; avoid interpolating input into shell code. |
| Preconditions | Required config, current directory, runtime and available local tools. |
| Success | Exit code 0 plus an exact token, versioned JSON payload or a report based on captured evidence. |
| Failure | Nonzero exit, diagnostic stderr and any documented failure payload; never substitute a successful default. |
| Side effects | Files, test caches, Git refs, configuration or remote state the helper may change. |
| Output consumer | A `when` condition, another command input or the final user report. |

For a detector, keep stdout limited to the success token or JSON. Put progress and diagnostics on stderr.
If a validator returns JSON with `valid: false` and a nonzero status, that JSON is diagnostic data, not a
successful step result. Determinism means the same inputs, configuration and observed state produce the
same decision; scripts inspecting Git or running tests also depend on that state.

For example, the context command runs:

```bash
python3 .ai-evo-prj/scripts/acme-worktree-context.py --field context
```

Its instructions require a zero exit code, a `php72` or `php83` token and return of stdout unchanged.
They forbid explanations or Markdown around the token. The recipe coordinator checks that token before
recording success, and its Unit step uses:

```yaml
when:
  value: "${{ steps.php_context.output }}"
  normalize: trim
  equals: php83
```

`normalize: trim` applies only to the comparison. It does not rewrite the journal or downstream input.
Without an `output-schema`, the runtime accepts successful output strings; the command/coordinator must
check scalar tokens. For JSON objects, a declared `output-schema` is enforced at the delegated execution
boundary, even when the native CLI exits zero. A typo such as `php8` must fail before it can
silently select a skipped branch.

For JSON, pass `${{ steps.plan.output }}` as a whole string input and tell the consuming command how to
validate and parse it. The engine does not support references such as `${{ steps.plan.output.branches }}`.
For large logs, document an artifact path and its lifecycle explicitly; passing a path does not embed the
file contents or establish that another executor can read it.

## Adapter permissions

Scripts run under the command's resolved policy and the selected adapter's actual tool permissions.
Calling a script from a prompt does not bypass either. Choose policies according to the work: a context
lookup is read-only; tests may need writable caches; publishing a stack requires network access and writes.

With the bundled adapters:

- Codex can run a local Python helper under a read-only, network-disabled sandbox when the interpreter
  and files are accessible. Helpers must respect the sandbox; a test command may need `read-write`.
- Claude's `workspace: read-only` translation restricts Bash to the fixed Git wrapper and explicitly declared capabilities.
  The GitHub wrapper supports only `auth-status`, `repo-view` and `issue-view NUMBER`.
  With `network: disabled`, only `.ai-evo/bin/ai-evo-git-read` remains available.
  Declare `github.auth-status`, `github.repo-view` and/or `github.issue-view` in `execution-policy.capabilities`.
  A network-disabled profile blocks planning when a GitHub capability is required.
  Arbitrary project scripts and test runners are unavailable in these restricted modes.
  A prompt or effort-profile preference cannot add them to the permitted tool set.

The runtime-tests recipe therefore assigns script and test steps to `executor: codex`; Claude may still
coordinate and summarize. This is an adaptation of the source workflow, not a claim that project commands
can run unchanged with restrictive Claude policies. For another adapter, verify its enforcement and native
permissions before use; do not weaken a command's restrictions merely to make its script run.
See the [execution reference](execution.md#execution-policies-and-prompt-delivery).

## Reusable script patterns

The [Acme workflow catalog](../examples/acme/README.md) demonstrates project command scripts and
GitHub issue workflows. The [runtime-tests example](../examples/runtime-tests/README.md) shows a
context detector, conditional test suites and result reporting. These examples use placeholder
configuration; adapt and validate their scripts, paths and execution policies for each application.

A project script should have an explicit command caller, a stable output contract and tests for
success, failure and unexpected input. Keep project-specific branch conventions, runtime wrappers
and remote publication rules in the project catalog, outside this core.

## Verify the integration

Run the helper directly against known success and failure fixtures, then validate and plan the catalog.
For context selection, cover both supported contexts, an unconfigured root, invalid configuration and a
subdirectory or symlinked checkout. For a runner, verify nonzero statuses survive through its wrapper.
For a recipe, check successful routing, skip propagation and stopping on failure separately from live AI execution.

An AI reporting a tool failure can still exit its native CLI successfully. The coordinator must record task
failure when the command contract fails; native process status alone is not proof of successful tests.
Once a failure is recorded, `runtime recipe advance` stops the workflow. A later report or diagnosis step does not
run as an automatic error handler. See the [runtime protocol](recipe-runtime.md#coordinator-loop).
