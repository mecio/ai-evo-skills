# Issue conversations through CLI and Discord

The conversation service uses the same worklogs as recipes. Each managed Discord thread is bound to one active issue. The channel that starts the first conversation owns the issue. Another channel can use `!take` on Discord or `/take` in the CLI; the owner has 10 seconds to oppose with the matching prefix. Active work finishes before the handoff timer starts.

## Setup

The project needs `.ai-evo-work/` and a catalog-owned command index at `.ai-evo-prj/skills/config/conversation-routing.yaml`. The source catalog provides `skills/config/conversation-routing.yaml`:
The previous filename `conversations.yaml` is not read; rename that project file before starting conversation setup or the bridge.
The core [`ConversationRouting`](../tooling/src/ai_evo_skills/conversation_routing.py) reader opens only this project-owned file, validates it against the schema, and resolves `commands`, `handoffs`, and the context probe. It does not write catalog values. Runtime readers use the same validated loader; setup additionally checks referenced skill files and executable scripts.

```yaml
schema_version: 1
commands:
  issue_discussion: acme-cmd-discuss-github-issue
  issue_supervision: acme-cmd-supervise-github-issue-workflow
supervisor_control_script: scripts/acme-supervisor-github-issue-workflow
handoffs:
  implementation_plan: {kind: cmd, name: acme-cmd-report-github-issue-implementation-plan}
```

The core resolves these roles and checks that the discussion command is read-only and offline, both commands exist, and the control script is executable. The Acme example includes the mapped report command; replace its name when using another catalog. `handoffs.implementation_plan` maps `!plan-info` to a validated local script (`kind: local-script`, `protocol: 1`) or a project recipe/command. The local script runs without an AI adapter and returns the plan report as JSON. Omit the mapping if the project does not provide that handoff; `!plan-info` then reports that it is not configured. After configuring the Discord publisher, run the guided setup from an interactive terminal in the project worktree:

```bash
ai-evo-skills work conversations setup
```

It reads the catalog index without prompting for internal command or script names, checks the publisher, installs the locked Discord extra if needed, offers Git and GitHub identity defaults, asks for the Discord user ID, writes private configuration, and offers to start the bridge. It preserves an existing populated identity map. To configure without launching, run:

```bash
ai-evo-skills work conversations setup --no-start
```

Later, `work conversations start --adapter discord` runs the same first-run setup automatically if configuration is missing; with complete configuration it starts without prompts. Keep `setup` for explicit changes: `setup --override --no-start` lets you change the AI adapter and optionally your Discord identity while preserving other mapped developers. Stop the bridge before overriding its configuration. The publisher remains a separate process: start it with `work discord start`. Parent-channel issue creation requires the project recipe mapping. Follow-up storage can be configured in the private file described below. Old creation command fields are accepted for configuration compatibility but do not execute issue creation.

Setup creates `.ai-evo-work/conversations/config.json`, `.ai-evo-work/integrations/connectors/claude/model-routing.json`, `.ai-evo-work/integrations/connectors/codex/model-routing.json`, `.ai-evo-work/integrations/connectors/github/config.json` and `.ai-evo-work/integrations/connectors/discord/accounts.json` with private directories (`0700`) and files (`0600`). An existing `conversations/identities.json` is split into the provider files. Older top-level `discord/` and `connectors/` directories move into `integrations/connectors/` while the bridge is stopped. Before startup setup also makes existing conversation directories and regular files private, including per-issue language, cursor, and transcript files. Symlinks remain invalid; a failed permission repair is reported. The chat command must enforce `workspace: read-only` and `network: disabled`, have no remote capabilities, and return a JSON object matching its output schema. The conversation runner adds `response_language` (`en` or `it`) and `output_adapter` (`discord` or `cli`) to the resolved handoff after catalog planning. User-facing fields such as `response` and `reason` follow the language and use follow-up actions available in the receiving channel. English is the default language.

### Conversation model and reasoning routing

The developer-owned model rules live in `integrations/connectors/claude/model-routing.json` and `integrations/connectors/codex/model-routing.json`. Setup creates both files once, validates them on later runs, and preserves edits. Each has `schema_version: 1` and its own adapter name. For example, the Claude default is:

```json
{
  "schema_version": 1,
  "adapter": "claude",
  "routes": {
    "discussion": null,
    "inquiry": null,
    "supervisor": null,
    "project_discussion": null
  },
  "reasoning": {
    "discussion": null,
    "inquiry": null,
    "supervisor": null,
    "project_discussion": null
  }
}
```

The Codex file has the same entries with `"adapter": "codex"`. Edit the file for the adapter that will run the turn. Set a `routes` value to a model identifier supported by that adapter; `null` uses the native CLI model choice. Set a `reasoning` value to `low`, `medium`, or `high`; `null` uses the catalog effort profile. Model and reasoning can be set independently. For example, `"reasoning": {"discussion": "medium", "inquiry": "low", "supervisor": "high", "project_discussion": null}` applies a lower effort to read-only inquiries without changing their model.

| Role | Used for |
| --- | --- |
| `discussion` | Issue discussion turns |
| `inquiry` | Read-only questions arriving while issue work is active |
| `supervisor` | Supervisor turns such as `!run` and `!resume` |
| `project_discussion` | Discussion in the `issue-project` thread |

The runner passes the model as `--model` and the reasoning choice as `--effort` for Claude or `model_reasoning_effort` for Codex. An enforced catalog command model and its reasoning level take precedence over the conversation role values. Without an enforced catalog route, the role choices apply. An existing version 1 file without `reasoning` remains valid, with all reasoning values treated as `null`; setup preserves it. Invalid values block startup and setup. These files contain no credentials and can be committed in a Git-backed `.ai-evo-work` repository; setup does not commit them. Stop and restart the bridge after editing the files so later turns use the new values; an already running turn keeps its original settings.

### AI adapter selection

Setup's `ai_adapter` in `.ai-evo-work/conversations/config.json` is the initial default for both choices. Use `/switch-ai-core [codex|claude]` and `/switch-ai-catalog [codex|claude]` in the CLI, or the corresponding `!` commands on Discord. Without an adapter, these two commands display the effective current choice without changing it. Add `--help` to see the configuration file paths. In `issue-project`, `switch-ai-core` changes the core AI for the project and every issue, while `switch-ai-catalog` changes the default catalog AI for every issue. In a numbered issue thread, only `switch-ai-catalog` is available; it changes that issue across CLI and Discord. A later project-wide catalog switch supersedes an issue override. The previous `/switch-ai` remains accepted only in `issue-project` as a core-only alias and retains its no-argument toggle; `!toolbar` in `issue-project` includes both status commands and direct Codex and Claude choices; a numbered issue toolbar offers `!switch-ai-catalog`, `!switch-ai-catalog codex`, and `!switch-ai-catalog claude`. The diagnostic `!queue` remains available as a typed command. The no-argument command also shows these two choices beneath the current setting.

| Choice | Runs on the selected AI |
| --- | --- |
| Core | Project and issue discussions, inquiries, status translation, and supervisor turns |
| Catalog | Direct catalog commands and recipes invoked from an issue, the default AI for recipes planned by the supervisor, and issue-creation commands |

An explicit `executor` on a recipe step still selects that step's AI. The two project choices are stored separately under `.ai-evo-work/conversations/`; catalog issue overrides are stored under each issue's `conversations/catalog-ai.json`. An existing project `ai-adapter.json` selection supplies both project defaults until changed explicitly. A legacy issue `ai-adapters.json` choice remains a catalog fallback until the catalog choice is changed; core issue overrides no longer affect execution. `!status` displays both choices. A turn already running keeps its original AI; transcripts and issue worklogs remain available after a switch. A new native AI session receives recent transcript context, not another provider's private session state. Only the owning Assignee may switch an issue's AI while its work turn is idle. A project-wide switch takes effect on subsequent turns of every issue. Request `!toolbar` or `!status` again to see current button labels after a switch.

### Developer identity

The guided setup fills in your identity. GitHub identity and local Git email mapping live in `integrations/connectors/github/config.json`:

```json
{
  "schema_version": 1,
  "identities": [
    {
      "developer_id": "mario-rossi",
      "display_name": "Mario Rossi",
      "github_login": "mario-rossi",
      "git_emails": ["mario@example.com"],
      "git_names": ["Mario Rossi"],
      "role": "developer",
      "enabled": true,
      "can_create_issue": true,
      "repository_allowlist": ["owner/repository"]
    }
  ]
}
```

