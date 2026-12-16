# AI Evo Skills

Checking workspace installation and configuration? Run `.ai-evo/bin/ai-evo-skills status`
(or `info`) for [required setup and optional integrations](docs/repository-status.md).


For guided installation, catalog selection and optional integrations, run
`bin/ai-evo-skills core wizard`. See the [setup wizard guide](docs/setup-wizard.md);
rerun it at any time to configure previously skipped options.


**License:** Apache-2.0 · **Status:** public beta, Linux-first

AI Evo Skills is a project-local system for turning recurring AI instructions into reusable skills and bounded workflows. A team keeps its prompts, project rules and workflow definitions in one catalog, then publishes skills to Codex and Claude Code. Developers supply task inputs instead of copying the same prompt into every conversation.

The core also provides a runtime for recipes that pass results between AI clients. Project-owned profiles and model routing let teams choose the reasoning depth, model and amount of context suited to each task, helping avoid unnecessary token use. For issue-driven work, a project catalog can add supervised workflows, conversations through a local CLI or Discord, progress reporting and explicit approval of remote effects. The project defines the workflow and its commands; the core validates and runs their contracts. Developer activity and private integration settings stay in a separate work area.

Start with the [first-skill walkthrough](docs/first-skill.md), or read [project setup](docs/project-setup.md) for the full three-area layout.

## What it is for

