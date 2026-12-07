# #12910: `items` approvati, `layers` richiesti dal piano

## Riproduzione

Nel run `run-006` del 2026-12-07, `breakdown_issue` ha prodotto un JSON valido con `mode: stacked` e due `items` L0/L1, come richiede lo schema di output. `record_breakdown` l'ha copiato in `issue-12910-breakdown.json`. Lo step successivo `record_plan` è fallito con `breakdown source does not match the approved 03 output`, perché cercava `layers` nel file persistito. La sessione 03 era ancora attiva, senza piano canonico.

## Causa e correzione

Il formato di proposta del comando usa `items`; gli script a valle usano `layers` con `sequence`. `canonicalize_breakdown` non convertiva il caso stacked. Ora il recorder trasforma gli item ordinati in layer con sequenze 0 e 1, preserva i body e le dipendenze e rifiuta mappe incoerenti. La registrazione è stata ripetuta nella stessa sessione con una nuova ricevuta e `record_plan` ha creato `implementation-plan.md` e `.json`.

## Invariante di regressione

Un output stacked valido della 03 con `items` L0/L1 deve persistere come `layers` con sequenze 0/1 e alimentare il piano canonico senza cambiare perimetro. Il test `test_stacked_items_record_as_layers_and_feed_canonical_plan` esegue recorder e generatore del piano su un worklog temporaneo. Nel run reale il report successivo è passato a `manual-assessment-required`, senza tornare a `single/review`.

È emerso anche un difetto nell'esecutore delegato di `enabu-cmd-save-worklog-output`: il checkpoint è stato scritto con l'output corretto, ma il messaggio finale dell'agente era una frase invece dell'output integrale. Il coordinator ha usato il valore verificato nel checkpoint, identico byte per byte all'output originale. Questo comportamento resta da presidiare con un test dell'esecutore delegato; i test attuali coprono solo la persistenza del checkpoint.