Discord account mapping lives in `integrations/connectors/discord/accounts.json`:

```json
{"schema_version": 1, "accounts": [
  {"developer_id": "mario-rossi", "external_user_id": "555555555555555555"}
]}
```

`github_login` must match an Assignee in `issue-metadata.json` to control that issue. Local metadata is the operational source: the catalog initializes it from GitHub once; afterward the Assignee list changes only through a manual edit. A mapped account that is not an Assignee may read status and ask questions, but may not start work or approve effects.

The identity file can be encrypted for transfer:

```bash
ai-evo-skills work conversations identities encrypt
ai-evo-skills work conversations identities decrypt
```

The password is requested in the terminal. `integrations/connectors/identities.json.enc` contains an AES-GCM encrypted portable copy of the combined mapping; the provider plaintext remains local and private. GitHub authentication itself remains with the `gh` CLI, so no GitHub token is copied into the worklog. Encryption does not change the format of the Discord publisher files.

## Catalog skill routing

The bridge owns the public command names and the authorization checks. The application project owns the catalog skill names. The shared mapping is `.ai-evo-prj/skills/config/conversation-routing.yaml`; setup copies the discussion and supervision roles into the private `.ai-evo-work/conversations/config.json`. The `implementation_plan` handoff is read from the project index when `!plan-info` runs, so changing that mapping does not require regenerating the private configuration. After changing a `commands` role, stop the bridge, run `work conversations setup --override --no-start`, and start it again so the private configuration receives the new name.

| Bridge request | Catalog target | Where the target is configured |
| --- | --- | --- |
| Issue discussion and read-only questions | `commands.issue_discussion` | `.ai-evo-prj/skills/config/conversation-routing.yaml` |
| `!run`, `!resume`, `!rebase-branch`, and replies to supervisor questions | `commands.issue_supervision` | `.ai-evo-prj/skills/config/conversation-routing.yaml` |
| `!resume` project actions | Optional `handoffs.workflow_actions` local script (`protocol: 1`): `inspect`, `revalidate`, `reconcile`; the catalog verifies recovery evidence, and the core validates `conversation-workflow-actions.schema.json`, ownership, and the current fingerprint | `.ai-evo-prj/skills/config/conversation-routing.yaml` |
| `!plan-info` | `handoffs.implementation_plan`, with `kind: local-script` and a validated `path`, or a recipe/command `name` | `.ai-evo-prj/skills/config/conversation-routing.yaml` |
| `!plan-progress` | The same `handoffs.implementation_plan` local-script report, rendered as issue title, structured metadata and next action | `.ai-evo-prj/skills/config/conversation-routing.yaml` |
| `!revise-plan` choices | `handoffs.plan_revision_choices`, with `kind: local-script`, `path`, and `protocol: 1` | `.ai-evo-prj/skills/config/conversation-routing.yaml` |
| `!revise-plan` preflight | Optional `handoffs.plan_revision_preflight`, with `kind: local-script`, `path`, and `protocol: 1`; returns `ready` or a JSON clarification before the recipe starts | `.ai-evo-prj/skills/config/conversation-routing.yaml` |
| `!revise-plan` base preparation | Optional `handoffs.plan_revision_base`, with `kind: local-script`, `path`, and `protocol: 1`; verifies and records the selected base before offering plan confirmation | `.ai-evo-prj/skills/config/conversation-routing.yaml` |
| `!revise-plan` deterministic application | Optional `handoffs.plan_revision_apply`, with `kind: local-script`, `path`, and `protocol: 1`; applies verified local metadata and returns the script receipt, or delegates a workflow that still needs a recipe | `.ai-evo-prj/skills/config/conversation-routing.yaml` |
| `!revise-plan` confirmed revision | `handoffs.plan_revision`, with `kind: recipe` and a validated `name` | `.ai-evo-prj/skills/config/conversation-routing.yaml` |
| Discussion in the `issue-project` thread | Optional `commands.project_discussion` | `.ai-evo-prj/skills/config/conversation-routing.yaml` |
| `!new-issue` recipe | `handoffs.issue_creation` with `kind: recipe` and a validated `name`; the core preserves the pending draft across turns | `.ai-evo-prj/skills/config/conversation-routing.yaml` |
| `!<catalog-skill-name>` in an issue thread | Exact command or recipe name supplied by the developer | Catalog entry name; no alias mapping |

`workflow_actions` is a project-owned local script. `inspect --issue N` returns a
JSON object conforming to `conversation-workflow-actions.schema.json`: a typed
`status` (`ready`, `none`, or `blocked`), `reason_code`, `fingerprint`, and at most
four named actions. `!status` presents `resume` only when available. Before
`!resume`, the core calls `revalidate --issue N --fingerprint SHA256` and
requires the complete response to match. `reconcile --issue N` may repair only
a project-defined, verified stopped assignment and must return `unchanged` or
`reconciled`. Identity, channel ownership, supervisor control, and recipe gates
still apply. Catalogs without this mapping retain the generic interrupted
assignment path; they cannot claim a released project checkpoint.

The `commands` roles point to commands in `skills/catalog/commands/`. The `implementation_plan` handoff may point to a local script in `scripts/`, a command in `skills/catalog/commands/`, or a recipe in `skills/catalog/recipes/` or `skills/custom/recipes/`. Setup rejects a configured handoff whose target file is missing; invocation checks the catalog entry and its declared kind. If the handoff is absent, `!plan-info` reports that it is not configured. Direct `!<catalog-skill-name>` requests search the catalog by exact name and require a unique match. Built-in bridge commands take precedence over direct names.

Projects put their own recipe names in the index above. `!progressbar` and the project `/overview` read
`.ai-evo-prj/skills/config/progression.yaml` for the ordered station list, each station's session prefix and
catalog recipe names, and the target station and display label for each supervisor profile. Copy the
[Acme progression example](../examples/acme/progression.example.yaml) with the Acme catalog or author a
project-specific mapping. A missing mapping is reported explicitly; a mapping to a missing or invalid catalog
recipe is rejected by `catalog validate`, `workspace setup` and `work conversations setup`. The bridge does not
start until the mapping is present and valid. The core no longer infers a station from a recipe name or fixes the
station count at 08.
The optional `macro_areas` mapping defines project-owned area IDs with `label_en` and `label_it`.
When present, every station names one area with `macro_area`. `!progressbar` shows the current area,
and the project `/overview` adds its localized label beside each calculable percentage. The current
area is the active station, or the next incomplete station when no active recipe is recorded.
Optional `skip_when` rules can omit a station when a later station starts, a named later station completes, or
a prior station's JSON artifact records a selected mode. The bar is based on completed session receipts in the
current attempt, with one extra percentage point for a validated current plan; it is not a time estimate.
When a current recipe has a verified runtime progress receipt, `!progressbar` adds its weighted completed-step
fraction within the current station and displays the current command and remaining step count. The recipe's
optional `progress.weights` live in its `recipe.yaml`; `progression.yaml` remains the station mapping. If the
plan or journal cannot establish the fraction, the bar keeps the completed-station estimate.

## CLI

```bash
ai-evo-skills work conversations cli --issue 42
ai-evo-skills work conversations cli --issue 42 --text '/status'
```

The CLI resolves identity from `git user.email` and the private mapping. Exit an interactive turn with `/exit`. Closing the terminal does not transfer ownership. To request ownership from another channel, use `/take`; the owner can oppose with `/oppose` within 10 seconds.

