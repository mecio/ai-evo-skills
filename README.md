# AI Evo Skills

**License:** Apache-2.0 · **Status:** public beta, Linux-first

AI Evo Skills turns proven prompts into reusable skills with standardized inputs and execution policies.
Teams maintain those skills in one shared catalog and compose short workflows where Codex and Claude Code can
delegate a bounded task, exchange a concrete result and stop at a developer decision point. Once a prompt is captured in a skill,
developers invoke it and supply only the inputs needed for the task, without rewriting or pasting the same
instructions each time.

For issue-driven development, the same catalog can guide a structured workflow tied to an issue. Codex and
Claude Code can coordinate and execute its steps through their AI adapters. Authorized developers can discuss
the issue, start and steer the workflow, follow its progress and approve remote effects through conversation
channels: Discord enables remote dialogue, while the CLI provides a local shell interface. Work state and
checkpoints remain in the developer's work area.

For example, save your team's review criteria once, then invoke `acme-cmd-review` with a Git target and a focus.
A recipe can ask Claude to perform that review, pass its findings to Codex for verification, and send
Codex's feedback back to Claude for a revised report.

[First skill](docs/first-skill.md) · [Recipes](docs/first-skill.md#compose-skills-into-recipes) · [Documentation](#documentation)

## What does it provide?

AI Evo Skills is a small, project-local orchestration layer built on the Agent Skills format:

- **Commands** store atomic operations in a `SKILL.md`, with a prompt, named inputs and execution
  policies. They can be invoked directly or composed in recipes.
- **Steps** live under `skills/catalog/recipes/_steps`, store atomic workflow services that can only be invoked
  by recipes and are not published as native user-facing skills.
- **Recipes** stored directly under `skills/catalog/recipes` are shared entrypoints published to enabled
  clients. They compose commands, steps or other recipes into an ordered workflow, pass results between calls,
  choose executors, validate dependencies and stop at the first failure.
- **Iteration recipes** live under `skills/catalog/recipes/_iterations`, can only be reached through another
  recipe and are not published as native user-facing skills.
- **AI adapters** publish the relevant skills into each enabled AI client's native project directory and translate
  common execution policies into its CLI controls. Bundled adapters let Codex and Claude Code coordinate and
  execute workflow steps.
- **Issue conversations** connect project-defined discussion and supervision commands to dialogue channels.
  The Discord bridge supports remote, issue-scoped workflow control; the CLI provides a local shell interface
  to the same conversations.
- **Effort profiles** define shared preferences for reasoning, tests, resource use and reporting.

The engine supplies the CLI, schemas, adapters and templates. Your project supplies the prompts, directives
and catalog. Initialization creates the structure and a default effort profile; you author the actual skills.

## Three project areas

An AI Evo Skills installation separates reusable machinery, project knowledge and developer work into three
dedicated areas:

| Area | Role | Contents and ownership |
|---|---|---|
| **Core — `.ai-evo`** | Reusable engine | The `ai-evo-skills` CLI, Python implementation, schemas, adapters, templates and core documentation. It normally points to a dedicated engine checkout and contains no application-specific knowledge or developer worklogs. |
| **Project catalog — `.ai-evo-prj`** | Shared project configuration | Project directives, commands, recipes, effort profiles, setup declarations and optional deterministic helper scripts. It may be a directory or a symbolic link to a separate specification repository shared by the team. It must not contain developer secrets or runtime issue state. |
| **Work area — `.ai-evo-work`** | Developer-owned runtime state | Issue activity feeds, checkpoints, generated work artifacts, archive state, Discord thread state and private local integration configuration. It is personal to the developer and may live in a separate private repository when work must move between machines. Ignore the work area in the application repository and plaintext secrets in a separate work repository; encrypted configuration copies may be versioned deliberately. |

In a project checkout, the layout is therefore:

```text
project/
├── .ai-evo       -> reusable core checkout
├── .ai-evo-prj   -> project catalog or specification repository
└── .ai-evo-work  -> developer work area, optionally a separate private repository
```

A single `.ai-evo` core checkout can serve multiple application projects. Each project has its own
`.ai-evo-prj` catalog, which the team can maintain in one shared repository, while `.ai-evo-work` belongs to one
developer for that project. A developer may synchronize that personal work area between their own machines using
a separate private repository without turning it into team catalog or core state.

In short: one core can serve many projects, one project catalog can serve the whole team, and each developer keeps
their own work area for each project.

This boundary keeps core upgrades independent from catalog changes. Run `workspace init` from the cloned core
checkout to choose the application Git root and create the three links. Its default project and work directories
are siblings of the core; both can be placed elsewhere. See
[project setup and publication](docs/project-setup.md) for the complete checkout layout and
[developer-local setup synchronization](docs/setup-sync.md) for local provider preparation.

> [!NOTE]
> **First setup:** `core install` prints the remaining project steps. `workspace init` asks for the target Git
> root and project/work locations, then prepares the links, base configuration, ignore rules and adapter
> entrypoints. `workspace setup` checks the three
> areas, repairs safe local work structure and verifies `progression.yaml` when issue conversations are configured.
> It reports missing project inputs with guide links rather than inventing catalog skills or secrets.

```text
skills/catalog/
├── commands/                   published shared commands
└── recipes/
    ├── <namespace>-recipe-*/   published shared recipe entrypoints
    ├── _steps/                 atomic recipe-only services
    └── _iterations/            nested technical recipes
```

The underscore collections are implementation details of recipes. The engine resolves their contents while
planning a public or personal recipe, but `workspace publish` never publishes them as native skills. A recipe in
`_iterations` also cannot be used as the root of `runtime recipe plan`.

Commands can also call project scripts for deterministic decisions and checks. For example, a script can
identify a worktree's runtime, a recipe can select the applicable test suites, and an AI can interpret
their results. See the [script guide and use cases](docs/command-scripts.md) and
[runtime-tests example](examples/runtime-tests/README.md).

## Multiple AIs, one workflow

**The AI where you invoke a recipe coordinates the work.** Start it in Codex and Codex orchestrates;
start it in Claude Code and Claude orchestrates. The recipe selects the executor for each step.
The coordinator sends that executor the task instructions, resolved inputs and execution policies,
then records its output and passes the declared results to subsequent steps.

This lets one AI direct another using its previous response. For example, Codex can coordinate a recipe
that asks Claude for a review, uses a Codex step to check the findings, and asks Claude to revise the
report using that feedback:

```mermaid
flowchart LR
    A[Claude: review] -->|Review findings| B[Codex: verify]
    B -->|Corrections and feedback| C[Claude: revise report]
    A -->|Original review| C
```

The recipe makes those exchanges explicit. This illustrative `steps` excerpt assumes you have authored
the three commands with the inputs shown:

```yaml
steps:
  - id: review
    uses: acme-cmd-review
    executor: claude
    with:
      target: HEAD
  - id: verify
    uses: acme-cmd-verify
    executor: codex
    with:
      target: HEAD
      review: "${{ steps.review.output }}"
  - id: revise
    uses: acme-cmd-revise-review
    executor: claude
    with:
      review: "${{ steps.review.output }}"
      feedback: "${{ steps.verify.output }}"
```

`executor` chooses who does the work; `${{ steps.verify.output }}` passes that step's complete result
as an input to another command. The coordinator manages these exchanges through the engine.
Each executor receives the task and inputs supplied for its step; conversation history is not automatically shared.

**Feedback rounds must be declared in the recipe.** Steps run in order and can consume earlier outputs.
A further review or correction requires a further step; the workflow does not automatically repeat until
an AI is satisfied. See the [recipe walkthrough](docs/first-skill.md#compose-skills-into-recipes) for a
complete recipe and [executor selection](docs/authoring.md#executor-selection) for delegation rules.

## When is it useful?

Use it when a team wants to preserve established prompts, share improvements in one place, run the same skill
across AI clients, or compose recurring tasks such as review, verification and reporting. Personal workflows
can reuse shared commands through recipes in a local, Git-ignored collection. Issue conversations also let
authorized developers guide a structured development workflow through Discord or the CLI, with AI clients
coordinating and executing its steps and the work area recording progress.

A single native skill is sufficient for one short operation that needs no shared validation or orchestration.
AI Evo Skills standardizes instructions and execution contracts; AI-generated results still require judgment
and review.

| Existing mechanism | What AI Evo Skills adds |
|---|---|
| Native Agent Skills | Formal inputs, recipes, shared profiles and validation |
| Vendor skill directories | One canonical catalog published to enabled clients |
| `AGENTS.md` and `CLAUDE.md` | Task-specific operations alongside persistent project guidance |
| MCP servers and plugins | Workflows whose skills can use connected tools, subject to execution policies |
| Scripts and CI | Orchestration for prompt-driven steps that need AI judgment |

## Requirements

The engine targets Linux and requires:

- Git and symbolic-link support;
- Python 3.11 or newer;
- [uv](https://docs.astral.sh/uv/getting-started/installation/);
- each enabled AI CLI installed and authenticated;
- for delegated execution, Linux kernel 5.3+ with accessible procfs, pidfds and child-subreaper support.

See the [execution reference](docs/execution.md#verified-adapter-versions) for verified adapter versions.
This README describes the current checkout; [CHANGELOG.md](CHANGELOG.md) distinguishes unreleased changes
from published releases.

## CLI commands by area

Run the project-local CLI through `.ai-evo/bin/ai-evo-skills`. Its commands are grouped by the area or lifecycle
they affect; there are no compatibility aliases for the former top-level command names.

| Area | Commands | Responsibility |
|---|---|---|
| `core` | `install`, `update` | Install the core environment, or fast-forward the core checkout and then reconcile that environment. |
| `catalog` | `validate`, `create`, `profile resolve` | Validate or author shared project knowledge under `.ai-evo-prj`, and resolve effort profiles. |
| `workspace` | `init`, `publish`, `setup` | Initialize the checkout, publish native skill links and reconcile machine-local prerequisites. |
| `runtime` | `command plan`, `command execute`, `recipe plan`, `recipe advance`, `recipe recover` | Resolve and execute command or recipe plans without authoring the catalog. |
| `work` | `activity note`, `git ...`, `discord ...`, `conversations ...` | Manage developer-owned activity, Git synchronization, issue conversations and Discord integration state under `.ai-evo-work`. |

Common maintenance and authoring operations are:

```sh
# Install the core environment, or update the core checkout and then reconcile it.
/chosen/path/ai-evo-skills/bin/ai-evo-skills core install
/chosen/path/ai-evo-skills/bin/ai-evo-skills core update

# Initialize a target project and its three area links from the cloned core.
/chosen/path/ai-evo-skills/bin/ai-evo-skills workspace init --project-root /path/to/project --namespace acme --adapter codex

# Validate the catalog, preview publication and publish native links.
.ai-evo/bin/ai-evo-skills catalog validate
.ai-evo/bin/ai-evo-skills workspace publish --dry-run
.ai-evo/bin/ai-evo-skills workspace publish

# Reconcile optional or required local providers declared by the project.
.ai-evo/bin/ai-evo-skills workspace setup

# Create catalog artifacts; supply short, unprefixed names.
.ai-evo/bin/ai-evo-skills catalog create command review
.ai-evo/bin/ai-evo-skills catalog create step approval
.ai-evo/bin/ai-evo-skills catalog create recipe reviewed-change --catalog
.ai-evo/bin/ai-evo-skills catalog create effort-profile careful
```

Runtime and developer-work entrypoints include:

```sh
.ai-evo/bin/ai-evo-skills catalog profile resolve --adapter codex
.ai-evo/bin/ai-evo-skills runtime command plan acme-cmd-review --adapter codex --input target=HEAD
.ai-evo/bin/ai-evo-skills runtime command execute < resolved-command.json
.ai-evo/bin/ai-evo-skills runtime recipe plan acme-recipe-reviewed-change --adapter codex
.ai-evo/bin/ai-evo-skills runtime recipe advance < runtime-state.json
.ai-evo/bin/ai-evo-skills work activity note --context <context> --note-id progress --message "Reviewing"
.ai-evo/bin/ai-evo-skills work discord check
```

For Claude Code questions and approval waits in an IDE or terminal, install the local hooks. They associate
unambiguous recipe invocations and planned steps with their issue. See [Claude human-input activity](docs/claude-permission-activity.md).

To publish worklog activity to Discord, keep the publisher running from an application worktree:

```sh
.ai-evo/bin/ai-evo-skills work discord start
```

When multiple development worktrees point to the same `.ai-evo-work` directory, one publisher started from any
of them handles activity from all of them, even though the worktree paths differ. Do not start one per worktree:
the shared work root allows only one publisher at a time, and a second instance exits with an error. If each
worktree has a separate `.ai-evo-work`, start a publisher for each separate work root. Use
`work discord status`, `stop`, or `restart` to manage it.

### Discord notifications and conversations quickstart

Run these commands from an application worktree with `.ai-evo` linked to this core and `.ai-evo-prj`
linked to the project catalog. Replace `42` with the test issue number.
The commands below use the Acme example catalog; configure it for your application. Install and authenticate
`uv`, `gh`, and the selected AI CLI first. The Discord bot needs access to the parent channel, permission
to read and send messages and manage its threads, and the `message_content` Gateway intent enabled.

```sh
cd /path/to/application
command -v uv gh codex
gh auth status
gh repo view --json nameWithOwner
.ai-evo/bin/ai-evo-skills core install
```

`work conversations setup` and the first `work conversations start` install the locked Discord extra into
`.ai-evo` automatically if it is missing. This requires `uv` and package download access on the computer
running the bridge.

Create the private Discord files with the JSON values described in the
[publisher guide](docs/discord-publisher.md). Set `secrets.json` to `{"schema_version":1,"bot_token":"..."}`
and `config.json` to `{"schema_version":1,"enabled":true,"channel_id":"PARENT_CHANNEL_ID","activity_muted":false}`.
Edit the real token locally; never place it in a shell argument or committed file.

```sh
install -d -m 700 .ai-evo-work/integrations .ai-evo-work/integrations/connectors .ai-evo-work/integrations/connectors/discord
$EDITOR .ai-evo-work/integrations/connectors/discord/secrets.json
$EDITOR .ai-evo-work/integrations/connectors/discord/config.json
chmod 600 .ai-evo-work/integrations/connectors/discord/secrets.json .ai-evo-work/integrations/connectors/discord/config.json
.ai-evo/bin/ai-evo-skills workspace setup
.ai-evo/bin/ai-evo-skills work discord check
```

Start the conversation bridge from an interactive terminal. On first run, `start` completes the guided
conversation setup; later starts reuse the private configuration without prompts. Keep `work conversations setup
--override --no-start` for explicit changes to the AI adapter or your Discord identity. The setup reads commands
from the project catalog, offers Git and GitHub identity defaults, asks for your Discord user ID and validates the
private files. Your GitHub login must be an Assignee in the issue's local
`issue-metadata.json`. See the [conversation guide](docs/conversation-channels.md) for manual configuration
and optional issue-creation settings.

```sh
.ai-evo/bin/ai-evo-skills work conversations start --adapter discord
gh issue view 42 --json number,assignees
.ai-evo-prj/scripts/PROJECT_METADATA_HELPER 42
```

The catalog metadata command reads Assignees from GitHub only when the metadata file is first created.
If the file already exists, review its Assignees locally. Before starting continuous services, make one
controlled publisher pass; this contacts Discord and processes only the selected issue:

```sh
.ai-evo/bin/ai-evo-skills work discord once --issue 42
```

Start the notification publisher in the background, then check the separate conversation bridge
in the same application worktree:

```sh
# Publish activity for all active issues.
.ai-evo/bin/ai-evo-skills work discord start --interval 5 --max-backoff 60
.ai-evo/bin/ai-evo-skills work discord status

# Verify the bridge started by conversation setup.
.ai-evo/bin/ai-evo-skills work conversations status --adapter discord
```

Send `!status` in the test issue thread for the first dialogue check. Stop the bridge with
`work conversations stop --adapter discord`, or restart it with
`work conversations restart --adapter discord`; manage the publisher with `work discord stop` and
`work discord restart`.
`conversations start` does not publish activity notifications, and `discord run` does not receive dialogue.

Use area-specific help to inspect all options and nested operations:

```sh
.ai-evo/bin/ai-evo-skills --help
.ai-evo/bin/ai-evo-skills core --help
.ai-evo/bin/ai-evo-skills catalog --help
.ai-evo/bin/ai-evo-skills workspace --help
.ai-evo/bin/ai-evo-skills runtime --help
.ai-evo/bin/ai-evo-skills work --help
```

`core install` runs `uv sync --frozen` without changing Git. `core update` first runs `git pull --ff-only` on the
core checkout and then performs the same environment synchronization. Both are implemented by the shell launcher,
so they remain available when the Python environment is absent or has stale dependencies. `workspace publish`
only publishes catalog entrypoints to enabled AI clients; it does not update the core checkout or environment.
`workspace init` is also safe to repeat: matching namespace, adapters and initialization configuration produce a
successful no-op; a mismatch or incomplete existing initialization fails without modifying files.

## Get started

Follow the [first skill walkthrough](docs/first-skill.md) to install the engine, save your prompt as a command,
validate it and publish it to your AI clients. The guide includes a complete `acme-cmd-review` skill and recipe
examples. Initialization creates the project structure; skills become available after you author and synchronize them.

Once the example skill is published, invoke it in Codex with:

```text
$acme-cmd-review target=HEAD focus=security
```

Claude Code uses `/acme-cmd-review target=HEAD focus=security`. The review criteria stay in the shared skill;
only the inputs change between invocations.

> [!TIP]
> Store recurring choices in a skill or recipe to shorten the invocation. For example, a recipe named
> `acme-recipe-review-security-head` can fix `target=HEAD` and `focus=security`, so you invoke it simply as
> `$acme-recipe-review-security-head`. See the [complete example and default options](docs/first-skill.md#shorter-invocations-with-fixed-choices).

## How execution works

```mermaid
flowchart LR
    A[Shared prompt catalog] --> B[catalog validate and workspace publish]
    B --> C[Native skill invocation]
    C --> D[Apply inputs and execution policies]
    D --> E[Run task or sequential recipe]
```

The engine validates the catalog and publishes commands and directly invocable recipes to enabled clients.
Recipe-only steps and iteration recipes remain internal to the catalog and are embedded in resolved recipe
plans. The AI resolves the invocation and runs the task under its declared policies; recipes pass results
between steps and stop on failure.
See the [execution reference](docs/execution.md) for delegation, native restrictions and session handling.

## Documentation

- [Examples index](examples/README.md): commands, internal steps, recipes and recovery.
- [Acme workflow catalog](examples/acme/README.md): 44 commands, project helper scripts and 14 GitHub delivery
  recipes, including correction lineage, atomic stack rebase and republication, isolated issue workspaces,
  safe worklog archival and optional policy-driven supervision.
- [Recovery example](examples/recovery/README.md): verified-prefix recovery with an isolated demo and real-run instructions.
- [Runtime-tests example](examples/runtime-tests/README.md): scripted PHP context detection, conditional suites
  and reporting; supply your application's test wrappers and worktree mapping.
- [Operational-runbooks example](examples/operational-runbooks/README.md): read-only classification of incident
  facts against verified project scenarios, with safe first investigation steps.
- [Commands that use scripts](docs/command-scripts.md): placement, output contracts, adapter permissions and
  reusable project script patterns.
- [First skill walkthrough](docs/first-skill.md): installation, a complete review prompt, publication,
  shorter invocations and recipe examples.
- [Project setup and publication](docs/project-setup.md): directory layout, initialization, configuration,
  shared worktrees and validation boundaries.
- [Developer-local setup synchronization](docs/setup-sync.md): declared prerequisites, safe repair, guide-linked
  missing values and per-invocation optional skips.
- [Authoring commands, recipes and profiles](docs/authoring.md): artifact creation, input contracts and
  effort profile settings.
- [Execution and adapters](docs/execution.md): internal CLI, native restrictions, process supervision,
  session reuse and maintainer verification.
- [Recipe runtime](docs/recipe-runtime.md): conditions, sequential iteration, input and output resolution, journals and skips.
- [Discord issue activity publisher](docs/discord-publisher.md): private configuration, per-issue thread state,
  crash reconciliation, destructive deletion for archived issue threads and offline verification.
- [Issue conversations on CLI and Discord](docs/conversation-channels.md): identity mapping, channel ownership,
  issue-scoped dialogue, remote confirmations and recovery.
- [Resume a recipe from Claude](docs/claude-terminal-resume.md): continue in the terminal after a Discord pause,
  verify the context, manage autopilot and record activity notes.
- [Issue autopilot](docs/autopilot-core.md): revocable delegation, goals, stage guards, remote effects and
  activity note reconciliation.
- [Recipe naming migration](docs/recipe-naming-migration.md): naming rules and manual migration steps.
- [Changelog](CHANGELOG.md): unreleased changes and release history.

## License

Maintained by [Graziano Ugenti](https://github.com/mecio). Copyright 2026 Graziano Ugenti.

AI Evo Skills is released under the [Apache License 2.0](LICENSE). It may be used, modified and distributed,
including in commercial and proprietary products, subject to the license conditions. Attribution notices are
recorded in [NOTICE](NOTICE).

## References

- [Agent Skills overview](https://agentskills.io/home)
- [Agent Skills specification](https://agentskills.io/specification)
- [Codex skill locations and symbolic-link support](https://learn.chatgpt.com/docs/build-skills)
- [Claude Code CLI reference](https://code.claude.com/docs/en/cli-usage)
