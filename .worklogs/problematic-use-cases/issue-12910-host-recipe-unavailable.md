# #12910: esito host mancante con WIP L0

## Osservazione

Nel `run-008` del 2026-12-07 il supervisor ha deciso la 04 stacked L0 con piano approvato, workspace isolato e base #12909. Il runner host ha completato `sync_existing_workspace_base` e `prepare_workspace`. Il supervisor ha terminato il turno mentre `implement_issue` era ancora attivo: in quel momento `native.stdout` era vuoto, `results.json` si fermava allo step precedente e non esisteva una sessione 04. Il comando ha poi concluso due commit e scritto il JSON nativo, ma `diagnostic.json` registra `output-delivery-failed` con `native_exit_code: 0` e `Broken pipe`. Nessuna pubblicazione remota risulta dai checkpoint.

## Difetto e protezione

Il report del catalogo continuava a rispondere `ready` per la stessa 04, benché la worktree isolata contenesse WIP. Un nuovo run avrebbe potuto ripetere l'implementazione su file già scritti. Il report ora verifica lo stato Git prima della prima 04 stacked e restituisce `manual-assessment-required` se trova modifiche non registrate. Il test `test_stacked_04_preserves_uncheckpointed_isolated_wip` verifica il blocco e la conservazione del file.

Il `run-008` è stato registrato come incompleto e rilasciato dopo aver verificato `active_work=null` e la fine del turno del supervisor. Questa prova non dimostrava che il comando figlio fosse terminato: l'output nativo è arrivato in seguito. Il recupero legge il JSON solo dopo il `native_exit_code: 0`, lo rivalida con lo schema, confronta branch, base, HEAD, commit e worktree, e salva ricevuta e stato sotto `attempt-01/04-host-output-recovery-run-008`. I 12 test Feature L0 passano. Il checkpoint locale `implement_issue` è stato registrato; la sessione 04 resta `active` in attesa del passo di pubblicazione.

## Recupero ancora necessario

Il core recupera ora automaticamente l'output nativo solo se il comando è terminato con codice zero, l'unico errore è `output-delivery-failed` e lo schema accetta l'artefatto. Il test copre recupero e rifiuto di timeout/output invalido. Occorre ancora rendere osservabile una recipe host lunga: una capability occupata dalla recipe non risponde ai comandi di registrazione e rilascio del supervisor. La pubblicazione del branch resta soggetta al gate remoto e alla relativa autorizzazione.
