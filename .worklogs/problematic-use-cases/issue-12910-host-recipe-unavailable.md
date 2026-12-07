# #12910: esito host mancante con WIP L0

## Osservazione

Nel `run-008` del 2026-12-07 il supervisor ha deciso la 04 stacked L0 con piano approvato, workspace isolato e base #12909. Il runner host ha completato `sync_existing_workspace_base` e `prepare_workspace`. Il supervisor ha terminato il turno mentre `implement_issue` era ancora attivo: in quel momento `native.stdout` era vuoto, `results.json` si fermava allo step precedente e non esisteva una sessione 04. Il comando ha poi concluso due commit e scritto il JSON nativo, ma `diagnostic.json` registra `output-delivery-failed` con `native_exit_code: 0` e `Broken pipe`. Nessuna pubblicazione remota risulta dai checkpoint.

## Difetto e protezione

Il report del catalogo continuava a rispondere `ready` per la stessa 04, benché la worktree isolata contenesse WIP. Un nuovo run avrebbe potuto ripetere l'implementazione su file già scritti. Il report ora verifica lo stato Git prima della prima 04 stacked e restituisce `manual-assessment-required` se trova modifiche non registrate. Il test `test_stacked_04_preserves_uncheckpointed_isolated_wip` verifica il blocco e la conservazione del file.

Il `run-008` è stato registrato come incompleto e rilasciato dopo aver verificato `active_work=null` e la fine del turno del supervisor. Questa prova non dimostrava che il comando figlio fosse terminato: l'output nativo è arrivato in seguito. Il recupero legge il JSON solo dopo il `native_exit_code: 0`, lo rivalida con lo schema, confronta branch, base, HEAD, commit e worktree, e salva ricevuta e stato sotto `attempt-01/04-host-output-recovery-run-008`. I 12 test Feature L0 passano. Il checkpoint locale `implement_issue` è stato registrato; la sessione 04 resta `active` in attesa del passo di pubblicazione.

## Recupero ancora necessario

Il core recupera ora automaticamente l'output nativo solo se il comando è terminato con codice zero, l'unico errore è `output-delivery-failed` e lo schema accetta l'artefatto. Il test copre recupero e rifiuto di timeout/output invalido. Occorre ancora rendere osservabile una recipe host lunga: una capability occupata dalla recipe non risponde ai comandi di registrazione e rilascio del supervisor. La pubblicazione del branch resta soggetta al gate remoto e alla relativa autorizzazione.

## Decisione per il push

La modalità `supervised-draft-prs` del piano definisce l'obiettivo della lavorazione, ma un controllo esterno può richiedere un consenso più specifico prima del push. In questo caso il sistema deve creare una richiesta `push_branch` con issue, attempt, target remoto e versione ricavata da OID locale e OID remoto atteso. Il developer riceve la domanda in Discord con il riferimento e un pulsante `Approva push`; l'approvazione è consumata dal gate immediatamente prima dell'effetto. Il core supporta `effect request --require-explicit-approval` per forzare questa domanda anche con autopilot attivo. Un booleano `push_authorized` nel piano non legherebbe il consenso al ref e all'OID effettivi al momento del push.

## Verifica finale degli handoff

Prima di considerare conclusa la correzione del workflow, rivedere tutti gli handoff della #12910, uno alla volta: revise-plan → piano validato, piano validato → recipe 04, preparazione worktree → implementazione, output host → checkpoint, checkpoint → eventuale approvazione push, approvazione → pubblicazione, pubblicazione → layer successivo. Per ciascuno fissare su file input, stato persistente, output, proprietario del passo successivo e comportamento su retry, scadenza e crash. Aggiungere un test di confine che eserciti il passaggio reale e verifichi che il successore riparta dal checkpoint senza ripetere gli effetti già compiuti. Eliminare le domande quando il valore è già registrato nel piano; per un effetto remoto che richiede consenso, porre una domanda esplicita sul target e sulla versione effettivi.

Il 2026-12-07 alle 18:07:21 UTC l'Assignee ha approvato `push_branch` con riferimento `6e3bc365ce730026c1c86c8f`. Il bridge ha registrato la conferma, ma non ha ripreso `publish_branch`; la richiesta è scaduta alle 18:09:04 UTC senza essere consumata. HEAD locale e ref remoto erano ancora invariati alle 18:31 UTC. È un difetto dell'handoff approvazione → esecuzione: l'approvazione deve attivare una ripresa verificata oppure mostrare un'azione esplicita e stabile prima della scadenza. La conferma scaduta non autorizza un push successivo; una nuova richiesta è stata emessa con riferimento `9cd605db8d4e16443a6700e6`.