CLI commands include `/status`, `/progress`, `/progressbar`, `/plan-info`, `/revise-plan`, `/approve-plan <sha256>`, `/queue`, `/context [id]`, `/skill recipe [name]`, `/skill cmd [name]`, `/run supervised-local`, `/run supervised-draft-prs`, `/run supervised-branch-only`, `/resume`, `/rebase-branch`, `/take`, `/oppose`, `/stop`, `/approve <reference>`, `/revoke <reference>`, `/language en|it`, and `/help`. In Discord, use the same names with `!` instead of `/`, such as `!context` and `!language it`; the bridge reads these as text messages, not native Discord application commands. `!revise-plan` shows the current digest and the verified context and execution mode, which can change only through a matching coordinator checkout and renewed analysis or a revised stage 03 breakdown. Its buttons complete `workspace_mode` and `base_branch`, five values per page, with a button back to the menu. Choosing a value updates a draft for this issue; return to the menu to complete the other setting, then confirm the summary. `!revise-plan choices base_branch 1` provides the same list in the CLI. For projects with a `plan_revision_base` handoff, selecting a base branch verifies and records its issue-base declaration before the confirmation button appears. If the branch cannot be verified or recorded, the bridge explains the blocker and keeps the plan as a draft. The confirmed revision then updates the canonical plan in one step. `!revise-plan <sha256> workspace_mode=<value> [base_branch=<value>]` remains available for typed selection. `!plan-info` shows the implementation worktree and branch as dynamic read-only state, separate from the canonical Markdown and its SHA-256. The issue comes from the thread binding. A changed digest invalidates the old confirmation. Plan validation and GitHub publication authorization remain separate. The Discord thread starter and interactive CLI prompt advertise the language command. `!help` lists each issue command with a short description; `!<command> --help` shows its full instructions. Changing the language affects only the current conversation thread; the choice persists, and other threads keep their own choice. A new thread starts in English. Italian phrases remain accepted for explicit requests and confirmations. When `!status` displays a supervisor question or pause recorded before `!language it`, it translates that text into Italian in read-only mode and caches the result for later status requests. The original supervisor text remains the source for resuming the workflow. `!progress` reads the current run, latest supervisor event, recovery checkpoint and verified turn process from local records; it does not claim that a worker or Git state is live when those facts are not recorded. `!progressbar` counts completed station receipts in the latest attempt toward the target mapped to the supervisor profile in `progression.yaml`, marks mapped optional stations as skipped, and adds one percentage point (capped at 100%) when the current attempt’s canonical plan is approved. The point disappears when plan validation becomes stale or unavailable. The percentage is an estimate by stations and plan approval rather than time. The project `/overview` uses the same percentage. `!queue` shows the bridge message count for this issue and globally, the types of the next five messages for this issue, ownership handoffs, the active issue turn and native AI execution count. The bridge currently starts no subagents, so their count is zero. The bridge message count is an in-memory snapshot across all issues; it is unavailable in CLI and resets after a bridge restart.

`!skill` explains the available listing forms. `!skill recipe` lists project recipe entrypoints from the shared catalog and custom recipes; `!skill cmd` lists shared catalog commands. Add one name fragment, such as `!skill recipe resume`, to filter case-insensitively. Internal recipe steps and iterations are omitted. These listing commands do not execute skills.

In an issue thread, `!plan-info` (or `/plan-info` in the conversation CLI) invokes the `implementation_plan` handoff configured in `.ai-evo-prj/skills/config/conversation-routing.yaml` with the thread's issue number. The project skill decides the report content. The command uses the same Assignee, ownership and context checks as other catalog skill invocations. When the project configures `handoffs.plan_validation: {kind: local-script, path: scripts/<name>, protocol: 1}`, `/approve-plan <sha256>` validates the current canonical plan through a deterministic local helper. The bridge reads the current issue, attempt and digest, passes the authenticated developer identity as `actor`, verifies the receipt, then asks for a separate `/run <profile>` to continue. `!approve-plan` is the Discord form. This validation is a workflow and audit gate, not a cryptographic attestation against processes with worklog write access. `/approve <reference>` remains limited to remote effects.
For a ready local plan, `!plan-info` also offers the next supported Discord action: `!revise-plan` for incomplete metadata, `!approve-plan` for a complete plan awaiting approval, or `!run` after approval. **Approve plan** opens the current approval view in blue; **Confirm approval** is green because it records consent for the exact displayed digest. Once phase 04 has started, it offers `!resume` only for a verified stopped assignment; active or completed implementation has no next-action button. A successful `!revise-plan confirm` offers approval, and an approval receipt offers `!run` and `!plan-info`.
For a supervisor handoff that names supported bridge navigation, a project catalog output may include `next_actions` with one to three supported identifiers (plan_info, revise_plan, run_menu, status, sync_base, resume, investigate_error). The bridge validates the identifiers and renders command buttons without treating the handoff as an approval. `next_actions` is separate from `decision_request`; the two cannot be combined. For an existing `plan-settings-required` pause, `!status` offers `Piano` and `Completa piano` to the owning Assignee even if the historical supervisor output predates this field.
The core includes generic JSON response fragments for `next_actions`, `decision_request`, and `clarification_request` in the AI execution handoff only when the selected catalog command's output schema permits those fields. The project catalog supplies the workflow rule and current evidence; it does not duplicate the bridge response templates.
`!plan-progress` uses the same verified local report and next-action logic, but shows only the issue title, canonical planning metadata and the recommendation with its button.

Send an exact skill name as `!<name>` in the Discord issue thread, or `/<name>` in the conversation CLI, to execute a recipe or command found in the project catalog. For example, `!acme-recipe-resume-github-issue-workflow` passes the thread's issue number as the `issue` input and sends the recipe's final output back to the thread. The Assignee must own the conversation channel and select an issue context first. If the skill needs other required inputs, planning returns an error. The usual supervised `/run` or `!run` profiles remain available for advancing the issue workflow.

An unknown `!<name>` receives an immediate error when the name is absent from the project catalog. If it closely matches a built-in command, the reply suggests that command, for example `!pregress` suggests `!progress`. Valid catalog skills still enter the ordered work queue.

Activity emits separate events for command execution and recipe outcome. A command event is completed when its invocation succeeded; a schema-versioned recipe output with a typed `status` and `reason` then determines the recipe event: `completed`/`adopted` display completed, `input-required`/`incomplete` display waiting, and `blocked` displays failed. Recipe events carry `outcome_status` and Discord shows that exact enum value. The mapping never reads the prose reason. Supervisor receipts and the project report remain the authority for workflow completion. Older activity events are not rewritten.

`!status` (or `/status` in the CLI) lists the conversation turn, issue workflow activity and latest supervisor state on separate color-coded lines. An unmatched recipe or step start appears as `Workflow: in progress (recorded)` while the supervisor is active or its state is unavailable. If that supervisor was interrupted, the workflow line instead says `interrupted`, and a separate line reports the interruption time and a verified execution timeout when its local diagnostic exists. The next action follows the evidence and safeguards in the [operational recovery runbook](conversation-recovery-runbook.md); `!resume` is suggested for a consistent interrupted assignment or verified recovery checkpoint, provided no turn, stop request or question remains pending. This describes recorded local evidence, not a live process check. The workflow section also shows the last recorded event and the last note when a later transition obscures it. A separate line always marks AI process liveness as unverified. Status reports the core and catalog AI adapters separately. The supervisor turn uses the core adapter; its recipe plans use the catalog adapter as their default, while explicit step executors and catalog model routes still apply. When the latest supervisor run is paused, status also reports its reason and a resolution hint. After a branch-only run pauses for a rebase with `publication_authorized` missing, `!rebase-branch` explicitly requests rebase and branch republication. The command is limited to the issue's Assignee and owning channel and delegates to the catalog supervisor with `requested_action=rebase-branch` and `input_overrides={"publication_authorized":"true"}`. The catalog must recheck the current workflow report and remote-effect guards before any push. The command never requests a pull request.

`!resume` (`/resume` in the CLI) asks the catalog supervisor to continue an interrupted assignment or a later `incomplete` recovery segment. The owning Assignee must issue it from the owning channel with a verified issue context. For the first turn, the core checks that supervisor state, assignment and run are consistently interrupted. For later turns it requires a versioned `04-implementation-recovery.json` in the current attempt, matching the latest released assignment or a prior released assignment linked by the latest run’s verified `implementation-recovery-begin.json` receipt. The checkpoint must preserve its `turn_id`, profile and ancestry ending at the declared `origin_assignment_id` interrupted run. It validates the checkpoint base and head OIDs and status digest formats, and rejects a completed implementation session or a checkpoint with uncertain remote effects. Both paths forward `requested_action=resume-interrupted-implementation` with a new `turn_id`. A pending question, stop request or active turn blocks the request. The catalog verifies the worktree, Git state and runtime journal before continuing; it may return another durable `incomplete` checkpoint for a later `!resume`. This command does not change autopilot consent or authorize remote effects.

Discord acknowledges free-text issue messages immediately, then sends a separate answer or error after processing. While a supervised recipe is running, Discord serves `!status`, `!progress`, `!progressbar`, `!queue`, and informational questions through a separate read-only turn. That turn reads the current worklog status and does not take the implementation lock, answer pending supervisor inputs, approve effects, or start another workflow. The original message also remains in the ordered queue; replay uses the recorded response and Discord delivery marker, so a reconnect cannot duplicate an action or visible reply. Work requests and confirmations wait for the operational turn. `! status` is accepted as `!status`.

