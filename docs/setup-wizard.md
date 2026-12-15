# Guided installation and configuration

Run the wizard from a cloned core checkout:

```bash
bin/ai-evo-skills core wizard --project-root /path/to/application
```

Or rerun it from an initialized application:

```bash
.ai-evo/bin/ai-evo-skills core wizard --project-root "$PWD"
```

Python 3 and Git must be available. The application must already be a local Git
worktree. If the core environment is absent, the wizard offers `core install`
(requires uv and may download dependencies), then continues with the installed
interpreter. `core wizard --help` works before installation. It never clones,
pulls, pushes or creates an application repository.

## Choices on every run

The wizard presents all options before applying workspace configuration. Skipping
an optional step applies only to this invocation; no permanent skip list is saved.

| Choice | Behavior |
|---|---|
| Core environment | Optionally rerun the existing frozen installation command. |
| Catalog | Keep the linked catalog, select an existing local directory containing `skills/catalog`, install bundled ACME, or initialize an empty scaffold. |
| Base workspace | For a new workspace, choose namespace, Codex/Claude targets and external catalog/work directories. ACME requires namespace `acme` and both targets. Existing base configuration is reused. |
| GitHub | Run `gh auth status`; offer the existing CLI login flow when not authenticated. Requires gh and may use network. |
| Discord publisher | Prepare private connector files, collect a hidden bot token and channel ID, validate both drafts, then reuse the existing setup and local check commands. |
| Conversation identities | Run `work conversations setup --no-start`; reuse existing values or explicitly request updates. This may install Discord dependencies and access GitHub/Discord. |
| Encrypted backups | Reuse the existing encrypt/decrypt commands and password prompts. Replacing encrypted copies requires a separate explicit choice. Keeping copies does not prove they match current plaintext. |
| Publication | Validate the catalog and publish selected native skill links. ACME installation defers publication to this choice. |
| Bridge startup | Start the Discord bridge only if selected and all setup steps succeeded. This uses network. |

Conversation setup and encryption include Discord configuration automatically.
Starting the bridge also includes conversation setup. Configuring the publisher
alone does not connect to Discord or prove that a token/channel has server access.
The wizard does not create external accounts or Discord bots: obtain the bot token,
channel ID and required permissions from the service administrator. Native AI
adapter authentication remains with the respective Codex/Claude installation;
conversation setup validates the configured adapter and routing prerequisites.

## Existing configuration and recovery

Valid existing Discord settings are kept by default; changing them is explicit.
Tokens never appear on command lines or in wizard summaries. Invalid existing
files stop the affected step and are retained for repair. Encrypted-only settings
are decrypted through the existing command before editing. Catalog destination
conflicts and customized ACME files are never silently overwritten. Switching a
populated catalog or changing an existing namespace/target layout requires a
separate workspace or the existing manual configuration procedures.

Setup always checks required providers. Skipping a required integration does not
make it ready. Failures are reported as `INCOMPLETE`; the bridge is not started.
Completed steps remain in place, so rerunning the wizard resumes by validating
existing state. This is not a transaction that rolls back previously completed
commands. Exit codes: `0` completed or cancelled before applying; `2` optional/setup
steps incomplete; `1` base validation or command failure; `130` interrupted.

An empty catalog is a scaffold, not a finished application workflow. Add commands,
recipes and project mappings using [the first-skill guide](first-skill.md).
Manual `core install`, `workspace init`, `workspace setup`, `workspace publish`
and integration commands remain supported unchanged.

## Maintenance and focused tests

`setup_wizard.py` owns interactive selection and orchestration. Workspace layout,
provider validation, publication, encryption and conversation behavior stay in
their existing components. Add an integration by giving it an explicit selection,
calling its existing validator/setup entrypoint and testing selection, reuse and
failure without external services. Never store skipped choices as permanent policy.

Permanent tests cover real temporary Git workspaces, the three links, repeated
runs, enabling Discord after skipping it, preserved credentials, ACME custom-file
protection, bootstrap help, and failure preventing bridge startup. Run offline:

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=tests:tooling/src .venv/bin/python -c \
  "import runpy,unittest; runpy.run_path('tests/acme_workflows/isolation.py')['deny_network'](); unittest.main(module=None, argv=['tests','test_setup_wizard'])"
```

The Linux network filter is inherited by child processes. Real account login,
bot permissions and a live conversation still require integration acceptance on
the selected services; the offline tests do not claim to verify those.
