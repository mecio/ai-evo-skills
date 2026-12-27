# Core component map

Use this map to find the existing implementation before adding another formatter,
renderer or execution path. It describes the core, not application components.
Project-owned component maps start from
[`templates/project/component-map.tpl.md`](../templates/project/component-map.tpl.md).
Source code, schemas and focused tests remain authoritative.

## Choose a component by need

| Need | Use | Responsibility and boundary |
|---|---|---|
| Refine an existing issue definition | `conversation_service.py` command `refine`, project handoff `issue_refinement` | Resolves a catalog-owned recipe, reuses the bound issue runner and input resolver; explicit new-attempt reason, no implicit approval or history replacement. |
| Present finite command choices | `conversation_response_templates.command_choice_response`, `templates/discord/command_choices.json.tpl` | Shared project/issue selection, text fallback for CLI, structured Discord actions; current use: language. Add explicit routes and tests for new choices. |
| Present a GitHub issue with an import action | `conversation_response_templates.issue_preview_response`, `templates/discord/issue_preview.json.tpl` | Core-owned localized preview and structured action; Discord sink renders the button and gateway routes a scoped click through the existing import authorization checks. |
| Inspect repository readiness without side effects | [`repository_status.py`](../tooling/src/ai_evo_skills/repository_status.py), root `status` / `info` | Read-only installation and required/optional configuration checks. Reuses validators; never invokes setup or reads issue work records. |
| Guide installation and optional integration setup | [`setup_wizard.py`](../tooling/src/ai_evo_skills/setup_wizard.py), CLI `core wizard`; [guide](setup-wizard.md) | Reoffers every choice, validates existing configuration and orchestrates existing install/init/setup/publish and connector commands. No persisted skip policy or implicit overwrite. |
| Finalize native output from any command executor | [`output_contract.py`](../tooling/src/ai_evo_skills/output_contract.py): `prepare_result`, `persist_result`, `finalize_current`; CLI `runtime command finalize` | One validation/compilation/rendering pipeline. Current AI supplies an existing result; no task is re-executed. Recipe journals use compiled results and never reapply transformations. See [guide](command-outputs.md#finalize-current-ai-output). |
| Declare AI or script execution with one interface | [`command_execution.py`](../tooling/src/ai_evo_skills/command_execution.py): `resolve_execution`; [guide](command-execution.md) | Validates `execution.json` against local schemas, resolves source selectors, adapts script declarations to the existing runner, and preserves legacy declarations. Model routing and policy remain in their existing components. |
| Describe a command or recipe without executing it | [`catalog_description.py`](../tooling/src/ai_evo_skills/catalog_description.py): `render_description`, `project_catalog_description`; CLI `catalog describe recipe\|cmd NAME --format markdown\|text\|discord` | Builds help from catalog metadata, input definitions and the glossary. This is the help formatter, not a recipe-result renderer. |
| Record and review evidence-backed resolution proposals | [`outcome_resolution_cache.py`](../tooling/src/ai_evo_skills/outcome_resolution_cache.py), `work resolutions propose\|verify\|review-bundle` | Replays local artifacts and records an inactive candidate under the issue attempt. The issue investigation route can submit the same structured proposal through the active adapter. Only a reviewed catalog policy change makes a rule reusable; this component never executes the proposed route. |
| Require a verified Oracle grant before a recipe transition | [supervisor_runtime.py](../tooling/src/ai_evo_skills/supervisor_runtime.py), [conversation_oracle.py](../tooling/src/ai_evo_skills/conversation_oracle.py) | Calls the project lifecycle after snapshot inspection and before semantic assessment. For an unmapped status, runs the project-mapped read-only Oracle AI command in a separate session. Rejects any prepared recipe outside the grant; project gates and receipts remain authoritative. |\n| Suggest a project-specific next step after a supervisor outcome | [conversation_oracle.py](../tooling/src/ai_evo_skills/conversation_oracle.py), [guide](next-step-oracle.md) | Validates the project mapping and typed policy, resolves facts and allowlisted catalog suggestions, then returns navigation only. The core adapter presents the command; normal gates execute it. |
| Map validated outcome statuses to typed codes and safe routes | [`outcome_resolution.py`](../tooling/src/ai_evo_skills/outcome_resolution.py): `resolve`, `validate_policy` | Reads catalog-owned `x-ai-evo-resolution` rules from the snapshotted output schema. Produces a validated sidecar; unmatched outcomes have no action. The component never executes or authorizes a route. |
| Validate and compile a recipe's official JSON result | [`recipe_output.py`](../tooling/src/ai_evo_skills/recipe_output.py): `load_contract`, `bind_contract`, `compile_output` | Loads and checks output files, binds references into the plan, preserves JSON types and validates the compiled result. The JSON is the authoritative machine output. |
| Render a template using an already validated JSON value | [`output_markdown.py`](../tooling/src/ai_evo_skills/output_markdown.py): `parse`, `render` | Parses placeholders and optional sections, resolves JSON pointers, and passes resolved values to a transformer. `render` itself does not validate JSON against a schema. |
| Produce Markdown from values without using a template or files | [`output_transformers.py`](../tooling/src/ai_evo_skills/output_transformers.py): `MarkdownTransformer` | Formats values, lists, labeled objects and tables. Receives resolved data, never template pointers. |
| Produce Discord text from the same structured values | [`output_transformers.py`](../tooling/src/ai_evo_skills/output_transformers.py): `DiscordTransformer` | Reuses scalar/list formatting and renders tables as labeled records. Its `markdown` method adapts pre-authored tables while preserving fenced code. It does not send messages. |
| Select a format or implement another output format | [`output_transformers.py`](../tooling/src/ai_evo_skills/output_transformers.py): `get_transformer`, `OutputTransformer` | Defines the reusable interface. Use the factory for built-in formats or inject an implementation with `render(..., transformer=instance)`. |
| Convert JSON and template files from a shell script | `python -m ai_evo_skills.output_markdown --json RESULT --schema SCHEMA --template TEMPLATE --format markdown\|discord` | CLI wrapper: reads files, validates the JSON, renders the complete output, then writes stdout. Errors go to stderr with nonzero exit status. |
| Advance a recipe and finalize its output | [`recipe_runtime.py`](../tooling/src/ai_evo_skills/recipe_runtime.py): `advance_recipe` | Validates the ordered journal, resolves steps, conditions and iterations, then compiles and presents the result before completion. Keeps `complete.output` as the machine JSON string and exposes `presentations.markdown` and `presentations.discord`. |
| Coordinate declared areas within a recipe | [`recipe_runtime.py`](../tooling/src/ai_evo_skills/recipe_runtime.py): `RecipeCoordinator`; [runtime guide](recipe-runtime.md#declared-macro-areas) | Validates project-owned step-to-area mappings and allowed area transitions on the same recipe plan and result journal. It does not execute steps or weaken existing gates. |
| Load and resolve managed conversation routes | [`conversation_routing.py`](../tooling/src/ai_evo_skills/conversation_routing.py): `ConversationRouting` | Reads only the selected catalog’s `skills/config/conversation-routing.yaml`, validates the core schema, and resolves command, handoff, and context-probe roles. Catalog values stay project-owned. |
| Validate a recipe request from any adapter before planning | [`cli.py`](../tooling/src/ai_evo_skills/cli.py): `RecipeEntry` through `runtime recipe plan`; [guide](recipe-runtime.md) | One project-neutral entry checks the selected catalog recipe and enabled adapter, resolves explicit inputs through the existing project resolver, and validates the catalog input schema before planning. Direct CLI/Codex/Claude calls and the conversation runner use the same command; transport, identity and human gates remain outside. |
| Enter a project workflow station from an adapter with a pending draft | [`project_recipe_bus.py`](../tooling/src/ai_evo_skills/project_recipe_bus.py): `ProjectRecipeBus` | Resolves and verifies the project-owned recipe mapping for a normalized adapter request, then invokes the ordinary recipe runner. The adapter retains transport, thread and pending-dialogue state; no adapter branch exists after this bus. |
| Execute recipe steps in the conversation host | [`conversation_skill_runner.py`](../tooling/src/ai_evo_skills/conversation_skill_runner.py): `execute_resolved_recipe` | Drives the runtime and records artifacts, including `complete.json`, `output.md` and `output.discord.md`. Returns the machine result to its caller. |
| Read a verified recipe presentation for a human reply | [`conversation_recipe_presentation.py`](../tooling/src/ai_evo_skills/conversation_recipe_presentation.py): `recipe_presentations` | Recomputes the result from a directory's plan and journal and compares it with the completion receipt. With `include_host=True`, reads completed host recipes within the supplied turn directory. Does not select the user, issue, turn or autopilot policy. |
| Decide when to show recipe results in a conversation | [`conversation_service.py`](../tooling/src/ai_evo_skills/conversation_service.py) | Selects the current turn's artifacts, handles direct invocations and human-supervised replies, and preserves specialized plan revision/actions. Non-autopilot supervisor replies can include verified recipe presentations. |
| Turn a stopped-run diagnosis into a verified correction | [`conversation_service.py`](../tooling/src/ai_evo_skills/conversation_service.py), [`conversation_plan_validation.py`](../tooling/src/ai_evo_skills/conversation_plan_validation.py), [`native_investigation_resolution.py`](../tooling/src/ai_evo_skills/native_investigation_resolution.py) | The catalog supplies an inspected snapshot and exact correction through a mapped local script. The core presents it on the active adapter, checks consent and a fresh snapshot, then invokes the script; plan approval and recipe resume remain separate. |
| Deliver a conversation response to Discord | [`discord_channel.py`](../tooling/src/ai_evo_skills/discord_channel.py): `render_parts`, `DiscordConversationSink` | Adapts conversation messages for delivery, splits long replies and adds delivery markers. Does not compile recipe data or resolve output templates. |
| Project technical command execution and typed recipe outcome into separate activity events | [`activity.py`](../tooling/src/ai_evo_skills/activity.py): `observe_transition`, [`discord_publisher.py`](../tooling/src/ai_evo_skills/discord_publisher.py): `format_event` | Command completion remains an execution fact; recipe activity records the validated `outcome_status` and shows waiting/failed when the workflow cannot advance. The catalog input glossary is unaffected because this is an event field. |
| Generate scaffold files with `<name>` replacements | [`cli.py`](../tooling/src/ai_evo_skills/cli.py): `render` | Performs simple authoring-template substitution. Use the output-template renderer above for JSON pointers, lists and tables. |

## Reuse the transformers directly

```python
from ai_evo_skills.output_transformers import MarkdownTransformer, DiscordTransformer

headers = ["Branch", "Verified"]
rows = [["feature/example", True]]

markdown = MarkdownTransformer().table(headers, rows)
discord = DiscordTransformer().table(headers, rows)
```

Both classes implement `value(value)`, `list(values)`, `fields(mapping)`,
`table(headers, rows)` and `markdown(text)`. Table rows must match the header
width; use `None` for an absent cell. The `markdown` method is an explicit opt-in
to preserve pre-authored content; it is not an HTML sanitizer.

To reuse a project template instead:

```python
from ai_evo_skills.output_markdown import render
from ai_evo_skills.output_transformers import DiscordTransformer

# Validate result against its JSON schema before calling render.
text = render(template, result, transformer=DiscordTransformer())
```

The template renderer handles pointers and optional sections. Transformers handle
presentation only. Keep file access, schema validation, workflow decisions and
message delivery outside the transformers. Existing `--format` commands and
recipe templates do not need to change when this interface is reused.

## Result flow

1. Catalog validation loads the JSON template, schema and optional Markdown template.
2. Planning snapshots the contract and binds its input/step references.
3. Runtime completion compiles and validates the machine JSON result.
4. The template renderer resolves presentation elements and delegates to the selected transformer.
5. The host persists the results. Conversation code selects verified presentations for human delivery.

See [authoring](authoring.md#compiled-recipe-outputs) for the template contract,
[recipe runtime](recipe-runtime.md) for execution, and
[issue conversations](conversation-channels.md) for routing and ownership.

## Focused regression tests

| Change area | Tests |
|---|---|
| Direct transformer API, structured tables, custom transformer injection | [`test_output_transformers.py`](../tests/test_output_transformers.py) |
| Template syntax, escaping, CLI validation, Markdown and Discord formatting | [`test_output_markdown.py`](../tests/test_output_markdown.py) |
| Typed JSON compilation, nested recipes, completion and presentation receipts | [`test_recipe_output.py`](../tests/test_recipe_output.py) |
| Human-supervised delivery and autopilot exclusion | `test_supervised_reply_includes_verified_recipe_presentation` and `test_autopilot_does_not_collect_human_recipe_presentations` in [`test_conversation_core.py`](../tests/test_conversation_core.py) |
| Catalog help and Discord help delivery | `test_catalog_describe_renders_recipe_and_command_without_execution` in [`test_cli.py`](../tests/test_cli.py); `test_discord_skill_help_keeps_input_blocks_together_across_messages` in [`test_project_conversation.py`](../tests/test_project_conversation.py) |

Run only checks covering the modified behavior and its directly affected boundaries,
following [AGENTS.md](../AGENTS.md).

## Direct script commands

| Need | Component | Contract |
| --- | --- | --- |
| Execute a mechanical command without an AI process | `script_execution.py` | [Usage and maintenance guide](command-scripts.md) |
| Declare capability, codecs, argv/stdin and templates | `script-execution.schema.json` | [Formal schema](../tooling/src/ai_evo_skills/script-execution.schema.json) |
| Validate resolved inputs and pin the executable | `load_execution`, `normalize_inputs`, `snapshot`, `execute` | Catalog-owned references and capability grants |
| Validate native output and recover a delivery failure | `output_contract.py` | Strict JSON for scripts; existing AI extraction remains compatible |
| Render result files for humans | `output_markdown.py`, `output_transformers.py` | Shared Markdown/Discord transformer classes |
| Check the direct execution boundary | `tests/test_script_execution.py` | Effects happen only after input and snapshot validation |

`conversation_command_presentation.py` revalidates current-turn native evidence and the saved command result before the bridge presents a direct-command result to a human.

## Recipe input contracts

| Need | Component | Responsibility |
| --- | --- | --- |
| Validate inputs for commands and recipes | `input_contract.py::normalize_inputs` | Shared explicit codecs and JSON Schema enforcement |
| Load a recipe's single input source | `input_contract.py::load_recipe_inputs` | Safe local file, metadata, defaults and codec declarations |
| Preserve CLI strings while validating typed values | `input_contract.py::wire_value` and `normalize_inputs` | Convert defaults; validate copies of supplied values |
| Render accurate help | `input_contract.py::input_glossary`, `catalog_description.py` | Derive recipe-local types/choices and support legacy glossary help |
| Validate before and after a resolver | `cli.py::resolve_recipe_inputs` | Partial explicit validation, resolver contract, complete final validation |
| Protect nested and iterative calls | `cli.py::cmd_recipe_plan`, `recipe_runtime.py`, `execution.py` | Bind, resolve and validate `input_checks` snapshots |
| Create a recipe with an external input contract | `templates/skills/recipe.input.schema.tpl.json` and recipe scaffold | New schemas by default; old inline declarations remain supported |
| Use and maintain the format | [Recipe input schemas](recipe-inputs.md) | Rules, examples, compatibility and focused checks |

### Command input contracts

| Need | Component | Responsibility |
| --- | --- | --- |
| Load command metadata | `input_contract.py::load_command_inputs` | Single external schema; compatibility with inline and legacy script interfaces |
| Validate AI and script command input | `normalize_inputs`, `cli.py`, `execution.py`, `recipe_runtime.py` | Check defaults, planning and resolved recipe handoffs; snapshot the contract |
| Derive direct-script codecs | `script_execution.py::load_execution` | Read property codecs; reject conflicting execution declarations |
| Scaffold a command | `templates/skills/command.SKILL.tpl.md`, `command.input.schema.tpl.json` | Create one external input source |
| Author and maintain commands | [Command input schemas](command-inputs.md) | Format, lifecycle, compatibility and focused tests |

### Command result presentation

| Need | Component | Responsibility |
| --- | --- | --- |
| Load non-script output templates | `output_contract.py::load_command_presentation` | Safe files and references independent of executor |
| Validate, compile and render a saved result | `format_command_output`, `python -m ai_evo_skills.output_contract` | JSON, wire, Markdown and Discord without rerunning effects |
| Preserve scalar/text consumers | Explicit `x-ai-evo-output-format: text` schema, `decode_result` | Validate UTF-8 text without changing bytes |
| Reject invalid current-AI recipe results | `recipe_runtime.py::advance_recipe` | Validate new presentation contracts before downstream consumers |
| Maintain output contracts | [Command outputs](command-outputs.md) | Formats, compatibility, artifacts and checks |


| Need | Reusable component | Boundary |
| --- | --- | --- |
| Confirm exact WIP adoption from an authenticated human | `conversation_wip_adoption.wip_adoption`, `handoffs.wip_adoption` | Project-owned host script; core checks response identity and digest. Service enforces owning Assignee and forwards its authenticated actor, never AI-generated consent. |
| Present and confirm adoption in Discord | Pending question routing, Discord action encoder/decoder | Digest-bound preview/confirmation; no automatic resume or remote authorization. |


| Need | Reusable component | Boundary |
| --- | --- | --- |
| Bind a human reply to its originating adapter/session and exact WIP | `human_confirmation.prepare_wip`, `resolve_wip` | One snapshot, question ID and expiry; only the adapter callback supplies the answer. |
| Ask natively in Codex/Claude | `human_confirmation_mcp.HumanInputServer` | `confirm_wip_adoption` accepts only issue; `execute_catalog_command` accepts command and declared inputs. Neither accepts human consent. Unsupported clients block. |
| Answer a paused refinement recipe natively | `native_refinement_answer.py`, `human_confirmation_mcp.answer_refinement_question` | Validated project recipe plan and command pause under the issue worklog; native form response, Assignee and owner checks, immutable scoped answer receipt; project resolver validates before replanning. |
| Resume a paused final recipe command | `recipe_suffix_resume.load`, `conversation_skill_runner.execute_resolved_recipe`, `human_confirmation_mcp.resume_recipe_suffix` | Original plan, sequential results, pause artifact, durable checkpoint, mapped recipe, adapter, session and attempt; reruns only the final command with its existing gates. Discord/CLI use `ConversationService._resume_refinement_base`. |
| Answer a mapped native recipe question | `ConversationRouting.native_question`, `native_recipe_question.prepare/answer`, `human_confirmation_mcp.answer_recipe_question` | Project-owned `native_question_routes` maps a route to a recipe. The core validates the original pause and records the local Assignee's text answer; the catalog resolver verifies its receipt before the next plan. |
| Register native adapters without replacing existing settings | `human_confirmation_setup.install`, `setup_sync` | Project-local MCP registrations for enabled targets, safe paths and conflict detection. |


### Catalog boundary and active output adapter

The core is the wrapper: user request / command / recipe → core routing and input
validation → catalog execution → structured result or human question → core output
validation, rendering and delivery through the active session adapter. The catalog
owns operation semantics, schemas and templates; it does not select or call UI tools.

| Need | Core component | Catalog responsibility |
| --- | --- | --- |
| Execute an interactive direct command in Codex/Claude | `native_catalog.py`, MCP `execute_catalog_command` | Script execution contract, input/output schemas, presentation template |
| Request WIP consent in the current adapter | `human_confirmation.py`, `human_confirmation_mcp.py`, `conversation_service.py` | Structured `human_request` or compatible supervisor `decision_request`, verified project handoff |
| Correlate consent and record adoption safely | Origin/session/request binding in core; deterministic project handoff | Revalidate snapshot and record adoption idempotently |

Only supported structured request kinds can trigger a human interaction. Unknown
kinds stop explicitly. Existing AI-command and recipe runners remain responsible
for their execution; the native direct-command wrapper does not replace them.

## Structured catalog choices

`catalog_confirmation.py` stores semantic requests and origin-bound human answers.
Use it for deterministic catalog operations requiring a choice or consent on an exact
snapshot. `human_confirmation_mcp.py`, the conversation service/Discord gateway and
the interactive command CLI own delivery and response collection. The catalog cannot
supply an answer through `human-input request`; it must re-read the same semantic
request and revalidate evidence. Successful command output contracts remain separate
from the additive `input-required` pause branch.
`native_catalog.py` registers a raw catalog question after validating a direct
command's output and binds it to its explicit native adapter. The interactive CLI
registers the same raw shape before terminal presentation. Neither path maps a
choice to a project recipe; the catalog's entry gate owns that validation.

For issue creation, `catalog_confirmation.creation_authorization` reads the existing
human-validated `IssueCreationService` dialogue without accepting a new approval
argument. Standalone native/CLI creation questions use the draft scope (`issue=0`)
before GitHub assigns a number. This scope is not an issue worklog or an Assignee grant.

Catalog questions may originate from validated AI commands as well as direct
commands. Their helper can separate a semantic proposal from deterministic apply;
`human-input request` still accepts no human answer. Existing adapter/session/actor
binding, expiration and native/Discord/terminal answer transports remain unchanged.
Unknown skills and recipes are rejected; names come from the validated catalog.

## Host workflow components

| Need | Component | Responsibility |
| --- | --- | --- |
| Prepared coordinator decision | `codex_capability_broker.py`, project capability role `workflow_supervisor_prepare` | Accept one combined decision/record receipt with bound issue, profile, owner and assignment; consume host authorization once, including pause/error outcomes. Project scripts own policy and semantic evidence; core owns recipe execution and adapter transport. |
| Host supervisor lifecycle | `supervisor_runtime.py`, mapped project lifecycle script | Run the durable coordinator loop for all AI adapters. AI handles read-only semantic assessment; core owns recipes, uncertain-result handling, closure and nonblocking daily reports. |
| Declare a core-owned command without an AI executor | `command_execution.validate_host_binding`, `kind: host` | Fixed recorder/supervisor handlers bound to catalog skill roles; preserves legacy plans and public outputs. |

## Local workflow output acceptance

Use `test_conversation_adapter.TestConversationSink` to capture `OutboundMessage`
through the common sink port without Discord. `work conversations` with
`--adapter test` manages its local collector; `emit` queues a workflow output.
See [local test adapter](test-conversation-adapter.md). Lifecycle files are adapter-specific.

## Copyable deterministic workflow example

Use `examples/acme/install` for fresh local ACME adoption, and `examples/acme/test-workflows`
for selected offline acceptance. `acme-recipe-local-inspection` demonstrates direct script execution,
host checkpoint recording and compiled output through the public runtime. The example supervisor
remains an explicit AI procedure; adopting the durable host supervisor needs its project lifecycle protocol.


## Guided context selection

`conversation_context_selection.py` persists expiring, actor/thread-scoped context
choices and preserves an explicitly requested command. `conversation_service.py`
checks ownership and pending work; `conversation_context.py` remains responsible
for eligible worktrees and evidence validation. Discord gateway/sink transport the
choice buttons and explicit continuation without invoking the AI for selection.


## Conversation presentation and catalog contracts

Use `conversation_presentation.attach_presentation` for conversation language and
output adapter metadata. It writes the validated `application.conversation_presentation`
execution-plan field. Only properties explicitly declared in the catalog input
schema are copied into `with`, and the complete inputs are validated again.
The CLI consumes presentation metadata (falling back to legacy declared inputs);
the host supervisor propagates it to semantic assessment and daily-report commands.
Do not inject undeclared presentation fields into command or recipe inputs.


For deterministic initial workflow questions, `SupervisorLoop` accepts the catalog
lifecycle's optional `start.result`. `ConversationService` validates the structured
`workflow-entry` resolution and transports the choice as input, leaving recipe
selection and receipt validation to the project catalog. This is separate from
free-form semantic decisions and never bypasses command/recipe contracts.

| Need | Component | Contract |
| --- | --- | --- |
| Confirm a pending remote effect inside Claude/Codex | `native_remote_confirmation` + `human_confirmation_mcp.confirm_remote_effect` | Existing gate request, native human response, mapped Assignee, atomic snapshot comparison; no recipe execution or model-supplied consent. |


| Need | Core component | Project responsibility |
| --- | --- | --- |
| Resume a released implementation before its first checkpoint | `conversation_service` → mapped `implementation_recovery` report and `implementation_recovery_recipe` → project supervisor | Bind the released assignment and original session; catalog scripts revalidate native output, Git, remote state and test receipts. |
| Resume a verified recipe prefix from a conversation | `conversation_service` → mapped `recipe_journal_recovery` inspection → `supervisor_runtime` recovery phases → `conversation_skill_runner` / `recovery.recover_prefix` | Decide eligible recipe/checkpoint, validate lineage and dependencies, bind/reverify new assignment and complete worklog. Core never hardcodes catalog recipe names. |

| Need | Component | Contract |
| --- | --- | --- |
| Describe a remote operation clearly | Catalog `handoffs.remote_effect_questions` JSON template | `remote-effect-questions.schema.json`; fixed placeholders, bilingual wording, explicit labels |
| Freeze and present an exact authorization question | `remote_effect_presentation`, `RemoteEffectGate.prepare_question` | `remote-effect-presentation.schema.json`; immutable wording and mandatory gate coordinates |
| Deliver the question in the active adapter | Native MCP, Discord gateway, conversation status | Native enum defaults to refusal; scoped Discord approve/revoke buttons; CLI commands. Existing authorization gates remain authoritative. |

| Need | Component | Contract |
| --- | --- | --- |
| Fast-forward an explicitly selected base from any conversation adapter | `sync-base` router/help, `sync_plan_base`, catalog `handoffs.sync_base` | Assignee/owner and conversation lock; current draft/digest/attempt; `base-sync-result.schema.json`; catalog implements Git gates and returns structured output |
