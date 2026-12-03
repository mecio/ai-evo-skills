"""English text for deterministic conversation replies."""
from __future__ import annotations

import re


EXACT = {
    "Errore: impossibile leggere i metadati della issue. Verifica che issue-metadata.json sia presente e valido nel percorso atteso.":
        "Error: cannot read the issue metadata. Check that issue-metadata.json is present and valid at the expected path.",
    "Account non presente nel mapping identità; non puoi pilotare la issue da questo canale.":
        "This account is not in the identity mapping; it cannot control this issue from this channel.",
    "Account non autorizzato per questo progetto.": "This account is not authorized for this project.",
    "Turno precedente incompleto: serve recovery manuale.": "Previous turn incomplete; manual recovery is required.",
    "Troppe richieste per questa issue; riprova tra un minuto.":
        "Too many requests for this issue; try again in one minute.",
    "Questo canale ha già il bastone della issue.": "This channel already owns the issue conversation.",
    "Richiesta di cambio inviata al canale titolare. Può opporsi entro 10 secondi; riceverai un aggiornamento.":
        "Handoff request sent to the owner channel. It may oppose within 10 seconds; you will receive an update.",
    "Cambio di canale annullato per opposizione.": "Channel handoff cancelled by opposition.",
    "Interruzione richiesta; verifica dell'assegnazione necessaria.":
        "Stop requested; assignment verification is required.",
    "La lavorazione è stata interrotta; serve recovery dell'assegnazione.":
        "The work was interrupted; assignment recovery is required.",
    "Nessuna richiesta attiva compatibile con questo comando.": "No active request matches this command.",
    "Questo messaggio precede la domanda pendente; rispondi di nuovo.":
        "This message predates the pending question; please answer again.",
    "Ci sono più dati da chiarire: usa il CLI della issue per specificarli uno alla volta.":
        "Several inputs need clarification; use the issue CLI to provide them one at a time.",
    "Una conferma remota richiede la richiesta specifica dell'effetto e il suo riferimento.":
        "Remote confirmation requires a specific effect request and its reference.",
    "Questa richiesta è fuori dal progetto della issue e non posso eseguirla qui.":
        "This request is outside the issue's project and cannot be carried out here.",
    "Il file dei follow-up non è configurato.": "The follow-up file is not configured.",
    "Follow-up registrato nel file configurato. Nessun lavoro separato è stato avviato.":
        "Follow-up recorded in the configured file. No separate work was started.",
    "Questo lavoro è distinto dalla issue del thread. Posso solo fornirti informazioni; un Assignee può chiedere di annotarlo come follow-up.":
        "This work is separate from the thread's issue. I can only provide information; an Assignee can ask to record it as a follow-up.",
    "Non sei autorizzato a pilotare questa issue: non risulti tra gli Assignee in issue-metadata.json.":
        "You are not authorized to control this issue: you are not listed among the Assignees in issue-metadata.json.",
    "Mancano Assignee in issue-metadata.json.": "No Assignees are listed in issue-metadata.json.",
    "Nessuna conferma remota pendente con questo riferimento.":
        "No pending remote confirmation matches this reference.",
    "La creazione issue non è configurata per questo canale.":
        "Issue creation is not configured for this channel.",
    "Non sei autorizzato a creare issue da questo canale.":
        "You are not authorized to create issues from this channel.",
    "La creazione precedente ha esito incerto. Verifica GitHub e riconcilia manualmente prima di iniziare un'altra issue.":
        "The previous creation has an uncertain outcome. Check GitHub and reconcile it manually before starting another issue.",
    "Creazione della issue avviata; attendo la verifica remota.":
        "Issue creation started; awaiting remote verification.",
    "Il bastone è passato a Discord.": "Conversation ownership transferred to Discord.",
    "La richiesta di cambio è stata annullata dal canale titolare.":
        "The owner channel cancelled the handoff request.",
    "La richiesta di cambio è stata annullata: l'attore non è più autorizzato.":
        "The handoff request was cancelled: the actor is no longer authorized.",
    "Interruzione richiesta. Attendo la riconciliazione prima di dichiarare il turno fermato.":
        "Stop requested. Reconciliation is required before the turn can be declared stopped.",
    "Richiesta di acquisizione ricevuta e in coda: è in corso una lavorazione o ci sono messaggi precedenti. Riceverai l'esito nell'ordine di arrivo.":
        "Ownership request received and queued: work or earlier messages are pending. You will receive the result in arrival order.",
    "Richiesta di lavorazione ricevuta. Verifico autorizzazioni e contesto; seguirà l'esito del turno o un errore.":
        "Work request received. I will check authorization and context; a result or error will follow.",
    "Messaggio ricevuto. Verifico il contesto e ti risponderò; se c'è un turno in corso, la risposta seguirà la coda.":
        "Message received. I will check the context and reply; if a turn is running, the answer will follow the queue.",
    "Richiesta di esecuzione della skill ricevuta. Verifico autorizzazioni e contesto; seguirà l'esito del turno o un errore.":
        "Skill request received. I will check authorization and context; a result or error will follow.",
    "Richiesta di rebase e ripubblicazione del branch ricevuta. Verifico autorizzazioni e contesto; seguirà l'esito del turno o un errore.":
        "Rebase and branch republication request received. I will check authorization and context; a result or error will follow.",
    "Richiesta di ripresa ricevuta. Verifico l'assegnazione interrotta e il contesto; seguirà l'esito del turno o un errore.":
        "Resume request received. I will check the interrupted assignment and context; a result or error will follow.",
    "Il catalogo delle skill non è configurato.": "The skill catalog is not configured.",
    "La scelta del contesto non è configurata.": "Context selection is not configured.",
    "Solo l'Assignee titolare può scegliere il contesto.":
        "Only the owning Assignee may select the context.",
    "Scegli il contesto della issue con /context prima di proseguire.":
        "Select the issue context with /context before continuing.",
    "Non risulta un rebase del branch in attesa di autorizzazione per questa issue.":
        "No branch rebase is awaiting authorization for this issue.",
    "La skill non ha restituito un risultato valido.": "The skill returned an invalid result.",
    "Skill completata senza output.": "Skill completed without output.",
}