The bridge processes messages in arrival order within each issue thread. Different issue threads
have independent workers, so a long recipe in one issue does not delay `!plan-info`, `!approve-plan`,
or other work in another issue. The parent channel and `issue-project` retain their own ordered
workers. Issue work still uses its issue-scoped state and ownership checks.

Before each supervisor recipe transition, the core obtains a project [Oracle grant](next-step-oracle.md) from the current verified snapshot. The assessor sees the permitted candidate set, and the host rejects a prepared recipe outside it. Unmapped states use a separate read-only Oracle AI session configured by the project; the proposal is constrained to verified candidates and does not authorize an effect.\n\nA supervisor outcome consults the project-configured [next-step Oracle](next-step-oracle.md). Typed catalog facts and allowlisted declared actions select navigation; no free-text reason is parsed. The result appears as buttons on Discord and commands in CLI, Codex, and Claude. A stopped turn without a mapped route offers investigate-error for read-only diagnosis. A suggested action is never an approval or a bypass of the supervisor release gate.

When a project supervisor returns an optional `decision_request` with one question and two to four
explicit options, Discord shows one button per option and a **Discuss** button. Clicking an option
answers only that saved question and resumes the supervisor with the chosen option; a button for
an older question is rejected. **Discuss** asks for a read-only explanation and leaves the
question open. The CLI displays the same options with `/choose <question-id> <option-id>` and
`/discuss-choice <question-id>`. The supervisor keeps its full `reason` in the worklog; the guided
reply shows the current question and each option's consequence. Supervisors without
`decision_request` retain their existing text handoff. Plan validation and remote effects still
pass their specific gates.
For a registered base that is only behind its local remote-tracking ref, the catalog
can return `next_actions: ["sync_base"]`; the active adapter shows **Sync base**
(`!sync-base` on Discord). The direct command rechecks the plan, attempt, ownership,
Git state, and fast-forward condition. A supervisor question cannot offer
`accept_local_head` without a validated command to consume it; clicks on older
versions of that choice are rejected before starting a new supervisor run; `!run`
reevaluates the base and offers the guarded action only when the local Git evidence
supports it.

### Context selection

The bridge shares one service across the repository's linked worktrees. Before its first AI turn for an issue, the core asks the catalog's context probe for eligible coordinator checkouts and existing issue evidence. Proven evidence selects the matching checkout; otherwise the issue Assignee uses `!context` to list choices and `!context <id>` to bind one. A conflict or unavailable checkout stops the turn. The binding is stored under the shared `.ai-evo-work/conversations/context/` directory, so the launch directory does not decide which project checkout receives work. The core runs catalog commands from the bound checkout and checks the binding again for each turn. The catalog can check it at recipe boundaries with `work conversations context verify`, passing the repository root, issue or draft ID, worklog session, and expected checkout identity; `verified` permits a managed conversation, `unmanaged` denotes a local workflow without a conversation, and `unbound` or `mismatch` blocks it.

Free text first goes through a read-only catalog command. A work proposal for the issue can start the supervisor only when the message clearly requests action and the actor is an Assignee; the remote profile must be named explicitly. Separate work can be recorded in the configured follow-up file on explicit request, without executing it.

## Discord

First configure the Discord publisher as described in [discord-publisher.md](discord-publisher.md). The bot needs the `message_content` Gateway intent enabled in the Discord application settings. Run `work conversations setup` to prepare the bridge environment, then run:

```bash
ai-evo-skills work conversations run --adapter discord
ai-evo-skills work conversations start --adapter discord
ai-evo-skills work conversations status --adapter discord
ai-evo-skills work conversations stop --adapter discord
ai-evo-skills work conversations restart --adapter discord
```

`run` stays in the foreground; `start` launches a separate process. `restart` stops that process and starts it with the existing configuration. If issue turns require recovery after stopping, it reports them without starting the bridge. The bridge receives issue dialogue only in managed publisher threads. In the parent channel or `issue-project` thread, `!new-issue` starts the project-mapped issue creation recipe for a mapped developer with `can_create_issue`. The developer selects a checkout with `!context <id>` before the first design turn; the choice belongs to that draft and is promoted to the issue after verified creation. The core stores a draft per actor and channel, verifies text approval, and requests remote creation authorization in a later turn. If the remote call has an uncertain outcome, creation stops for manual reconciliation. On connection, the bridge rereads REST messages from its local cursor. On first startup it sets the parent channel cursor without replaying older history. Bot messages, webhooks, DMs, archived threads, and attachments do not start AI turns. Long replies are split into parts with delivery markers; the Discord client disables mentions.

`restart` returns `busy` without signaling the bridge while an issue turn is active. Retry after the turn finishes.

`status` and `restart` restore private permissions on existing conversation files before reading the bridge PID or issue state. They reject symlinks and other unsafe paths rather than changing them.

Conversation replies use colored symbols for quick scanning: 🔵 information, 🟦 workflow or handoff result,
🟡 requested input, 🟣 approval or ownership request, 🟢 a created PR, and 🔴 errors. These symbols do not
change the underlying conversation status or the activity publisher's separate feed.

## Remote confirmations and recovery

When a supervisor recipe pauses on an exact pending remote effect, the catalog
returns its typed request ID. The core compares it with the current gate request
and presents the frozen question in the active adapter. Approval does not execute
the effect. For a project-mapped recipe journal recovery, `!resume` (`/resume`
in the CLI) asks the catalog to certify the original journal and approval. The
host can then recover a previously successful prefix and execute only a direct
command suffix from the preserved plan. The project rechecks the journal just
before execution, and the effect command rechecks the remote version and gate.
No AI step or successful command is replayed.

A catalog helper requests confirmation before each remote effect with `work conversations effect request`. When the same effect is about to occur, it calls `effect authorize` with a freshly read resource version. After remote verification, it calls `effect complete`. The request is tied to issue, attempt, effect (`push_branch`, `pr_create`, `pr_update`, `pr_draft`, `issue_label`, `issue_create_child`, or `issue_link_child`), target, and a SHA-256 digest of the version. It expires after 30 minutes and can be consumed only once. `effect status` also shows confirmations that are already approved or consumed. Consumption without a verified outcome blocks later effects for the issue until an operator reconciles the result. `!approve <reference>` on Discord, `/approve <reference>` in the CLI, and an explicit sentence naming the effect, issue, and attempt use the same state. The matching `revoke` command cancels a pending or approved request; `stop` revokes the current confirmation before ending the turn. Autopilot can authorize only operations present in the current decision and allowed by its goal: `branch-only` permits branch publication, while `draft-pr` also permits the guarded PR operations. Issue labels and child coordination remain subject to their separate effect checks; unsupported effects still require an explicit confirmation or are rejected.

In parallel project jobs, checkpoints remain in the epic session. Before a push or PR, the catalog records provenance in the sub-issue attempt. The gate uses the sub-issue's issue, Assignee, repository, and attempt. Inconsistent metadata or provenance stops the effect for reconciliation.

`!stop` on Discord or `/stop` in the CLI signals the turn process only after verifying the PID and Assignee identity. The core verifies the supervisor assignment with the configured script before interrupting it. If ownership cannot be proven, it leaves the issue in `recovery-required`:

```bash
ai-evo-skills work conversations status --adapter discord
ai-evo-skills work conversations recover --issue 42
```

Recovery rejects a still-running process or an active assignment belonging to another owner. An older released, completed, or interrupted assignment does not block clearing a later dead turn. The bridge log is `.ai-evo-work/conversations/runtime/discord.log`; the transcript and ownership state are in the issue directory. If the wrapper died without proof that its process tree was cleaned up, use `recover --issue 42 --process-tree-verified-dead` after manually checking its children. The option does not bypass active assignment owner verification.

When catalog evidence reports a conflicting issue context, free-text messages remain available for read-only diagnosis. The chat receives the conflict evidence and conversation history from the bridge repository checkout, without selecting or changing an issue binding. Its existing read-only workspace and disabled-network policy remain mandatory. Proposed actions and follow-up writes are not executed, and free text does not answer pending supervisor inputs while the conflict persists. Workflow and direct skill execution still require a verified context. Resolve the evidence conflict before resuming operational work.

### Autopilot from the conversation

