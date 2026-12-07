# La richiesta operativa non arriva al supervisor

## Riproduzione

Nel thread Discord di #12910, dopo aver discusso uno stack, lo sviluppatore scrive: «avvia la scomposizione 03 per la issue #12910 con la scomposizione A». Il bridge classifica il messaggio come `action-proposed` e avvia il supervisor. La risposta torna alla domanda iniziale «un solo branch» o «rivedere la scomposizione». Nel transcript locale sono gli eventi 59–60 del 2026-12-06.

## Causa e correzione

Il ramo `action-proposed` di `ConversationService._discuss` chiamava `_supervise` senza `developer_instructions`. Il supervisor riceveva issue e profilo, ma perdeva il testo operativo. Ora il bridge passa `message.text` come `developer_instructions`; la skill del supervisor deve confrontarlo con l'analisi prima di proporre la 03.

## Invariante di regressione

Una richiesta operativa esplicita e riferita alla issue corrente deve arrivare invariata al supervisor. Una proposta per altra issue o proveniente da un non Assignee non deve avviarlo. Il test `test_service_never_runs_other_issue_or_non_assignee_proposal` copre entrambe le condizioni e include la frase «Avvia la scomposizione 03 ... stack L1/L2».

Una scelta guidata resta distinta dal testo libero: i test `test_guided_handoff_accepts_one_scoped_choice_and_rejects_stale_click` verificano risposta autenticata, scelta unica e rifiuto di click obsoleti.