def render(text: str) -> str:
    if text in EXACT:
        return EXACT[text]
    if text.startswith("Comandi: "):
        return text.replace("Comandi: ", "Commands: ").replace("<riferimento>", "<reference>")
    if text.startswith("Issue #") and "Conversazione: canale titolare:" in text:
        return (text.replace("Conversazione: canale titolare:", "Conversation: Owner channel:")
                .replace("turno attivo:", "active turn:")
                .replace("richieste in coda:", "queued requests:")
                .replace("IA del dialogo:", "Conversation AI:")
                .replace("nessuno", "none").replace("sì", "yes")
                .replace(" Conferma ", " Confirmation ").replace(" su ", " on ")
                .replace(" per ", " for ").replace(" Mancano Assignee in issue-metadata.json: la issue non è pilotabile.",
                         " No Assignees in issue-metadata.json: this issue cannot be controlled."))
    substitutions = (
        (r"^Cambio di canale richiesto per issue-([0-9]+)\. Rispondi /oppose entro 10 secondi per annullarlo\.$",
         r"Channel handoff requested for issue-\1. Reply /oppose within 10 seconds to cancel it."),
        (r"^Cambio di canale (.+) per issue-([0-9]+)\.$",
         r"Channel handoff \1 for issue-\2."),
        (r"^Issue #([0-9]+) creata e verificata: (.+)$", r"Issue #\1 created and verified: \2"),
        (r"^È stato chiesto il cambio del canale di dialogo per issue #([0-9]+)\..*$",
         r"A conversation handoff was requested for issue #\1. Reply /oppose within 10 seconds; active work finishes before the handoff."),
        (r"^Conferma richiesta per issue #([0-9]+), (.+): (.+) su (.+) \(versione (.+)\)\. Riferimento (.+)\. .*$",
         r"Confirmation requested for issue #\1, \2: \3 on \4 (version \5). Reference \6. An Assignee may explicitly confirm the effect, issue and attempt, or use /approve <reference>."),
        (r"^Revocata la conferma (.+) per issue #([0-9]+), (.+), riferimento (.+)\.$",
         r"Confirmation for \1 revoked on issue #\2, \3, reference \4."),
        (r"^Confermato (.+) per issue #([0-9]+), (.+), riferimento (.+)\.$",
         r"Confirmed \1 for issue #\2, \3, reference \4."),
        (r"^Richiesta di cambio in coda \(posizione ([0-9]+)\);.*$",
         r"Handoff request queued at position \1; work or another request is in progress. You will receive an update."),
        (r"^Il dialogo della issue è sul canale (.+)\. Usa /take per chiedere il bastone\.$",
         r"The issue conversation is on channel \1. Use /take to request ownership."),
        (r"^Specifica il valore di (.+)\.$", r"Specify the value of \1."),
        (r"^Skill del progetto non trovata: (.+)\.$", r"Project skill not found: \1."),
        (r"^Nome skill ambiguo: (.+)\.$", r"Ambiguous skill name: \1."),
        (r"^(.+)\nDati richiesti: (.+)\.$", r"\1\nRequired inputs: \2."),
    )
    for pattern, replacement in substitutions:
        if re.match(pattern, text, re.DOTALL):
            return re.sub(pattern, replacement, text, flags=re.DOTALL)
    return text.replace("\nPer avviare il lavoro sulla issue usa /run con il profilo desiderato.",
                        "\nTo start work on the issue, use /run with the desired profile.")
