"""Static, side-effect-free help for conversation commands."""
from __future__ import annotations

from difflib import get_close_matches

# Syntax, Italian description, English description, example arguments.
COMMAND_HELP = {
    "investigate-error": ("", "Esamina in sola lettura l’ultimo blocco del supervisor e suggerisce passi verificabili.", "Read the latest supervisor failure and suggest verified next steps without changing state.", ""),
    "resolve-error": ("<riferimento> preview|yes|no", "Mostra e conferma una correzione verificata proposta dall'indagine; richiede una nuova approvazione del piano se ne cambia il digest.", "Preview and confirm a verified correction proposed by an investigation; a changed plan digest requires new approval.", ""),
    "toolbar": ("", "Mostra Stato, Piano, Esecuzione e Impostazioni come pulsanti Discord. Apri una categoria per scegliere un comando; i riferimenti si scrivono nel thread.", "Show Status, Plan, Execution and Settings as Discord buttons. Open a category to choose a command; type references in the thread.", ""),
    "issues": ("[tag ...]", "Elenca le issue aperte assegnate a te. Ogni tag deve comparire nel titolo o nella milestone; usa le virgolette per una frase. Disponibile in issue-project senza selezionare un checkout.", "List open issues assigned to you. Every tag must appear in the title or milestone; quote a phrase to keep it together. Available in issue-project without selecting a checkout.", "parser login"),
    "overview": ("", "Nel thread issue-project elenca le issue locali del repository con stato del supervisor salvato, percentuale delle stazioni completate e verifica attuale del PID IA. Non richiede un checkout.", "In issue-project list local repository issues with saved supervisor status, completed station percentage and a current AI PID check. No checkout required.", ""),
    "usage": ("", "Nel thread issue-project mostra la percentuale di utilizzo IA rimanente, se disponibile dal provider. Non richiede un checkout né avvia un turno IA.", "In issue-project show the remaining AI usage percentage when the provider exposes it. No checkout or AI turn is needed.", ""),
    "switch-ai": ("[codex|claude]", "Alias precedente di switch-ai-core; disponibile solo in issue-project.", "Legacy alias for switch-ai-core; available only in issue-project.", "claude"),
    "switch-ai-core": ("[codex|claude]", "Senza argomento mostra l'IA corrente; in issue-project cambia l'IA del dialogo e supervisor per tutte le issue. Non cambia l'IA del lavoro del catalogo.", "Without an argument, show the current AI; in issue-project, switch conversation and supervisor AI for all issues. Catalog work AI stays separate.", "claude"),
    "switch-ai-catalog": ("[codex|claude]", "Senza argomento mostra l'IA corrente; in issue-project cambia l'IA predefinita per comandi e recipe del catalogo in tutte le issue; nel thread di una issue cambia solo quella issue. Gli executor espliciti dei passi restano validi.", "Without an argument, show the current AI; in issue-project, switch the default AI for catalog commands and recipes in all issues; in an issue thread, switch only that issue. Explicit step executors still apply.", "codex"),
    "refine": ("[--answer <text> | --new-attempt <reason>]", "Rivede la definizione della issue con la recipe mappata dal catalogo. Se la 01 pone una domanda, rispondi nella stessa conversazione o usa --answer: la recipe riparte nello stesso attempt. Un nuovo attempt richiede --new-attempt e un motivo. Non autorizza modifiche remote né abilita autopilot.", "Refine the issue through the catalog-mapped recipe. If stage 01 asks a question, reply in the same conversation or use --answer: the recipe resumes in the same attempt. A new attempt requires --new-attempt and a reason. Does not authorize remote edits or enable autopilot.", ""),
    "resume-base": ("", "Riprende il comando base sospeso della recipe 01 usando il piano, i risultati e il checkpoint originali; richiede la scelta già registrata nello stesso adapter e attempt.", "Resume the paused stage 01 base command with the original plan, results and checkpoint; requires the recorded choice in the same adapter and attempt.", ""),
    "run": ("[supervised-local|supervised-branch-only|supervised-draft-prs]", "Senza profilo mostra le modalità disponibili; con un profilo avvia o riprende il workflow. supervised-local: implementazione e review locali; supervised-branch-only: anche push dei branch; supervised-draft-prs: anche PR draft. Richiede Assignee titolare e contesto verificato. L'autopilot va abilitato separatamente.", "Without a profile, shows the available modes; with a profile, starts or resumes the workflow. supervised-local: local implementation and review; supervised-branch-only: also push branches; supervised-draft-prs: also create draft PRs. Requires the owning Assignee and a verified context. Enable autopilot separately.", "supervised-draft-prs"),
    "resume": ("", "Riprende il supervisor interrotto o un segmento di recovery `incomplete` con checkpoint verificato, mantenendo il profilo registrato. Il catalogo verifica worktree e checkpoint prima di agire; non cambia la delega autopilot.", "Resume the interrupted supervisor or an `incomplete` recovery segment with a verified checkpoint, preserving its recorded profile. The catalog checks the worktree and checkpoints before acting; autopilot consent is unchanged.", ""),
    "autopilot": ("enable|disable|status", "Registra o revoca il consenso, oppure mostra lo stato. enable non avvia il lavoro: il successivo run sceglie l'obiettivo. Solo l'Assignee titolare può modificare il consenso.", "Record or revoke consent, or show status. enable does not start work: the next run selects the goal. Only the owning Assignee can change consent.", "enable"),
    "status": ("", "Mostra conversazione, activity e ultimo supervisor, inclusi interruzione e timeout registrati.", "Show conversation, activity and latest supervisor state, including recorded interruption and timeout.", ""),
    "progress": ("", "Mostra run, recipe, ultimo evento del supervisor, checkpoint e processo del turno verificato dai record locali. Non avvia lavoro.", "Show the run, recipe, latest supervisor event, checkpoint and turn process verified from local records. Does not start work.", ""),
    "progressbar": ("", "Stima le stazioni completate verso il branch pubblicato (07) o le draft PR (08), in base al profilo del supervisor. Conta le stazioni, non il tempo residuo.", "Estimate completed stations toward a published branch (07) or draft PRs (08), using the supervisor profile. Counts stations, not remaining time.", ""),
    "plan-info": ("", "Crea localmente i file del piano se mancano e le fonti 02/03 sono verificabili, poi mostra Markdown, JSON e validazione. Non avvia l'implementazione.", "Create the local plan files when missing and stage 02/03 sources are verified, then show Markdown, JSON and validation. Does not start implementation.", ""),
    "plan-progress": ("", "Mostra titolo della issue, metadati canonici del piano e prossimo passo con pulsante, senza avviare l'implementazione.", "Show the issue title, canonical plan metadata and next step with a button, without starting implementation.", ""),
    "adopt-wip": ("", "Opzionale: riapre la domanda di adozione nel canale corrente. Rispondi Sì/No o usa i pulsanti; non occorre digitare digest.", "Optional: reopens the adoption question in this channel. Answer Yes/No or use its buttons; no typed digest is required.", ""),
    "approve-plan": ("[sha256]", "Senza digest mostra il piano e un pulsante di conferma; con il digest valida il JSON tecnico corrente. Richiede l'Assignee titolare; non avvia il supervisor.", "Without a digest, shows the plan and a confirmation button; with the digest, validates the current technical JSON. Requires the owning Assignee; does not start the supervisor.", "a" * 64),
    "sync-base": ("", "Actualizza la base scelta solo in fast-forward; preserva modifiche locali e gate del piano. Poi riseleziona la base.", "Fast-forward the selected base only; preserve local changes and plan gates, then select the base again.", ""),
    "revise-plan": ("[choices <workspace_mode|base_branch> <pagina> | confirm | <sha256> campo=valore ...]", "Completa modalità workspace e branch base verificato. Context e modalità di esecuzione sono dati della checkout e della 03, non modificabili qui. Conferma il riepilogo; pubblicazione GitHub e validazione del nuovo digest restano separate.", "Complete workspace mode and a verified base branch. Context and execution mode come from the checkout and stage 03 and cannot be changed here. Confirm the summary; GitHub publication and validation of the new digest remain separate.", ""),
    "queue": ("", "Mostra messaggi Discord in attesa, richieste di titolarità e turni AI attivi. Il bridge attuale non crea sub agent.", "Show waiting Discord messages, ownership requests and active AI turns. The current bridge does not create subagents.", ""),
    "context": ("[id]", "Elenca i contesti o seleziona quello della issue. Solo l'Assignee titolare può selezionarlo; un conflitto nelle evidenze richiede riconciliazione.", "List contexts or select the issue context. Only the owning Assignee may select it; conflicting evidence needs reconciliation.", ""),
    "take": ("", "Chiede il controllo della conversazione. Il titolare può opporsi entro 10 secondi; il lavoro attivo termina prima del passaggio.", "Request conversation ownership. The owner has 10 seconds to oppose; active work finishes before handoff.", ""),
    "oppose": ("", "Il titolare rifiuta il passaggio di controllo pendente.", "The owner rejects a pending handoff.", ""),
    "stop": ("", "Richiede l'interruzione del lavoro. Può essere necessaria una verifica di recovery prima di riprendere.", "Request cancellation of active work. Recovery checks may be needed before resuming.", ""),
    "approve": ("<reference>", "Approva lo specifico effetto remoto pendente usando il riferimento mostrato dal bot.", "Approve a specific pending remote effect using the reference shown by the bot.", "<reference>"),
    "revoke": ("<reference>", "Revoca l'autorizzazione dell'effetto remoto indicato.", "Revoke authorization for the specified remote effect.", "<reference>"),
    "language": ("en|it", "Imposta la lingua di questa conversazione.", "Set this conversation's language.", "it"),
    "skill": ("recipe|cmd [name]", "Elenca o cerca recipe e comandi del catalogo. Per eseguire una skill usa il suo nome come comando; la issue viene dal thread.", "List or search catalog recipes and commands. Execute a skill by using its name as a command; the issue comes from the thread.", "recipe"),
    "rebase-branch": ("", "Riprende una pausa per rebase del profilo supervised-branch-only, richiedendo rebase e ripubblicazione del branch. Non richiede una PR; restano i controlli sugli effetti remoti.", "Resume a supervised-branch-only rebase pause, requesting rebase and branch republication. Does not request a PR; remote-effect checks still apply.", ""),
    "new-issue": ("", "Avvia il dialogo di creazione nel thread issue-project o nel canale padre. Richiede il permesso di creare issue; contesto e conferme vengono richiesti durante il flusso.", "Start issue design in issue-project or the parent channel. Requires issue creation permission; context and confirmations are requested during the flow.", ""),
    "reconcile-issue": ("", "Rilegge journal e GitHub quando la creazione della issue ha esito incerto. Non ripete il POST; presenta le candidate verificate e richiede una scelta.", "Read the journal and GitHub after an uncertain issue creation. Never repeat the POST; present verified candidates for a human choice.", ""),
    "issue": ("<number>", "Mostra i dettagli di una issue GitHub del repository del progetto senza importarla.", "Show details of a GitHub issue in the project repository without importing it.", "42"),
    "import-issue": ("<number>", "Registra una issue GitHub esistente e crea o recupera il suo thread Discord tramite il publisher.", "Register an existing GitHub issue and create or recover its Discord thread through the publisher.", "42"),
    "help": ("", "Elenca i comandi. Aggiungi --help a un comando per sintassi e dettagli senza eseguirlo.", "List commands. Append --help to a command for syntax and details without executing it.", ""),
}


