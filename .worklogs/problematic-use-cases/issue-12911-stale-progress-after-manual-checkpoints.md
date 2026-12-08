# #12911: progressbar ferma alla 04 dopo la draft PR

## Osservazione

Dopo il completamento dei checkpoint 04, 05, 07 e 08 e la creazione della draft PR #12956, `!progressbar` mostrava 2/6 (37%), con la stazione 04 al 15%. Dopo la correzione della barra, `!overview` mostrava ancora «in pausa (run-007)» accanto al 100%. Il report canonico indicava invece `workflow-completed`. Il run-007 era stato rilasciato prima della ripresa manuale; il suo ultimo evento decideva la 04 e `activity/current.json` conservava l'avvio di `implement_issue`.

## Causa e correzione

Il renderer usava l'ultima decisione del run come limite superiore anche quando era più vecchia dei checkpoint completati. Ora confronta il timestamp della decisione con `session.updated_at` dei checkpoint completati dalla stessa stazione in avanti. Se un checkpoint è più recente, la decisione storica non tronca la barra; l'activity vecchia non viene quindi usata come avanzamento corrente. Una decisione successiva ai checkpoint continua a indicare una correzione in corso.

`!overview` leggeva separatamente soltanto lo stato del supervisor. Ora, per il profilo draft PR, distingue «workflow completato (run rilasciato)» da «run completato» quando la progressione è al 100% e una ricevuta canonica 08 `submitted`, con PR draft verificate, è successiva al rilascio. Non cambia lo stato registrato del run.

## Invariante di regressione

`test_station_progress_ignores_released_decision_superseded_by_checkpoints` in `tests/test_conversation_core.py` verifica entrambi gli ordini temporali: dopo checkpoint più recenti la barra è 6/6 con 08 completata; dopo una nuova decisione sulla 04 torna a mostrare la stazione corrente. Il controllo sui dati reali della #12911 restituisce 6/6 (100%).

`test_overview_shows_submitted_workflow_after_released_run` in `tests/test_project_conversation.py` verifica la ricevuta 08 e che un rilascio più recente non venga mascherato. Sui dati reali `!overview` calcola «workflow completato (run-007 rilasciato) · 100%».

Il caso [#12910: stato finale coperto da una vecchia pausa](issue-12910-completed-status-progress.md) riguarda un run supervisor completato; qui il run è rilasciato e il worklog è avanzato successivamente.
