# #12910: esito host mancante con WIP L0

## Osservazione

Nel `run-008` del 2026-12-07 il supervisor ha deciso la 04 stacked L0 con piano approvato, workspace isolato e base #12909. Il runner host ha completato `sync_existing_workspace_base` e `prepare_workspace`. Lo step `implement_issue` ha creato file nella worktree L0, ma i suoi `native.stdout` e `native.stderr` sono vuoti, `results.json` si ferma allo step precedente e non esiste una sessione 04. Il turno nativo è terminato; il canale capability non ha registrato l'esito né rilasciato l'assegnazione. Nessuna pubblicazione remota risulta dai checkpoint.

## Difetto e protezione

Il report del catalogo continuava a rispondere `ready` per la stessa 04, benché la worktree isolata contenesse WIP. Un nuovo run avrebbe potuto ripetere l'implementazione su file già scritti. Il report ora verifica lo stato Git prima della prima 04 stacked e restituisce `manual-assessment-required` se trova modifiche non registrate. Il test `test_stacked_04_preserves_uncheckpointed_isolated_wip` verifica il blocco e la conservazione del file.

Il `run-008` è stato registrato come incompleto e rilasciato dopo aver verificato `active_work=null` e la fine del turno nativo. Il WIP resta nella worktree isolata; non va cancellato o sovrascritto.

## Recupero ancora necessario

Serve un percorso deterministico che attesti file, stato Git, base, layer e assegnazione prima di continuare `implement_issue` o adottare il WIP, poi produca un checkpoint 04 coerente. Il blocco impedisce la regressione immediata, ma non costituisce da solo la ripresa. Anche l'esecuzione host lunga va resa osservabile: una capability occupata dalla recipe non risponde ai comandi di registrazione e rilascio del supervisor.