def suggested_command(name: str) -> str | None:
    """Suggest only a close built-in command, never an unverified project skill."""
    matches = get_close_matches(name, COMMAND_HELP, n=1, cutoff=0.75)
    return matches[0] if matches else None


def command_help(name: str, *, language: str, prefix: str) -> str:
    syntax, italian, english, example = COMMAND_HELP[name]
    if language == "it":
        syntax = syntax.replace("<number>", "<numero>")
    invocation = f"{prefix}{name}" + (f" {syntax}" if syntax else "")
    sample = f"{prefix}{name}" + (f" {example}" if example else "")
    answer = f"{invocation}\n\n{italian if language == 'it' else english}\n\n{'Esempio' if language == 'it' else 'Example'}: {sample}"
    if name in {"switch-ai-core", "switch-ai-catalog"}:
        heading = "File di configurazione" if language == "it" else "Configuration files"
        paths = ([
            (".ai-evo-work/conversations/config.json", "initial ai_adapter"),
            (".ai-evo-work/conversations/ai-adapter-core.json", "project choice"),
            (".ai-evo-work/conversations/ai-adapter.json", "legacy project fallback"),
            (".ai-evo-work/integrations/connectors/codex/model-routing.json", "Codex model and reasoning"),
            (".ai-evo-work/integrations/connectors/claude/model-routing.json", "Claude model and reasoning"),
        ] if name == "switch-ai-core" else [
            (".ai-evo-work/conversations/config.json", "initial ai_adapter"),
            (".ai-evo-work/conversations/ai-adapter-catalog.json", "project choice"),
            (".ai-evo-work/issue-<number>/conversations/catalog-ai.json", "issue choice"),
            (".ai-evo-work/conversations/ai-adapter.json", "legacy project fallback"),
            (".ai-evo-work/issue-<number>/conversations/ai-adapters.json", "legacy conversation fallback"),
            (".ai-evo-prj/skills/config/model-routing.yaml", "catalog command models"),
            (".ai-evo-prj/skills/catalog/recipes/<recipe>/recipe.yaml", "explicit step executors"),
        ])
        answer += "\n\n" + heading + ":\n" + "\n".join(
            f"- `{path}` — {description}" for path, description in paths)
    return answer


