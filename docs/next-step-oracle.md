# Project next-step Oracle

The core owns the Oracle input and output contracts, policy validation, invocation,
and adapter presentation. The project catalog owns the rules. No project command
or recipe name is embedded in the core.

A catalog opts in through the handoffs.next_step_oracle entry in
.ai-evo-prj/skills/config/conversation-routing.yaml:

~~~yaml
handoffs:
  next_step_oracle:
    kind: json-policy
    path: skills/config/next-step-oracle.json
    protocol: 1
~~~

A minimal policy can map one typed fact and provide a safe status fallback:

~~~json
{
  "schema_version": 1,
  "allowed_declared_actions": ["status"],
  "rules": [
    {"status": "incomplete", "when": {"phase": "ready"},
     "reason_code": "ready_to_resume", "next_actions": ["resume"]},
    {"status": "incomplete", "reason_code": "needs_diagnosis",
     "next_actions": ["investigate_error"]}
  ]
}
~~~

The path is restricted to a regular JSON file under skills/config/. Setup validates
the mapping and policy. A missing mapping keeps older catalogs compatible; a configured
but missing or invalid policy stops the turn with an explicit error.

The supervisor also invokes the Oracle before every new recipe transition.
The host records a verified project snapshot, then asks the project lifecycle
for a typed transition grant. The semantic assessor receives that grant. Before
executing a prepared recipe, the host requires its exact name in the grant and
rechecks the existing project receipt and gate. A changed snapshot invalidates
the grant. The project lifecycle derives candidates from its supervisor policy,
including explicit local substitutions and recovery rules.

When the project mapping cannot classify the report status, the host opens a
separate, read-only Oracle AI command session. The project binds that command
through its supervisor_oracle skill role and configures its model under the
project model-routing rules. The proposal must name one of the catalog-verified
candidates, cite evidence IDs from the snapshot and match its fingerprint.
The assessor then runs in its own session. For an Oracle-bound supervisor,
the core fills `snapshot_id` and the ordered `reviewed_evidence_ids` from the
verified snapshot after the AI returns its semantic judgment. Supplied values
must match exactly. The project still validates the complete assessment and
checks each finding against its cited evidence.
The AI proposal is provisional;
it cannot add a recipe, approve an effect, or write a reusable rule. If no
candidate is supported, the transition remains a handoff.

The core invokes the Oracle after a validated supervisor result. Its input has
schema_version, issue, profile, status, declared_next_actions, and facts. Facts are
typed scalar values supplied by the catalog output as oracle_facts. The policy is
ordered: a rule with matching status and exact when facts wins first; otherwise
the Oracle accepts catalog-declared actions only if every action is allowlisted;
otherwise it selects the first status-only rule. No match returns unmapped with
no action. The core offers read-only investigate_error for a stopped supervisor
turn with no route.

The validated output has source (rule, declared, or unmapped), reason_code,
status, and next_actions. The core stores this receipt with the supervisor notice,
so status can repeat the same suggested action without consulting the AI again. See the [machine contract](../tooling/src/ai_evo_skills/next-step-oracle.schema.json).
A policy can also suggest a next step after a successful supervisor outcome.
The human-facing reason is never used as a rule predicate.

A verified but unpublished resolution candidate remains inactive. A catalog maintainer can review its evidence and add a rule to the project policy; the Oracle never writes rules or learns from a single run automatically.

The Oracle only proposes navigation. Discord shows buttons; CLI, Codex, and Claude
show commands. Selecting one invokes the normal command, which rechecks issue,
attempt, ownership, checkpoint, and all applicable remote-effect gates. A suggestion
does not approve or execute anything.
