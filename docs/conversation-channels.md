# Dialogo sulle issue da CLI e Discord

Il servizio conversazionale usa gli stessi worklog delle recipe. Ogni thread Discord gestito è associato a una sola issue attiva. Il canale che avvia il primo dialogo conserva il bastone della issue; un altro canale usa `/take` e il titolare ha 10 secondi per rispondere `/oppose`. I lavori attivi terminano prima che inizi il conto alla rovescia.

## Preparazione

Il progetto deve avere `.ai-evo-work/` e comandi catalogo espliciti per la chat in sola lettura e per il supervisor. Dal worktree del progetto:

```bash
ai-evo-skills work conversations init \
  --chat-command enabu-cmd-discuss-github-issue \
  --supervisor-command enabu-cmd-supervise-github-issue-workflow \
  --ai-adapter codex \
  --supervisor-control-script scripts/enabu-supervisor-github-issue-workflow \
  --followups-path .ai-evo-work/OPEN-FOLLOWUPS.md \
  --creation-step-command enabu-cmd-design-github-issue-step \
  --creation-command enabu-cmd-create-github-issue \
  --creation-repository owner/repository
```

Il comando crea `.ai-evo-work/conversations/config.json` e `identities.json` con directory `0700` e file `0600`. Adattare i nomi dei comandi e i percorsi al catalogo reale. Il comando chat deve applicare `workspace: read-only`, `network: disabled`, senza capability remote e restituire un oggetto JSON conforme al proprio output schema.

Compilare manualmente `identities.json`:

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
      "external_accounts": [
        {"adapter": "discord", "external_user_id": "555555555555555555"}
      ],
      "role": "developer",
      "enabled": true,
      "can_create_issue": true,
      "repository_allowlist": ["owner/repository"]
    }
  ]
}
```

`github_login` deve coincidere con un Assignee in `issue-metadata.json` per pilotare quella issue. Il metadata locale è la fonte operativa: il catalogo lo inizializza leggendo GitHub una volta, poi l'elenco degli Assignee cambia soltanto con una modifica manuale. Un account mappato non Assignee può leggere lo stato e chiedere informazioni, senza avviare lavori o approvare effetti.

Il file delle identità può essere cifrato per il trasferimento:

```bash
ai-evo-skills work conversations identities encrypt
ai-evo-skills work conversations identities decrypt
```

La password viene chiesta sul terminale. La copia `.enc` usa AES-GCM con AAD specifico per `identities.json`; il testo in chiaro rimane locale e privato. La cifratura non modifica il formato dei file Discord esistenti.

## CLI

```bash
ai-evo-skills work conversations cli --issue 42
ai-evo-skills work conversations cli --issue 42 --text '/status'
```

La CLI risolve l'identità da `git user.email` e usa il mapping privato. Il turno interattivo si chiude con `/exit`. La chiusura del terminale non trasferisce il bastone. Per richiederlo dall'altro canale usare `/take`; il titolare riceve la richiesta e può opporsi con `/oppose` entro 10 secondi.

Comandi disponibili nel dialogo: `/status`, `/run supervised-local`, `/run supervised-draft-prs`, `/take`, `/oppose`, `/stop`, `/approve <riferimento>`, `/revoke <riferimento>`, `/help`. Il testo libero passa prima da un comando catalogo in sola lettura. Una proposta di lavoro sulla issue può avviare il supervisor solo se il messaggio è chiaramente operativo e l'attore è Assignee; il profilo remoto deve essere nominato esplicitamente. Un lavoro distinto può essere annotato nel file di follow-up configurato su richiesta esplicita, senza eseguirlo.

## Discord

Configurare prima il publisher Discord come descritto in [discord-publisher.md](discord-publisher.md). Il bot richiede l'intent Gateway `message_content` abilitato anche nelle impostazioni dell'app Discord. Installare l'extra `discord` del pacchetto (`pip install '.[discord]'`) nell'ambiente del bridge, quindi avviare:

```bash
ai-evo-skills work conversations run --adapter discord
ai-evo-skills work conversations start --adapter discord
ai-evo-skills work conversations status --adapter discord
ai-evo-skills work conversations stop --adapter discord
```

`run` resta in foreground; `start` avvia un processo separato. Il bridge riceve dialoghi sulle issue solo nei thread gestiti dal publisher. Nel canale padre, `/new-issue` avvia la progettazione di una nuova issue per uno sviluppatore mappato con `can_create_issue`. Il core conserva la bozza per attore, verifica l'approvazione del testo e chiede in un turno successivo l'autorizzazione alla creazione remota. Se la chiamata remota ha esito incerto, la creazione resta ferma per riconciliazione manuale. Alla connessione il bridge rilegge i messaggi REST dal cursore locale; al primo avvio stabilisce il cursore del canale padre senza riprocessarne la cronologia precedente. I messaggi del bot, webhook, DM, thread archiviati e attachment non avviano turni AI. Le risposte lunghe vengono suddivise in parti con marker di consegna; il client Discord disabilita le mention.

## Conferme remote e recovery

Un helper del catalogo richiede una conferma prima di ciascun effetto remoto con `work conversations effect request`; quando lo stesso effetto sta per avvenire, richiama `effect authorize` usando una versione della risorsa riletta. Dopo la verifica remota richiama `effect complete`. La richiesta è legata a issue, tentativo, effetto (`push_branch`, `pr_create`, `pr_update`, `pr_draft`), target e digest SHA-256 della versione, scade dopo 30 minuti ed è consumabile una sola volta. `effect status` mostra anche una conferma già approvata o consumata. Un consumo senza esito verificato blocca gli effetti successivi della issue finché un operatore non riconcilia il risultato. `/approve <riferimento>` e una frase esplicita che nomina effetto, issue e tentativo usano lo stesso stato. `/revoke <riferimento>` annulla una richiesta pendente o già approvata; `/stop` revoca la conferma corrente prima di terminare il turno. L'autopilot può autorizzare soltanto `push_branch` quando il relativo controllo è attivo; PR e altri effetti richiedono una conferma distinta.

Nei job paralleli Enabu i checkpoint restano nella sessione dell'epic; prima di un push o di una PR il catalogo registra una provenance nell'attempt della sub-issue. Il gate usa issue, Assignee, repository e attempt della sub-issue. Se metadata o provenance non sono coerenti, l'effetto si ferma per riconciliazione.

`/stop` segnala il processo del turno soltanto dopo avere verificato PID e identità dell'Assignee. Il core verifica l'assegnazione del supervisor con lo script configurato prima di interromperla. Se non può provare la titolarità, lascia la issue in `recovery-required`:

```bash
ai-evo-skills work conversations status --adapter discord
ai-evo-skills work conversations recover --issue 42
```

Il recovery rifiuta un processo ancora vivo o un'assegnazione di un altro owner. Il log del bridge è `.ai-evo-work/conversations/runtime/discord.log`; la trascrizione e lo stato del bastone sono nella cartella della issue.
Se il wrapper è morto senza lasciare prova della pulizia del suo process tree, dopo una verifica manuale dei figli
si può usare `recover --issue 42 --process-tree-verified-dead`. L'opzione non supera il controllo dell'owner
dell'assegnazione.
