# Adopting managed issue creation

The bundled `acme-recipe-00-design-github-issue` is a direct recipe. Its
`design_issue` command handles the conversation inside one AI invocation, and
the example deliberately has no `handoffs.issue_creation` mapping. The core
provides a shared recipe entry, runtime coordinator and adapter transport, but
the project must supply the managed station contract before enabling that
handoff.

## Project contract

1. Extend the recipe input schema with a finite `conversation_phase` (`direct`,
   `dialogue`, `create`, `recover`), the current developer message, validated
   draft context, exact approved issue draft and stable pending session data.
   Define every new input in the project glossary. Reject invalid phase and
   draft combinations in the schema.
2. Declare areas for entry, dialogue, creation, recovery and closure as needed.
   Put exactly one dialogue command step in the `dialogue` area; put the final
   outcome command after it in closure. Map every root step exactly once and
   declare only the transitions the recipe can actually take. The core's
   `RecipeCoordinator` checks each boundary against the ordered result journal.
3. Give the dialogue command a structured output schema for question, draft
   review, creation approval, ready and cancellation. The core checks the
   draft state, exact digest and distinct text and creation confirmations
   immediately after this command. A rejected turn cannot reach the outcome
   step. The core presents the validated result through the active adapter.
4. Persist the creation result and its source bytes before marking the session
   complete. Implement recovery that checks the journal and remote issue before
   any retry; an uncertain POST result must never trigger another blind POST.
   Promote the pending session only after a verified creation. Register the
   issue base only after successful promotion if the project requires a base.
5. Compile and validate one final recipe output for every phase. Report a
   waiting or partial result when more input or recovery is needed; do not
   describe a pending turn as a completed issue creation.
6. Only then add `handoffs.issue_creation: {kind: recipe, name: ...}` to
   `skills/config/conversation-routing.yaml`. Keep this mapping in the project;
   do not put an Acme recipe name in the multiproject core.

Use the [recipe runtime contract](../../docs/recipe-runtime.md) and
[conversation routing guide](../../docs/conversation-channels.md) for the core
side. Exercise direct CLI, Codex and Claude planning plus an adapter to core to
recipe dialogue/create/recover workflow with local journals and real gates
before enabling the mapping. Remote GitHub calls may be simulated at the
service boundary in offline tests; the core's input, output and confirmation
checks should remain real.
