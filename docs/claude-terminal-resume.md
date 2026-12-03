# Riprendere una recipe da Claude nel terminale

Questa procedura serve quando una recipe avviata dalla conversazione Discord si è fermata su una domanda,
un errore o un guard di contesto e vuoi continuare dalla sessione Claude Code nel terminale o nell'integrazione
JetBrains. La recipe deve essere ripresa dal catalogo e dal suo worklog: non modificare a mano `events.jsonl`,
`current.json`, il journal della recipe o `conversations/control.json`.

## 1. Verifica lo stato condiviso

Dal worktree applicativo che contiene `.ai-evo` e punta allo stesso `.ai-evo-work`, controlla conversazione,
workflow e delega:

```sh
.ai-evo/bin/ai-evo-skills work conversations status --adapter discord
.ai-evo/bin/ai-evo-skills work autopilot status --issue 12905
```

`conversations status` descrive il turno Discord e il relativo owner; `autopilot status` descrive la delega
dell'attuale tentativo. Nessuno dei due comandi prova che un processo Claude sia ancora vivo. Per lo stato del
workflow usa le activity note mostrate da `!status` oppure leggi il worklog locale. Un evento `started` senza
un esito indica un passo registrato come aperto, non una prova di processo attivo.

Questa ripresa lascia l'ownership della conversazione a Discord. Non usare `!take`, `/take` o
`work conversations cli --issue` e non modificare `conversations/control.json`: qui Claude esegue la recipe dal
worktree coordinatore e scrive nello stesso worklog, mentre Discord resta il canale proprietario per le risposte,
le approvazioni e le decisioni. `autopilot enable` modifica solo la delega dell'attuale tentativo e non trasferisce
l'ownership.

Se il tentativo non ha ancora un obiettivo di autopilot, scegline uno esplicitamente. Per una recipe che può
arrivare alla pubblicazione di una bozza PR:

```sh
.ai-evo/bin/ai-evo-skills work autopilot enable \
  --issue 12905 --goal draft-pr --source cli
```

Per il solo push del branch usa `--goal branch-only`. Se il record è storico e manca il goal, usa invece:

```sh
.ai-evo/bin/ai-evo-skills work autopilot migrate-goal \
  --issue 12905 --goal draft-pr
```

Il comando rifiuta un tentativo non più attivo o un obiettivo conflittuale.
L'abilitazione registra il consenso e non avvia da sola la recipe.

## 2. Prepara Claude nel worktree corretto

Installa gli hook una volta in ogni worktree nel quale Claude lavora:

```sh
.ai-evo/bin/ai-evo-skills work activity install-claude-hooks
```

Apri Claude dalla checkout coordinatrice selezionata dalla conversazione. Se esiste un binding di contesto,
verificalo prima di eseguire una nuova transizione. La verifica richiede i valori del binding e del worklog:

```sh
.ai-evo/bin/ai-evo-skills work conversations context verify \
  --repository-root "$PWD" \
  --issue 12905 \
  --worklog-session-name '<sessione>' \
  --expected-coordinator-root '<checkout-coordinatrice>' \
  --expected-context-id '<context-id>' \
  --expected-trunk-ref '<trunk-ref>'
```

La risposta `verified` consente la gestione della conversazione senza cambiare il suo owner; `unbound` o `mismatch`
richiede di risolvere il binding attraverso il canale proprietario prima di riprendere. Il percorso dal quale hai
lanciato Claude non seleziona da solo il worktree e un errore di ownership non va aggirato con un take locale.

## 3. Chiedi a Claude di riprendere il prefisso verificato

Nel terminale di Claude usa una richiesta esplicita, indicando issue, recipe e motivo della pausa. Per esempio:

```text
Riprendi la recipe acme-recipe-04-implement-github-issue per issue 12905 dal worklog e dal journal esistenti.
Rileggi l'ultimo risultato verificato, non ricominciare i passi completati e non inventare un nuovo tentativo.
Prima di ogni transizione usa runtime recipe advance; esegui solo lo step ready e conserva il suo output completo.
Se il guard di contesto o un effetto remoto fallisce, registra una waiting/failed activity note con il motivo e fermati.
```

Claude deve pianificare la recipe con l'adapter corrente e usare `runtime recipe advance` per ottenere il prossimo
step. Non usare `runtime command execute` su un piano non risolto e non copiare manualmente un token di activity
da un altro tentativo. Se il piano restituisce `activity.note_context`, gli hook associano automaticamente la
sessione Claude; in caso contrario esegui dalla Bash tool di Claude:

```sh
.ai-evo/bin/ai-evo-skills work activity bind-claude --context '<note_context>'
```

## 4. Scrivi activity note durante la ripresa

Per note legate allo step usa il contesto ricevuto dal piano e un ID logico stabile. Le note sono locali; il
publisher Discord le consegna in un processo separato:

```sh
.ai-evo/bin/ai-evo-skills work activity note \
  --context '<note_context>' \
  --note-id resume-check \
  --status progress \
  --message 'Ripresa dal terminale Claude dopo verifica del contesto'
```

Usa `waiting` per una decisione necessaria, `failed` per un problema osservato e `completed` solo dopo aver
verificato l'esito. Mantieni lo stesso `--note-id` e lo stesso testo quando ritenti la stessa osservazione:
la scrittura è idempotente e un conflitto viene segnalato senza modificare il worklog. Non inserire output grezzi,
segreti o credenziali nel messaggio.

Dopo la scrittura locale, verifica eventualmente la consegna dell'evento specifico:

```sh
.ai-evo/bin/ai-evo-skills work activity delivery \
  --issue 12905 --event-id '<event-id>' --session '<sessione>'
```

`confirmed` prova la registrazione locale dell'ID Discord; `local_only` o `pending_confirmation` non provano
che il messaggio sia già visibile. Tieni attivo un solo publisher per ogni `.ai-evo-work` condiviso:

```sh
.ai-evo/bin/ai-evo-skills work discord start
```

## 5. Quando fermarsi e quando consegnare

Se Claude incontra una richiesta di approvazione o una decisione fuori perimetro, lascia una nota `waiting` e
attendi la risposta prevista dal canale proprietario. Non aggirare il guard cambiando owner, manifesti o file di
controllo. Se il wrapper Discord è morto ma potrebbe avere figli ancora attivi, verifica il process tree prima di
usare il comando di recovery, che richiede l'issue:

```sh
.ai-evo/bin/ai-evo-skills work conversations recover --issue 12905
```

Passa `--process-tree-verified-dead` solo dopo aver verificato manualmente che tutti i processi nativi figli siano
terminati. L'opzione non sostituisce la verifica dell'owner o dell'assegnazione.

Quando la recipe termina, il catalogo deve registrare la transizione `completed` e l'eventuale PR verificata.
Solo dopo la chiusura del workflow usa `work autopilot complete --issue 12905`; così il tentativo non può essere
riabilitato accidentalmente.

Per il contratto dettagliato di pianificazione e journal consulta [Recipe runtime](recipe-runtime.md), per gli
hook consulta [Claude human-input activity](claude-permission-activity.md), e per i guard di delega
[Issue autopilot](autopilot-core.md).
