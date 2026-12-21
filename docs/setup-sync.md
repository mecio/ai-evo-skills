# Developer-local setup synchronization

[Back to the README](../README.md)

`workspace setup` checks the first-run prerequisites across all three areas and reconciles developer-local
providers. It does not replace project initialization or skill publication.

| Area | Required before setup can report ready | How it is prepared |
|---|---|---|
| `.ai-evo` core | A link to a core checkout with `bin/ai-evo-skills`; the Python environment installed | Link the checkout, then run `core install`. The installer prints the remaining steps. |
| `.ai-evo-prj` project | `workspace init` configuration and `setup.yaml`; if `skills/config/conversation-routing.yaml` exists, a valid `skills/config/progression.yaml` mapping to existing catalog recipes | Run `workspace init --namespace ... --adapter ...`; author the catalog and copy or adapt the [progression example](../examples/acme/progression.example.yaml) for issue conversations. |
| `.ai-evo-work` developer work | An existing directory or valid link, ignored by the application repository | Core-checkout `workspace init` creates a linked private directory beside the core by default; the in-project mode creates a local directory. Both add ignore rules. `workspace setup` repairs missing local work structure on older initialized checkouts. |

The [first-skill guide](first-skill.md#install-and-initialize) gives the initial command sequence.

Run it after `workspace init` and whenever local integrations or credentials change:

```sh
.ai-evo/bin/ai-evo-skills workspace setup
```

Invoke the launcher while the current directory is the application project root or one of its ordinary
subdirectories. Do not `cd .ai-evo/bin`: discovery stops at the first Git-worktree boundary and refuses to operate
from inside the engine checkout, preventing setup from targeting the wrong repository.

The project declares expected providers in `.ai-evo-prj/setup.yaml`:

```yaml
version: "1.0"
setups:
  - id: discord-publisher
    required: false
```

`workspace init` creates an empty manifest. A provider with `required: false` is available but is not checked merely
because it is declared. Providers activate when required, selected explicitly, or detected from local use; for example,
a global Discord configuration activates the Discord provider even when it is absent from the manifest.
The manifest contains no secrets. Provider-specific private values remain under `.ai-evo-work`.

## Results and repair

The command reports one of these states for each area prerequisite and applicable provider:

- `READY`: complete and valid;
- `FIXED`: safe directories or permission modes were reconciled;
- `MISSING`: user input is required, followed by an exact guide anchor;
- `INVALID`: existing data cannot be repaired without an explicit user decision;
- `SKIPPED`: an optional provider was skipped for this invocation only.

When you decide to use Discord, select the provider to prepare its local files:

```sh
.ai-evo/bin/ai-evo-skills workspace setup --provider discord-publisher
```

For a selected or detected optional provider with missing configuration in an interactive terminal, choose instructions,
skip for this run or stop. Choosing instructions prepares safe directories and skeleton files, then reports the value to
complete and its guide. A non-interactive invocation prepares the same safe skeleton and exits incomplete unless the
provider is skipped:

```sh
.ai-evo/bin/ai-evo-skills workspace setup --skip discord-publisher
```

Skip is ephemeral for the selected provider: its provider repair does not run and no skip preference is saved.
It does not skip the core, project, progression or work-area prerequisites.
Before applying the skip, setup still checks the work area for detected Discord use and may migrate an existing
legacy `claude-activity/` session directory. An explicit skip of a known provider is valid even before the provider is
declared or auto-detected. An inactive optional provider needs no skip. A provider declared with `required: true`
cannot be skipped.

If a checkout has only encrypted Discord configuration copies, `workspace setup` points to
[`discord-publisher config decrypt`](discord-publisher.md#encrypted-copies-for-git) and leaves the missing plaintext
files absent. After decryption, rerun `workspace setup` to validate the restored local configuration.

Exit status is `0` when every prerequisite and provider is ready, fixed or eligible for a skip in this run; `2`
when input remains missing; and `1` for invalid configuration or an operational error. Provider reconciliation
waits until the area and progression prerequisites pass. This lets an outer workflow continue analysis after an
explicit optional skip while stopping with actionable instructions otherwise.

`workspace setup` never invents a secret, sends it to a service, prints it, or stores a skip decision. It checks
the Discord publisher prerequisite. To collect conversation identities and launch the bridge interactively, run
`work conversations setup` after the publisher is configured. That command installs the locked Discord Python
extra into `.ai-evo` when it is missing, using `uv` on the computer running the bridge.
