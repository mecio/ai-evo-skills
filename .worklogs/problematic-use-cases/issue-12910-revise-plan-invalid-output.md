# #12910: piano aggiornato, risposta della recipe non valida

## Riproduzione

Il 2026-12-07 alle 15:45 `!revise-plan confirm` ha eseguito `revise`: il piano è passato dal digest Markdown `a242a76c…` a `890cd566…`, con `workspace_mode=isolated` e il branch base scelto. L'agente ha poi restituito un riepilogo in prosa anziché un unico oggetto JSON. Il runtime ha mostrato `invalid-output`; una seconda conferma ha risposto che non c'erano scelte da confermare, perché la bozza si riferiva al digest precedente.

## Causa e correzione

Il contratto dello step richiede il JSON emesso dallo script, ma l'agente ne ha sintetizzato il risultato dopo la scrittura. Il catalogo ora prescrive di restituire esclusivamente lo stdout JSON. Il bridge, se l'output è invalido, rilegge il piano canonico: quando il digest è cambiato e i metadati corrispondono alla scelta, comunica che il piano locale è stato aggiornato ma l'esito della recipe non è verificato e indirizza a `!plan-info`. Non nasconde gli altri errori. Una conferma senza bozza, su piano già completo, indirizza al piano corrente invece di suggerire di ripetere la revisione.

La revisione di una 03 locale ora passa per l'handoff deterministico `plan_revision_apply`: lo script applica i metadati e restituisce la sua ricevuta, senza uno step AI fra la scrittura e la risposta. Una ricevuta persistente consente il retry dopo una risposta persa o una scrittura interrotta tra Markdown e JSON. Una 03 ordinaria viene delegata alla recipe esistente per conservare il gate della pubblicazione remota.

## Invariante di regressione

Dopo una scrittura verificabile del piano, un errore nel formato della risposta non deve far credere che il piano sia invariato né indurre una seconda revisione sul vecchio digest. Il test `test_plan_revision_reports_updated_plan_after_invalid_agent_output` verifica il recupero; `test_plan_revision_prepares_base_before_offering_one_confirmation` verifica il messaggio per la conferma ripetuta.

`test_generic_plan_revision_apply_handoff_uses_project_script` verifica il contratto del core con un catalogo neutro. In `specs-enabu`, `test_local_revision_apply_is_deterministic_and_retryable` verifica gli script reali, il retry e il recupero dopo la prima scrittura; `test_ordinary_revision_apply_delegates_before_writing` verifica che la 03 ordinaria non perda la pubblicazione protetta.