ISSUE_COMMAND_ORDER = (
    "status", "progress", "progressbar", "investigate-error", "resolve-error", "plan-info", "plan-progress", "sync-base", "revise-plan", "approve-plan", "adopt-wip", "queue", "context", "refine", "resume-base", "run", "resume", "rebase-branch",
    "skill", "autopilot", "take", "oppose", "stop", "approve", "revoke",
    "language", "switch-ai-catalog", "help",
)


def command_list(*, language: str, prefix: str) -> str:
    """List issue-thread commands with short descriptions from their detailed help."""
    italian = language == "it"
    lines = ["Comandi della issue:" if italian else "Issue commands:"]
    for name in ISSUE_COMMAND_ORDER:
        syntax, description_it, description_en, _ = COMMAND_HELP[name]
        invocation = f"{prefix}{name}" + (f" {syntax}" if syntax else "")
        description = (description_it if italian else description_en).split(". ", 1)[0].rstrip(".")
        lines.append(f"- `{invocation}` — {description}.")
    lines.append("- `" + prefix + ("<nome-skill>` — Esegue una skill del catalogo per questa issue."
                                    if italian else "<skill-name>` — Run a catalog skill for this issue."))
    lines.append((f"Dettagli: {prefix}<comando> --help." if italian else
                  f"Details: {prefix}<command> --help."))
    return "\n".join(lines)
