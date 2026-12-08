# #12910: stato finale superato da una vecchia pausa

## Riproduzione

Dopo il run-018 `completed-draft-prs` con stack GitHub #12955, `!status` mostrava ancora la notifica `handoff-required` della recipe 08 e suggeriva di ispezionare un passaggio senza esito. `!progressbar` segnava 100% ma non indicava né il run finale né lo stack GitHub.

## Causa e correzione

La risposta di stato dava precedenza alla notifica conversazionale salvata e all'ultimo evento activity, senza consultare il riepilogo finale del run corrente. Ora legge il `final-summary.json` solo quando state, assignment e run concordano su un completamento senza requisiti o decisioni aperte. In quel caso non presenta la vecchia domanda né suggerimenti di ripresa e mostra run, esito e stack verificato. La progressbar aggiunge gli stessi riferimenti alla rappresentazione per stazioni.

## Invariante di regressione

Un run terminale verificato prevale sulle domande e sulle activity storiche. Il test `test_completed_stack_run_supersedes_stale_status_question_and_progress_hint` in `tests/test_completed_supervisor_display.py` verifica la notifica salvata, l'assenza del suggerimento di ripresa e la presenza di run e stack in entrambi gli output. Il test storico `test_newer_supervisor_pause_supersedes_guided_breakdown_question` resta valido per le pause non terminali.