Use `!autopilot enable`, `!autopilot status`, and `!autopilot disable` in Discord (replace `!` with `/` in the CLI). The issue comes from the thread. Only the owning Assignee may enable or disable; mapped readers may inspect status. Enable records consent without starting work. If the current attempt has no goal yet, consent stays `awaiting-goal` and grants no operations until an explicit `!run supervised-draft-prs` selects `draft-pr`, or `!run supervised-branch-only` selects `branch-only`. `supervised-local` does not select a remote goal. Free-text AI proposals cannot activate pending consent. An existing goal is preserved on re-enable and conflicting run profiles are rejected. Disable revokes consent, and new attempts require their own enable. Enabling does not bypass context verification or repair a conflict; status and disable remain available during a conflict.

### Command help

Append `--help` to any bridge command, for example `!run --help`, `!autopilot --help`, `!autopilot enable --help`, or `!approve --help`. Help shows syntax, purpose and an example in the conversation language; Discord examples use `!`, CLI examples use `/`. It does not execute the command, change ownership, approve effects, or require a resolved Git context. `!new-issue --help` also works in the parent creation channel without starting a draft. `!<catalog-skill-name> --help` explains the bridge invocation after checking that the skill exists; it does not plan or execute the skill. Normal identity checks still apply.

## Project conversation: issue-project

`work conversations cli --project` opens a permanent project discussion without an
issue number, Assignee list or active issue worklog. `issue-0` is not an alias.
Mapped identities must have access to the configured repository. Select the eligible
checkout with `/context <id>`; `/issues`, `/context`, `/status`, `/help`, `/language en|it`,
`/skill recipe [name]` and `/skill cmd [name]` are available. Skill listings work
before selecting a checkout. `/issues` lists open issues assigned to the mapped GitHub
account in the configured repository; the Italian request `elenca le issue github aperte a me assegnate`
does the same. This authenticated GitHub read needs no checkout and reports an error if
the bridge host cannot reach GitHub. Discord acknowledges the lookup before the ordered
worker calls GitHub, then sends the list or an error. `!issues parser release` filters
the assigned issues to those whose title or milestone contains both terms, ignoring
case. Commas also separate terms, and quotes keep a phrase together, for example
`!issues parser "December Release"`. Results are limited to 1000 issues read from GitHub
before filtering; the response reports when this limit is reached.
`/overview` (`!overview` in Discord) lists local issue worklogs for the configured
repository with the saved supervisor status, completed-station percentage and a live
PID check for each issue turn. It needs no checkout or GitHub request. The percentage
counts workflow stations, not elapsed time; `—` means no calculable goal is recorded.
Each issue row uses the saved supervisor status color: yellow for active, purple for
paused, green for completed, red for interrupted or inconsistent records, and white
when no run is recorded.
An active supervisor assignment alone does not establish a live AI process.
Command and catalog-skill `--help` also work without a
checkout; workflow commands and direct skill execution require a numbered issue.
AI project discussion is read-only and offline; action proposals never start a supervisor.
In the Discord `issue-project` thread, `!new-issue` resolves the project-owned
`handoffs.issue_creation` recipe when the mapped developer has `can_create_issue`.
The Discord adapter retains the draft and asks for its checkout with
`!context <id>` when missing. It then sends typed inputs and the stable
pending session to the core recipe bus. The bus resolves the project mapping
and invokes the ordinary recipe planner/runtime for each dialogue turn. It validates the structured
reply, requires explicit approval of the unchanged title, body and Assignee, and
requires a separate authorization for the GitHub write. The create phase invokes
the same recipe and pending session with the exact approved draft. An uncertain
remote outcome remains stopped for reconciliation; the core never creates twice.
This also works when the publisher parent is a Forum or media channel, where users
cannot send a message directly to the parent.

`!issue <number>` previews an existing GitHub issue in the project repository, including
its title, description, state and assignees. `!import-issue <number>` registers that issue
in the active worklog: it creates `issue-<number>/issue-metadata.json` when the worklog is
absent, or keeps an existing worklog and its metadata. The enabled Discord publisher
then creates or recovers the managed thread under the configured parent. An archived
worklog must be restored first. Importing does not create or edit a GitHub issue.
The Discord bridge processes `issue-project` messages on a dedicated ordered worker,
so an active numbered-issue workflow does not delay these project commands. Project
messages still run in arrival order, including issue creation and import operations.
`!usage` (`/usage` in the CLI) reads the configured AI adapter's remaining allowance
without starting an AI turn or selecting a checkout. For Codex it queries the local
authenticated app-server and reports the primary window's remaining percentage and
reset time when available. For Claude it runs `claude -p /usage --output-format json`
and reports the remaining session and weekly percentages when the installed CLI
exposes them. The bridge reports unavailable
when the command or its structured usage result cannot be read.
When a native Codex or Claude command fails with a recognized usage or credit limit,
the bridge posts an alert in `issue-project` in that thread's selected language.
It sends one alert per adapter until a later AI command succeeds. The alert does not
include private CLI output.
`!help` lists these commands; append `--help` to one for its syntax and details.

Catalogs may add the optional `commands.project_discussion` role to
`skills/config/conversation-routing.yaml` (schema version 1). The command must enforce
`workspace: read-only`, `network: disabled`, no capabilities, and structured JSON output.
Inputs are `repository`, `developer_id`, `developer_message`, `conversation_context`;
the runner supplies `response_language`. No `issue` input is passed. Output requires
`status` (`answered`, `clarification-required`, `out-of-project`, `action-proposed`)
and a nonempty `response`. See `examples/acme/catalog/commands/acme-cmd-discuss-project`.
Setup resolves the role into `project_chat_command` and asks for `project_repository`.
Existing catalogs without the role continue to work.

Conversation setup automatically creates `.ai-evo-work/issue-project/` with
`project-metadata.json` and private `conversations/` storage. It creates or reuses
one `issue-project` Discord thread under the publisher's configured parent and
saves `project_thread_id` in the private `conversations/config.json`, even with
`--no-start`. Repeated setup reuses the saved ID; a unique existing named thread
is recovered if no ID was saved. Multiple matches, locked threads or parent/repository
mismatches stop setup. Archived threads are reopened. Restart the bridge afterward. Routing uses the configured ID, never the displayed name; archived,
locked or differently parented threads are rejected. The project configuration requires
both `project_chat_command` and `project_repository` (owner/name). State, transcript,
language, recovery cursor and checkout selection live under
`.ai-evo-work/issue-project/conversations/`. The selected checkout is revalidated per turn;
`project` does not select or imply a Git branch. Read-only discussions do not use issue baton
ownership. The parent-channel creation flow remains available for text and announcement parents.

Setup migrates the earlier `conversations/issue-project/` storage into the new project
folder when no destination exists; conflicting directories require reconciliation.

Explicit file decisions such as `scartarli`, `adottarli`, or `spostarli` (also `discard them`, `adopt them`, or `move them`) can resume a saved supervisor wait. Adoption replies open the exact WIP question in the same conversation; a subsequent Yes/No answers only that pending snapshot. For the other choices, the bridge preserves the saved profile and passes the question plus literal reply through `developer_instructions`; the supervisor must validate that the answer matches the question before acting. Only the owning Assignee may resume, the context must still be valid, and replies older than the question or from another attempt cannot consume the wait. Questions and negated choices remain discussion. Historical waits without a saved profile, attempt and timestamp need a new supervisor response before this routing is available.


### Human WIP adoption in the originating adapter

The project supervisor requests this flow with a structured `decision_request`
containing the option `adopt-wip`. The bridge replaces the proposal with a verified
WIP question in the current Discord thread or CLI conversation. Answer Yes/No or
use the Discord buttons. No additional navigation command or typed digest is required.
Free-text “adopt them” can open the same question; `/adopt-wip` remains an optional
administrative alias. Confirmation is bound to the owning Assignee, adapter,
conversation, request ID, expiry and exact WIP snapshot. Another channel, stale
button, earlier message, changed WIP or changed released-run identity cannot approve.
`status` can redisplay the pending question in its original conversation.

The core records the request in the private conversation store; the project-owned
`handoffs.wip_adoption` validates state and records the human authorization before
adoption. A refusal writes no authorization. Resume and remote effects remain separate.
The project handoff supports `inspect --issue N` and
`approve --issue N --expected-sha256 DIGEST --actor ACTOR`, with optional origin
`--adapter`, `--session-id`, `--request-id` for compatibility with administrative
callers. These producer arguments are not model tools. The bridge supplies them
from the authenticated message; the model cannot supply the answer.

### Native Codex and Claude

The core provides a local stdio MCP server named `ai-evo-human-input`. The client
starts this process; it is not a separately hosted network service. Its tools
connect the client to the existing catalog runtime and trusted human-input flow:

| Tool | Purpose |
| --- | --- |
| `execute_catalog_command(command, inputs)` | Execute a direct catalog command with validated inputs/outputs and present supported structured catalog questions. |
| `confirm_wip_adoption(issue)` | Ask the human to authorize adoption of the exact verified WIP snapshot. |
| `confirm_remote_effect(issue, request_id)` | Ask the human to approve an existing remote-effect gate; does not publish or resume the recipe. |
| `answer_refinement_question(issue, artifacts_dir)` | Present one validated paused refinement question in the active Codex/Claude client and return a scoped answer envelope for replanning the same recipe attempt. The model cannot pass the answer as an argument. |
| `resume_recipe_suffix(issue, artifacts_dir)` | Present the existing catalog choice in the active Codex/Claude client, verify the original recipe journal and checkpoint, then retry only its paused final command. The model cannot supply the choice. |

For a direct script command that returns a catalog-owned question with
`command`, `issue`, `question`, `options` and `snapshot`, the wrapper registers
the exact question with `catalog_confirmation` before presenting it to Codex
or Claude. The answer is recorded in that native adapter, and the command is
re-executed against its current inputs. An interactive CLI command uses the
same registration before asking on its terminal. The catalog remains
responsible for mapping each option to an executable action and revalidating
the answer at recipe entry; the core does not select a project recipe.
Managed conversation turns pass their output adapter explicitly to the child
process, so a CLI question cannot be registered for Discord by default.

