# Worklog temporaneo — autopilot per issue

Data: 2026-11-27. Stato: progettazione concordata, implementazione non iniziata.
Contesto: la issue Enabu #12543 si è fermata prima del push della recipe 04 per chiedere una conferma umana. Il problema ha motivato una delega esplicita e limitata per issue, valida anche quando l'AI lavora nell'IDE o in worktree diversi.

## Decisioni raccolte

- L'autopilot è specifico di una issue e del suo tentativo di workflow, non un interruttore globale. Lo stato deve vivere nel worklog condiviso `.ai-evo-work`, comune ai worktree di sviluppo.
- Si può attivare o disattivare sia con un comando CLI sia rispondendo a una domanda nelle recipe 00 o 01. Entrambi i percorsi scrivono **lo stesso stato** tramite un'unica funzione; la risposta libera non va interpretata implicitamente come autorizzazione.
- Nella recipe 00 la scelta nasce quando l'issue non ha ancora un numero: conservarla nella sessione `issue-pending` e associarla al numero restituito dalla creazione. Nella recipe 01 il numero è già noto.
- Ogni recipe e ogni cmd riferiti alla issue devono leggere il flag. Il runtime deve ricontrollarlo prima di ogni operazione autorizzata, anche se il piano è stato creato prima di un successivo `disable`. Gli helper di scrittura remota devono verificare autonomamente issue, operazione, target e limiti; un'istruzione nel prompt non costituisce un guardrail sufficiente.
- L'abilitazione deve consentire all'AI di proseguire dalla fase iniziale alla conclusione del workflow, fermandosi soltanto per i casi censiti. Le fermate devono comparire come activity note `waiting` e arrivare su Discord; quando l'attesa termina deve comparire una nota successiva.
- Non modificare `CLAUDE.md` per questo scopo. Nel workspace Enabu `CLAUDE.local.md` dà precedenza a `.ai-evo-prj/entrypoint.md` in caso di conflitto. L'entrypoint e la direttiva `GEN-017` richiedono oggi una conferma immediata prima di ogni scrittura remota: occorre introdurre lì l'eccezione circoscritta per l'autopilot.

## Stato attuale verificato

- La recipe Enabu 04 ha già `publish_branch: true` come default e uno step `publish_branch`. L'helper `enabu-git-local push-branch` verifica worktree pulita, branch, commit, remote e OID, esegue un solo push non forzato e controlla il risultato. Non esiste ancora un flag autopilot per issue.
- Le recipe 00 e 01 raccolgono già decisioni dialogiche. Entrambe dichiarano di non avviare automaticamente la fase successiva: per il percorso completo servirà anche un coordinatore tra recipe, oppure un'estensione esplicita del workflow.
- Il comando `work discord activity mute|unmute|status` gestisce invece un interruttore **globale** di pubblicazione; è un precedente per il comportamento CLI e la scrittura atomica, non il luogo dove salvare l'autopilot.
- La registrazione delle domande finali di Claude nelle activity note è stata corretta nel commit `9014934` di questo repository. Questo hook segnala l'attesa ma non concede autorizzazioni.

## Proposta di interfaccia e contratto

```text
.ai-evo/bin/ai-evo-skills work autopilot enable --issue 12543
.ai-evo/bin/ai-evo-skills work autopilot disable --issue 12543
.ai-evo/bin/ai-evo-skills work autopilot status --issue 12543
```

Definire un record versionato nel worklog della issue con identità del repository, numero di issue, tentativo, stato, ambito delle operazioni consentite, provenienza della decisione (`cli`, `recipe-00` o `recipe-01`) e timestamp. `enable` e `disable` devono essere idempotenti; completamento o archiviazione devono impedire il riuso accidentale della delega. Non serializzare token, comandi liberi o credenziali nel record o nelle activity note.

La domanda della 00/01 deve elencare chiaramente l'ambito delle operazioni remote che saranno eseguite senza ulteriori conferme. Il setter registra solo una risposta affermativa esplicita. Il flag non deve autorizzare implicitamente force push, merge, tag, release, deploy, modifica di altre issue o ripetizione di una scrittura remota fallita.

Prima di implementare, fissare l'elenco esatto delle operazioni comprese nel workflow autonomo (per esempio push iniziale, creazione/aggiornamento PR, commenti o chiusura della issue) e i casi di arresto. Candidati già emersi: decisione funzionale aperta, test falliti, modifica fuori perimetro, divergenza del ref remoto, operazione non censita o stato autopilot disabilitato. Il controllo deve restituire un motivo strutturato e registrare `waiting` quando serve lo sviluppatore.

## Ripresa: ordine di lavoro suggerito

1. Definire schema e API del record per issue nel core, con lock, validazione dell'identità del repository e del tentativo, lettura e toggle CLI. Aggiungere test per idempotenza, worktree condivisi, disabilitazione e record obsoleto.
2. Collegare la stessa API alle risposte esplicite delle recipe 00/01. Per la 00, gestire in modo atomico la promozione `issue-pending` → `issue-<numero>` dopo la creazione della issue. Testare anche risposta negativa o assente.
3. Esporre lo stato risolto a recipe e cmd nel piano/handoff, ma ricontrollarlo al momento dell'effetto remoto. Integrare gli helper che scrivono sul remoto con una verifica circoscritta, senza concedere Bash o Git generici.
4. Allineare `.ai-evo-prj/entrypoint.md`, `GEN-017` e i contratti delle recipe/cmd Enabu. Non toccare `CLAUDE.md`. Distinguere l'autorizzazione del workflow dalla conferma manuale richiesta per operazioni fuori ambito.
5. Implementare il coordinamento fra recipe per avanzare fino alla conclusione quando l'autopilot è attivo; fermarsi per i motivi censiti e pubblicare note `waiting`/ripresa. Verificare un flusso end-to-end con worktree isolata e Discord attivo.

## Percorsi utili

- Core: `tooling/src/ai_evo_skills/cli.py`, `activity.py`, `recipe_runtime.py`, `claude_activity_hook.py`, `docs/discord-publisher.md` in questo repository.
- Enabu: `/home/devel/Documenti/vms/workspace/CLAUDE.local.md`, `.ai-evo-prj/entrypoint.md`, `.ai-evo-prj/directives/enabu-generali.md`, `.ai-evo-prj/skills/catalog/recipes/enabu-recipe-{00,01,04}-*`, `.ai-evo-prj/scripts/enabu-git-local`.
- Worklog condiviso Enabu sul PC attuale: `/home/devel/Documenti/phpstormproject/torostudio/ai-evo-work-mulino/`. Questo percorso è locale alla macchina e non va assunto sull'altro PC.

Nessun codice autopilot è stato modificato durante questa discussione. Questo file è un handoff temporaneo: dopo l'implementazione, trasferire le decisioni stabili nella documentazione ordinaria ed eliminarlo.