- **Reuse team knowledge.** Store review criteria, procedures and expected outputs as versionable [Agent Skills](https://agentskills.io/specification) instead of repeating them in prompts.
- **Run one catalog in multiple AI clients.** Validate project skills and publish public commands and recipes into the native directories of enabled clients.
- **Coordinate bounded work.** Compose commands into recipes with named inputs, execution policies, ordered steps, conditional skips and explicit result passing. Individual steps can run in Codex or Claude Code.
- **Guide issue work.** Map project discussion and supervision commands to issue conversations, use a project progression map for stations and macro areas, and record activity and checkpoints in developer-owned worklogs.
- **Keep decisions visible.** Plans, developer confirmations, remote-effect authorization and optional, revocable autopilot have separate records and checks. The AI and project helpers still have to perform and verify the actual work.

AI Evo Skills fits recurring review, planning, implementation and reporting tasks whose instructions should be shared and checked. A single native skill may be enough for a short task that needs no composition or project-wide contract.

## The three areas

The target application checkout links three distinct areas:

| Area | Role | Typical contents |
|---|---|---|
| `.ai-evo` | Reusable **core** checkout | CLI, Python engine, schemas, adapters, templates and documentation. One core checkout can serve multiple projects. |
| `.ai-evo-prj` | Shared **project** catalog | Project directives, commands, recipes, effort profiles, setup declarations, optional scripts and conversation/progression mappings. It can be versioned separately for the team. |
| `.ai-evo-work` | **Developer** work area | Issue activity, recipe checkpoints, archives and private local integration settings. It belongs to the developer and can be synchronized through a separate private repository if desired. |

```text
application/
├── .ai-evo       -> /path/to/ai-evo-skills
├── .ai-evo-prj   -> /path/to/<project>-ai-evo-prj
├── .ai-evo-work  -> /path/to/<project>-ai-evo-work
└── .ai-evo-skills.yaml
```

The core checkout does not contain application instructions or developer worklogs. The project catalog holds shared rules and skill names; the work area holds runtime state and private values. `workspace init` creates directory and link structure, not Git repositories for the project and work areas. See [layout and shared worktrees](docs/project-setup.md#layout-and-shared-worktrees) and [work-area Git synchronization](docs/work-git-sync.md).

## What it can do

### Catalog and execution

Commands are directly invocable skills with a `SKILL.md`, named inputs, an execution policy and an expected output. Public recipes combine commands, recipe-only steps and nested recipes. Personal recipes can reuse the shared catalog while remaining local and Git-ignored. Effort profiles hold shared preferences for reasoning, tests, resource use and reporting.

The engine validates contracts, resolves inputs and dependencies, prepares execution plans and publishes public entrypoints to enabled clients. A recipe's invoking AI coordinates its steps; a step can select another installed AI as executor. Results pass to later steps only through declared references. The runtime can evaluate conditions, advance sequential iterations and recover a verified completed prefix. A failed step stops the recipe; additional feedback or revision rounds must be declared in its plan. See [authoring](docs/authoring.md), [recipe input schemas](docs/recipe-inputs.md), [recipe runtime](docs/recipe-runtime.md) and [execution policies](docs/execution.md).

Project commands can execute declared capabilities directly, without an AI process, using validated input schemas, strict JSON output contracts and readable templates. Commands that require judgment can still call helper scripts for mechanical subtasks. The project owns their contracts and permissions; recipes do not run arbitrary shell steps. See [commands that use scripts](docs/command-scripts.md).

[Effort profiles](docs/authoring.md#effort-profiles) configure reasoning, repository exploration, repeated context, test breadth and output verbosity. Optional project model routing can choose a model for each command step and reserve deeper reasoning for explicitly selected steps. These controls support more focused execution and potential token savings; the actual usage depends on the task, model and client.

### Conversations and issue progress

When a project configures issue conversations, its catalog maps the discussion and supervision commands. An authorized developer can use the local conversation CLI or a Discord issue thread to ask questions, inspect status, run catalog skills, steer a supervised workflow and respond to approval requests. The conversation bridge and the Discord activity publisher are separate services: one handles dialogue, the other publishes worklog activity. See [issue conversations](docs/conversation-channels.md) and [Discord publisher](docs/discord-publisher.md).

Conversation settings can select a model and `low`, `medium`, or `high` reasoning effort independently for discussion, read-only inquiry during work, supervision, and project discussion. The settings are separate for Claude and Codex; see [conversation model and reasoning routing](docs/conversation-channels.md#conversation-model-and-reasoning-routing). Core and catalog AI adapters can be selected independently for the project; the catalog AI can also be overridden for one issue; see [AI adapter selection](docs/conversation-channels.md#ai-adapter-selection).

The project-owned `.ai-evo-prj/skills/config/progression.yaml` defines ordered stations, their catalog recipes and the target station for each supervisor profile. It can group stations into localized **macro areas**. `progressbar` and the project overview derive their progress from recorded station receipts and the current plan; the percentage is a workflow indicator, not a time estimate. The core does not infer a project's stations from recipe names. See [catalog skill routing and progression](docs/conversation-channels.md#catalog-skill-routing) and the [Acme example](examples/acme/progression.example.yaml).

For supported workflows, a developer may explicitly enable [autopilot](docs/autopilot-core.md) with a limited goal. The project must still check the grant at phase transitions and at each supported remote effect. Other remote writes require their own confirmation. Issue activity, waiting reasons and delivery evidence remain inspectable in the work area.

## Start a project

### Requirements

The supported first-run path begins in a cloned core checkout. You need Linux, Git with symbolic links, Python 3.11+, [uv](https://docs.astral.sh/uv/getting-started/installation/) and an installed, authenticated CLI for each enabled AI client. Delegated execution has additional [Linux process requirements](docs/execution.md#verified-adapter-versions).

```sh
/path/to/ai-evo-skills/bin/ai-evo-skills core install
cd /path/to/ai-evo-skills
bin/ai-evo-skills workspace init
```

`core install` synchronizes the core's locked Python environment and prints the next setup steps; it does not initialize an application. Interactive `workspace init` asks for the existing target application's Git root, a 3–6 letter namespace, enabled adapters and the physical locations of the project and work directories. By default, it creates `<normalized-project>-ai-evo-prj` and `<normalized-project>-ai-evo-work` beside the core checkout, links all three areas into the target and writes base project configuration and adapter entrypoints. Existing matching links are reused; conflicting paths are reported. For scripted use, pass `--project-root`, `--namespace` and one or more `--adapter` options, with optional `--project-dir` and `--work-dir`. `workspace init` can also run from an already linked application checkout; that mode creates missing project and work directories locally. Details are in [project setup](docs/project-setup.md#initialization-details).

Then run the checks and publish authored skills from the application checkout:

```sh
cd /path/to/application
.ai-evo/bin/ai-evo-skills workspace setup
.ai-evo/bin/ai-evo-skills catalog validate
.ai-evo/bin/ai-evo-skills workspace publish --dry-run
.ai-evo/bin/ai-evo-skills workspace publish
```

`workspace setup` checks the core link and environment, initialized project configuration and developer work area. It can repair safe local structure and reconcile providers declared by `.ai-evo-prj/setup.yaml`. If the project configures issue conversations, it also requires a valid `progression.yaml` whose mapped recipes exist in the catalog; incomplete configuration is reported with guidance. Setup does not create catalog skills or publish them. Read [setup synchronization](docs/setup-sync.md) for its readiness states and optional providers.

Initialization creates an empty catalog structure and a default effort profile, not ready-made project skills. Author a command or recipe, validate it, then publish its native links. For example, a project command named `acme-cmd-review` can be invoked in Codex as `$acme-cmd-review target=HEAD focus=security` or in Claude Code as `/acme-cmd-review target=HEAD focus=security`. The [first-skill guide](docs/first-skill.md) builds this example end to end.

The CLI groups operations under `core`, `catalog`, `workspace`, `runtime` and `work`. Run `.ai-evo/bin/ai-evo-skills --help` from the application checkout for available commands. `core update` fast-forwards the core checkout and synchronizes its environment; `workspace publish` updates only managed skill links in enabled AI clients.

## Documentation

| Guide | Covers |
|---|---|
| [Core component map](docs/component-map.md) | Which component or API to reuse for help, output compilation, rendering and delivery. |
| [First skill](docs/first-skill.md) | Installation, a complete command and a short recipe. |
| [Project setup](docs/project-setup.md) and [setup synchronization](docs/setup-sync.md) | Three-area bootstrap, publication, prerequisites and local providers. |
| [Authoring](docs/authoring.md), [recipe runtime](docs/recipe-runtime.md) and [execution](docs/execution.md) | Skill contracts, delegation, conditions, result passing and recovery. |
| [Command scripts](docs/command-scripts.md) | Project-owned deterministic helpers. |
| [Issue conversations](docs/conversation-channels.md), [Discord publisher](docs/discord-publisher.md) and [recovery runbook](docs/conversation-recovery-runbook.md) | Dialogue, progress, activity delivery and operational recovery. |
| [Issue autopilot](docs/autopilot-core.md) | Explicit delegation goals and remote-effect gates. |
| [Examples](examples/README.md) | Sample catalogs, recovery, runtime tests and operational runbooks. |
| [Changelog](CHANGELOG.md) | Unreleased changes and release history. |

## License

Maintained by [Graziano Ugenti](https://github.com/mecio). Copyright 2026 Graziano Ugenti.

AI Evo Skills is released under the [Apache License 2.0](LICENSE). Attribution notices are recorded in [NOTICE](NOTICE).

Command authoring: [single-source input schemas](docs/command-inputs.md) for AI and script commands.

Command results: [validated output templates and text compatibility](docs/command-outputs.md).

Command authoring: [AI and script execution contracts](docs/command-execution.md).

Catalog direct commands can register structured, snapshot-bound choices through
`human-input request` (JSON stdin, no answer argument). The core delivers these
questions through native Codex/Claude form elicitation, the active Discord thread
buttons, or the interactive CLI terminal. Answers are bound to request, adapter,
session and actor, expire after 30 minutes and are invalidated when evidence changes.
The catalog receives only the recorded selection and rechecks evidence before acting.
`tests/test_catalog_confirmation.py` covers this generic boundary; WIP confirmation
keeps its existing specialized protocol.


When a recipe pauses for a pending remote-effect gate in native Claude/Codex,
invoke the configured core MCP tool `confirm_remote_effect(issue, request_id)`.
The core presents the exact request in that adapter and accepts only the native
human response. Do not infer consent from chat or require the user to switch to
conversation CLI/Discord. After `approved`, resume the suspended step through the
ordinary recipe runtime and checkpoints; the tool itself neither publishes nor
executes recipes. Expired requests require fresh preparation, changed content a
fresh confirmation. See [native remote confirmations](docs/conversation-channels.md#remote-effects-in-the-active-native-adapter).
