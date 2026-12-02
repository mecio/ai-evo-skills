# Developer-local setup synchronization

[Back to the README](../README.md)

`workspace setup` reconciles developer-local prerequisites without mixing them with project initialization or skill
publication. `workspace init` creates the shared project structure; `workspace setup` checks the private environment under
`.ai-evo-work`; ordinary `workspace publish` continues to publish skills only.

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

The command reports one of these states for each applicable provider:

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

Skip is deliberately ephemeral. It writes no preference, log, setup state, directory or secret file and performs no
repair or inspection for that provider. An explicit skip of a known provider is valid even before the provider is
declared or auto-detected. An inactive optional provider needs no skip. A provider declared with `required: true`
cannot be skipped.

If a checkout has only encrypted Discord configuration copies, `workspace setup` points to
[`discord-publisher config decrypt`](discord-publisher.md#encrypted-copies-for-git) and leaves the missing plaintext
files absent. After decryption, rerun `workspace setup` to validate the restored local configuration.

Exit status is `0` when every provider is ready, fixed or skipped for this run; `2` when user input remains missing;
and `1` for invalid configuration or an operational error. This lets an outer workflow continue analysis after an
explicit optional skip while stopping with actionable instructions otherwise.

`workspace setup` never invents a secret, sends it to a service, prints it, or stores a skip decision. It checks
the Discord publisher prerequisite. To collect conversation identities and launch the bridge interactively, run
`work conversations setup` after the publisher is configured. That command installs the locked Discord Python
extra into `.ai-evo` when it is missing, using `uv` on the computer running the bridge.