`execute_catalog_command` is not a fallback for `confirm_remote_effect`: a pending
remote effect requires its dedicated confirmation tool. The AI can request a
question, but cannot supply human consent in the tool arguments. See
[remote-effect confirmations](#remote-effects-in-the-active-native-adapter) for
the scope, identity and expiry checks.

The `ai-evo-human-input` MCP server exposes `confirm_wip_adoption(issue)`. It first
prepares the verified snapshot, then sends a form elicitation to the native client.
The confirmation appears inside Codex or Claude. Only that client's response to
the pending JSON-RPC request can confirm; tool arguments accept only the issue,
never `confirm`, an actor or a fabricated authorization. The checkbox defaults to
false. Decline, cancel, disconnect, unrelated response IDs or a client without form
elicitation support cannot authorize. The result remains in the same adapter.

Normal `setup-sync` registers this server for enabled Codex/Claude targets when the
project provides `handoffs.wip_adoption`. It preserves other MCP entries in
`.codex/config.toml` and `.mcp.json`; conflicting entries fail instead of being
replaced. `human-input install` offers the same optional setup repair. This is
one-time client configuration, not a command required to confirm each adoption.
Reload already-open native clients after configuration and use their normal MCP
server trust controls. The launcher is `human-input serve --workspace ROOT
--adapter codex|claude`; it runs on the trusted client host, not as a worker shell
subprocess. The local OS identity is recorded for native sessions; Discord/CLI
retain their mapped developer identity. The project revalidates the host/worktree.

The shared Python port is `prepare_wip` → adapter question → `resolve_wip` in
`human_confirmation.py`. Native tests exercise the JSON-RPC exchange, and project
integration tests run the real stdio server with actual WIP receipts. They do not
claim a live-client UI test. A noninteractive/headless client without elicitation
stays blocked; never convert agent-writable stdin into human consent or silently
move the question to another adapter.

Reference protocols: [Codex app-server elicitation](https://developers.openai.com/codex/app-server/)
and [Claude MCP elicitation](https://code.claude.com/docs/en/mcp#respond-to-mcp-elicitation-requests).
Deploy matching core and project versions; source changes do not restart a bridge.


The catalog is adapter-neutral. Its structured output may carry an `input-required`
WIP adoption request. Native clients use the core MCP `execute_catalog_command`
wrapper for interactive direct commands: it validates inputs through the existing
runner, receives the catalog question, elicits the answer in the active client, and
returns the validated result rendered through the catalog Markdown template.
The model cannot supply consent as a tool argument. Unsupported request kinds or
clients without form elicitation stop without authorizing. Conversation adapters
retain the compatible supervisor decision contract and bind replies to their
current actor, session and request. No mandatory extra human command is introduced.

## Offline output capture

For local workflow acceptance, use the [test output adapter](test-conversation-adapter.md)
with `work conversations start/run/status/stop/restart --adapter test`. This captures
structured outbound messages and does not simulate inbound chat or human consent.


### Issue preview import button

In the project thread, `!issue N` renders the packaged
`templates/discord/issue_preview.json.tpl` (Italian/English) and returns a
structured `OutboundMessage.actions` entry for mapped developers. The Discord
sink converts that action into the `!import-issue N` button; it never discovers
commands by parsing the issue description. Text retains the typed-command fallback.
Observers can preview the issue but are not offered an import action.

The gateway accepts this button only on a bot-authored message in the configured
project thread under the managed parent. A click re-enters the existing command
router as the clicking user: identity, repository access, developer role, publisher
configuration and archived-worklog checks run again. Repeated imports use the
existing publisher/thread recovery behavior. Previewing alone creates no worklog
or thread. The template supplies presentation, not authorization.


### Finite command choices

`!language` without arguments presents **Italiano** and **English** buttons in
project and issue threads; it does not change the conversation language until a
choice is submitted. The same selection on CLI lists `/language it` and
`/language en`. Unsupported explicit values remain errors.

Core-owned finite choices belong in `templates/discord/command_choices.json.tpl`
and are rendered by `command_choice_response` as text plus structured actions.
Use this pattern when a command has explicit supported choices; do not infer
executable buttons from free-form response text. The adapter renders actions and
routes clicks through the same command handling and authorization as typed input.
Adding a choice also requires validating its command in the adapter's allowed
routing and testing its effect and replay. No generic arbitrary command button
execution is introduced.


### Refine an existing issue before implementation

In the issue thread, use `!refine` (CLI: `/refine`) to review its definition through
the project-mapped recipe. This is separate from `!revise-plan` (technical plan
settings) and `!run` (the supervisor's configured entry point). The issue comes
from the thread, never from an extra issue argument. External terminal callers use:

```bash
.ai-evo/bin/ai-evo-skills work conversations cli --issue 123 --text '/refine'
```

The project declares the role in `.ai-evo-prj/skills/config/conversation-routing.yaml`:

```yaml
handoffs:
  issue_refinement: {kind: recipe, name: acme-recipe-01-refine-github-issue}
```

Use your catalog's recipe name. Missing mappings, missing recipes and non-recipe
mappings fail without executing a fallback. The owning Assignee and bound context
are required. Pending questions/stops and active work must be resolved first.
The recipe's normal input resolver reads `.ai-evo-work` and retains attempt,
checkpoint, WIP and remote-effect guards. A plain `!refine` never requests a new
attempt implicitly. If intentionally returning to refinement, supply the reason:

```text
!refine --new-attempt The requirements now cover renewal dates and duplicate prevention.
```

The core passes only `new_workflow_attempt=true` and `reason`; the catalog decides
whether the transition is safe and preserves previous artifacts. It does not
supply manual session overrides or approval flags. An incompatible resolver
recommendation stops planning instead of executing another recipe. Refinement
runs the mapped recipe; it does not start the supervisor, enable autopilot, or
authorize issue edits. Use `!run` afterwards when ready to proceed.

The issue toolbar offers `!refine` under **Plan**. The catalog-AI selector
opens its existing submenu under **Settings**. CLI help and Discord
`!refine --help` describe the same command.


### Guided issue context selection

When `!run <profile>` or `!refine` has no bound issue context, the core asks for
an eligible checkout instead of returning a missing-context error. Discord renders
up to 25 context buttons; CLI and other adapters show `context <id>` instructions.
`!context` also opens the chooser. Existing conflicting evidence still blocks selection.

Each button belongs to the requesting developer, adapter, thread and issue, expires
in 30 minutes and is consumed once. The core rechecks ownership, Assignee, pending
work/questions, the existing binding and the eligible checkout before binding it.
After a button selection, Discord offers **Continue** for the exact explicit run
profile or refinement command. Selecting a context does not start work or authorize
publication. Manual `context <id>` remains supported; repeat the original command
once the context is selected. Commands with a refinement reason are shown as text.


Conversation language and adapter are core execution-plan metadata, separate from
catalog inputs. Closed input schemas remain enforced for host, AI and script
commands. When a catalog explicitly declares `output_adapter`, the runner validates
and forwards its selected value. Execution failures before native artifacts exist
are retained privately as `runner-failure.json`; Discord receives only the generic
failure message, never raw subprocess diagnostics.

The catalog's permanent `conversation-entry` scenario runs Discord normalization,
thread binding, context buttons, `CatalogAgentRunner`, public runtime commands, the
host supervisor and recipe 02 with actual catalog gates. Only native AI responses
and Discord REST are fixtures. It proves the old metadata injection fails the same
positive acceptance test, using a private mutant package, without reverting the
live core checkout. See the catalog's `docs/local-workflow-tests.md`.

Recipe input resolvers receive the selected enabled adapter as execution context,
including a catalog-adapter override chosen by the conversation. Context references
in direct script arguments must never be evaluated without that context. Unknown
or disabled adapters fail before the resolver script starts.


### Structured workflow entry choices

A catalog may return a deterministic initial question from its host lifecycle
`start` result. The host persists this result and skips semantic AI assessment.
A `decision_request.resolution` of kind `workflow-entry` binds the three option IDs
`analyze`, `refine`, and `adopt` to a released `assignment_id` and evidence fingerprint.
The core forwards the selected option as the typed `workflow_entry` command input;
it does not turn it into free-form developer instructions or choose a recipe name.
The catalog owns recipe mapping, fresh-evidence checks, consumption and policy.

Choosing an entrypoint is not publication approval. Assignee, channel ownership,
attempt and pending-question guards continue to apply. A changed checkout or local
history requires refreshing the question. A supervisor `run-NNN` is distinct from
a workflow `attempt-NN`; neither label implies the other exists.


`!run` without a profile is navigation: it opens Local / Branch only / Draft PR
before context and plan-completion checks, without starting work or enabling
autopilot. The explicit profile selection retains those execution checks.
An `analysis-only` plan report is stage 02 evidence, not an incomplete stage-04
plan; stage 03 and its catalog gates remain responsible for establishing the plan.
Ready plans still require workspace mode, base branch and their existing approval.


### Remote effects in the active native adapter

The existing `ai-evo-human-input` MCP server also exposes
`confirm_remote_effect(issue, request_id)`. Call it for a pending gate returned by
a publication step. It reads the structured request from the core store and
presents its effect, target, attempt, content/resource digest and expiry in the
current Claude/Codex client. No extra user command or second CLI conversation is
required. CLI and Discord continue using their existing conversation approvals.

Only the native elicitation response can approve. Tool arguments cannot contain
consent, identity or a resource digest. The local Git email must resolve to an
enabled developer allowed on the repository and assigned to the issue, as for the
conversation CLI. This mapping is rechecked after the human answers. The receipt
records developer, adapter, server session and local OS identity in `approved_by`.
The gate atomically checks the original pending snapshot and expiry before approval;
its ordinary consume step still checks attempt/target/version and prevents replay.
Expiry limits when the user may answer, preserving existing gate semantics.

Approval does not execute a remote write or resume a recipe. The caller resumes
the suspended step via the ordinary recipe runtime with original inputs and
checkpoints. No transport fields are injected into catalog input/output schemas.
An expired request must be prepared again; changed content needs a fresh request.
A declined/cancelled/disconnected or unsupported client cannot authorize. Do not
infer authorization from free chat or launch a worker-owned MCP server.

After updating, reconnect/reload the MCP server in an already-open native client.
In Claude Code, keep the conversation open, run `/mcp`, select
`ai-evo-human-input`, then choose **Reconnect**. This reloads the server and its
tool list without closing the conversation. Check that `confirm_remote_effect`
is available before retrying a pending publication; do not switch to a different
approval channel just because the old tool list is still loaded. See the
[Claude MCP documentation](https://code.claude.com/docs/en/mcp#tool-availability).
For Codex, use the MCP reconnection or reload controls available in that client;
the Claude slash command does not apply to Codex.
Existing workspace setup registration is reusable. Tests in
`test_native_remote_confirmation.py` use real gates, private identity storage and
Git repositories, simulating only the native client protocol. They cover both
adapters, stale/changed/expired requests, changed identity/Assignee/attempt,
rejection, missing capability, foreign responses and single consumption. A live
Claude/Codex UI check is still required on the user's client version.


### Resume a released implementation before its first checkpoint

A project may map `handoffs.implementation_recovery` to its local workflow report
and `handoffs.implementation_recovery_recipe` to the corresponding recovery recipe.
If a recovery turn has a verified begin but ends before the first test receipt
or checkpoint, `!resume` may interrupt only that matching active assignment
after the host runtime has ended and conversation work is inactive. The
catalog then checks its begin identity and unchanged Git snapshot before
continuing at the recorded phase. An active host, test receipt, changed
worktree, or mismatched assignment blocks automatic interruption.
When a released supervisor run has no recovery checkpoint, `!resume` asks the
project report whether the original implementation is recoverable. The core
checks the issue, mapped recipe, original session, profile and released
assignment before passing `requested_action=resume-interrupted-implementation`
to the supervisor. The catalog then revalidates the native output, Git state,
remote branch and test evidence under its normal gates. The preparation retry
path remains available for a distinct, verified preparation failure.
A later recovery checkpoint may follow an interrupted segment that already has
an exact begin receipt. The core validates that segment's attempt, turn, branch,
Git OIDs and status digest against the current checkpoint and its released
origin. `!status` then offers `!resume` to the owning Assignee; stale generic
pause advice cannot override the verified checkpoint. A later supervisor
turn that fails during assessment with zero transition events may also be
skipped only when its host journal proves the same issue, assignment, profile,
recovery request or known report mismatch, and no recipe in flight. The core
can verify a bounded chain of these turns while retaining the last actual
checkpoint. The resume command still rechecks all project gates before
continuing.

### Recover a verified local recipe journal with `!resume`

A project may map `handoffs.recipe_journal_recovery` to a local inspection script
(protocol 1). On resume, the core queries it only after the existing conversation
identity, ownership, active-turn and pending-question gates. `ready` identifies
an issue/profile, not an authorization to skip checks. The supervisor receives
`requested_action=resume-recipe-journal` and the catalog must bind the verified
source to a new assignment, return a structured recovery descriptor, and recheck
it before execution and again after planning.

For offline journal recovery, the host recompiles the recipe with its original
inputs and limits the suffix to direct offline commands. A catalog may instead
return `suffix_policy=guarded-script` after verifying an approved remote effect.
In that case the host validates and reuses the saved plan, including its network
policy, and limits the suffix to direct scripts and host worklog checkpoints.
`recover_prefix` still requires identical successful steps, valid output
contracts and verified dependency fingerprints. The entire expected prefix
must be reusable, otherwise stop; never rerun its AI. Keep the original journal
immutable and write recovery evidence in the new run. The remote command
rechecks its own gate and resource version before publication. No new workflow
attempt is implied.

Enabu maps local 03 recovery and correction 04 after an exact push approval.
When a supervisor pauses on a typed remote effect request, the core compares
the request ID with the live gate and presents the frozen question in the
active adapter. Discord offers approve/revoke buttons; after approval it offers
`Riprendi`. Text adapters show `/resume`. A crash inside recovered execution
remains available for reconciliation. Update both repositories and restart an
already-running bridge.
If the exact request expires before approval, `/resume` reissues only its
unchanged effect coordinates and version, presents a new reference, and writes
private renewal lineage. It does not execute the recipe. A catalog can verify
that lineage against the original paused journal before allowing a subsequent
approved `/resume`.

### Catalog wording for remote confirmations

Catalogs may map `handoffs.remote_effect_questions` in `skills/config/conversation-routing.yaml` to `{kind: json-template, path: skills/templates/remote-effect-questions.tpl.json, protocol: 1}`. The core validates the template against `remote-effect-questions.schema.json`; catalogs own operation names, explanations, scope and explicit approval/refusal labels in `it` and `en`. Only `${issue}`, `${attempt}`, `${effect}`, `${target}`, `${repository}` substitutions from the gate are allowed. Configured invalid templates fail closed; catalogs without this optional mapping keep the legacy presentation.

`remote_effect_presentation` freezes the rendered bilingual messages and template SHA-256 with each explicit request. Mandatory target/version/reference/expiry details are appended by the core. Changing the template cannot silently change an existing question. The native tool can enrich older pending records without changing their scope, reference or expiry. Recipe and command input/output schemas are unchanged.

Claude/Codex elicitation uses named choices with refusal selected by default. Only the exact affirmative client answer authorizes; a declined or closed native question leaves the gate pending. Discord uses the same text in the conversation language with scoped approve/revoke buttons. Conversation CLI `/status` shows the text and explicit approve/revoke commands. Native language defaults to the catalog language. Legacy requests keep their compatible fallback until enriched or replaced through the ordinary gate.

Deploy both repositories and reconnect the native MCP process or restart the Discord bridge. Existing open forms do not update in place. Approval still requires the mapped Assignee, current attempt and exact unexpired request; consumption remains single-use. The question is not a content diff: inspect the versioned artifact before approving. No presentation template can publish or authorize on its own.

Focused tests: `test_native_remote_confirmation`, `test_native_human_confirmation`, catalog-question gateway/setup tests, and the catalog's offline `native-remote-publication` scenario (real publisher/gates, simulated UI/GitHub). Actual native-client layout remains a manual adapter check.

### Correcting a blocked plan base

A failed `plan_revision_base` handoff displays both its validated `reason` and
`response`, followed by **Review base** and **Plan** actions in Discord. The
selection remains a draft. The review action opens `/revise-plan choices
base_branch 1`; selecting a value again reruns the catalog checks against the
current plan digest and Git coordinates. There is no automatic fetch, reset,
base replacement or plan confirmation. A manually typed confirmation also reruns
the preparation gate. CLI receives equivalent textual instructions.

For mismatched local/published commits, inspect and reconcile the coordinator
checkout while preserving local changes, then select the base again. A merged
dependency may already be available on the current trunk: verify its contents
before choosing a historical dependency branch. Catalog scripts own that semantic
verification and the explanation; the core does not infer a replacement base.

### Fast-forward the selected base

Use `!sync-base` in the issue thread, or **Sync base** on a blocked base-selection
reply. Conversation CLI supports `/sync-base`, including one-shot invocation:
`ai-evo-skills work conversations cli --issue 321 --text '/sync-base'`.
The command is routed without AI through the catalog's `sync_base` local-script
mapping. Native clients can also use the catalog's direct command through the
existing runtime/MCP command executor with explicit issue, attempt, plan digest
and base inputs.

The core requires the mapped Assignee and owning channel, holds the conversation
lock, rejects active work/challenges and rechecks the draft selection. The catalog
owns Git operations and validates the current plan/attempt and selected dependency.
Its closed output is validated against `base-sync-result.schema.json`; inconsistent
coordinates or success OIDs fail. No plan approval is inferred. Successful sync
only offers **Review base**, which repeats the usual base-registration gates.

Catalog implementations must allow fast-forward only, preserve non-conflicting
local work, reject overwrites/divergence/in-progress Git/active supervisors and
other checked-out worktrees, and serialize updates. No reset, autostash, rebase,
checkout or push. Fetch may refresh remote-tracking data even when the update is
blocked. Existing base receipts remain pinned. Restart the bridge after deploying
both core and catalog; the old message cannot gain new buttons retroactively.

The issue `!toolbar` opens four categories: **Status**, **Plan**, **Execution** and **Settings**. The Settings category includes Autopilot, catalog AI and language. Open a category to see its command buttons; `!sync-base` is under Plan. The labels follow the conversation language. Gray buttons navigate and show settings, blue buttons start ordinary actions, green buttons confirm or enable, and red buttons stop, oppose or disable. Each message stays below Discord's 25-button limit.

### Investigate a stopped supervisor run

`!investigate-error` in an issue thread (or `/investigate-error` in conversation CLI) reads the latest supervisor notice, assignment and recorded assessment when available. The core sends bounded, issue-scoped evidence to the catalog discussion command on its read-only inquiry route. The answer separates the gate error from the underlying semantic problem and cites checked files. If the project provides `investigation_resolution`, the core also inspects a deterministic, project-owned resolution. A ready result adds **Correct plan**; that button opens the exact old and new plan text. The owning Assignee then confirms or cancels in the same Discord thread. In conversation CLI use `/resolve-error <reference> preview`, followed by `/resolve-error <reference> yes` or `no`. For a native Codex or Claude session, the core MCP tool `resolve_investigated_error` presents the same verified correction through native elicitation. The core checks identity, owner or active local session, issue, attempt, base, plan and snapshot again before applying it. The correction does not resume a recipe or approve a changed plan: use `!plan-info`, approve the new digest, then start or resume through the normal workflow. If no verified resolution exists, investigation remains read-only. No action is derived from the AI's free-form diagnosis.

### Answer an open refinement question

When a project-mapped issue refinement recipe pauses with one validated open question, the core records the question, private pause artifact digest, recipe session and attempt. The owner answers in the same issue conversation with text or `!refine --answer <text>` (`/refine --answer` in the conversation CLI). The next invocation uses the project mapping and carries a scoped answer envelope. The catalog resolver verifies the original artifact and reuses the same session and attempt. The checkpoint clears the question; a failure before it leaves the question available for retry. This answer does not authorize a remote effect.

For a recipe coordinated directly by Codex or Claude, save its resolved `plan.json`
and the paused command's validated artifacts under
`.ai-evo-work/issue-N/native-refinement/<run>/`. The paused refinement command
belongs in `step-002/` and must contain `output.json`, `pause.json` and a
`diagnostic.json` with `command-paused` and exit code 3. Call the MCP tool
`answer_refinement_question(issue=N, artifacts_dir=".../<run>")`. The core
checks the project mapping, recipe plan, command output schema, issue, session,
attempt, coordinator adapter, local Assignee and conversation owner before showing the one open
question in the current native client. It checks them again after the human
answers, writes a private answer receipt and returns `developer_instructions`.
Pass that exact string as the recipe input when planning the same recipe again;
the project resolver verifies the receipt and source artifact before accepting
the same worklog session. A repeated tool call for the same pause returns the
recorded answer without asking again. Do not supply an answer through tool arguments or open
`--new-attempt`. If Discord owns the issue, answer in its thread instead.

If the last command of that same recipe pauses while selecting the issue base,
the core presents its registered branch/OID choice separately. In Discord and
the conversation CLI, approving `confirm-catalog` resumes only the paused base
command; `!resume-base` or `/resume-base` retries it after a technical stop.
Codex and Claude call `resume_recipe_suffix(issue=N, artifacts_dir=".../<run>")`
with the original paused recipe artifacts. The MCP tool shows the existing
choice and resumes after the human answers. The core verifies the original
plan, results, pause, completed checkpoint, mapped recipe, adapter, session and
attempt. The catalog command repeats inspect/apply and its OID and snapshot
gates; it does not rerun the analysis or open a new attempt. If the native
question has expired, the same tool retries only the base command to obtain
a fresh question; call it again with the returned paused artifacts to answer.

A project may register `native_question_routes` in `skills/config/conversation-routing.yaml`.
For a mapped recipe with a single schema-validated text question, Codex or
Claude calls `answer_recipe_question(issue=N, artifacts_dir=".../<run>", route="<key>")`.
The artifacts must be under `.ai-evo-work/issue-N/native-recipe/`; the core
checks the recipe mapping, paused command output, Assignee, adapter, session
and attempt. It records the native answer with the original plan/pause digests
and returns a scoped `developer_instructions` envelope. The project resolver
must verify that envelope before replanning the same recipe; the model cannot
provide the answer as a tool argument.

When issue creation has an `inflight` journal, the core retains the approved
draft and pending recipe session. `!reconcile-issue` in the project thread
reenters the mapped recipe's `create` phase. The catalog reads GitHub and
returns a registered question for each matching candidate. The core presents
that question in the active adapter, accepts the same actor's answer, and
resumes the same phase. An unresolved outcome remains paused; the creation
POST is never repeated. Candidate matching rules stay in the catalog.
If the recipe returns a validated `partial` result after GitHub creation,
the core presents its issue number, URL and reason in the same Discord thread.
The draft stays pending; `!reconcile-issue` reenters the same recipe session
to finish local promotion without another POST.

For a managed issue-creation dialogue, the core presents two separate actions:
`confirm-draft` at `draft-review`, then `confirm-create` at
`creation-approval`. Each carries a token derived from the SHA-256 digest of
the exact title, body, and Assignee list together with the draft identity,
repository, and pending session. The core checks the current stage, token,
actor, adapter, and repository before accepting the next recipe 00 dialogue
turn. Free-form approval phrases cannot advance either gate. A changed draft
invalidates both old actions. Discord renders buttons. For a direct recipe 00
run, the catalog presents two separate digest-bound questions through the
active CLI, Codex, or Claude adapter before the creation command can POST.
