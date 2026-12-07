# #12910: domanda superata ancora visibile in `!status`

## Riproduzione

Il 2026-12-07 la recipe 03 ha completato la scomposizione stacked L0/L1 alle 08:52 UTC. Il run `run-006` ha poi registrato alle 08:53 UTC `manual-assessment-required`: occorre completare modalità workspace e branch base del piano. Alle 11:09 locali `!status` mostrava ancora la domanda `single/review` del 2026-12-06, con pulsanti attivi.

## Causa e correzione

`conversations/supervisor-notice.json` conservava `waiting: true` dalla vecchia pausa. Il bridge dava precedenza alla notifica salvata senza confrontarla con l'ultimo evento del supervisore. Il lettore riconosceva inoltre solo il vecchio formato `type`/`report`, mentre il run reale contiene `event_type` e i campi del report direttamente in `event`. La lettura dello status e delle scelte guidate ora ignora la notifica se una pausa verificata più recente la supera. Il file storico resta leggibile per la diagnostica; la vecchia scelta non è più azionabile.

## Invariante di regressione

Quando l'ultimo evento di pausa del supervisore è successivo alla domanda salvata, `!status` mostra la pausa corrente e non i pulsanti della domanda superata; un click sul vecchio pulsante viene rifiutato. Il test mirato è `test_newer_supervisor_pause_supersedes_guided_breakdown_question`.

Per `plan-settings-required`, `!status` mostra i pulsanti `Piano` (`!plan-info`) e `Completa piano` (`!revise-plan`) all'Assignee nel canale titolare, senza ripiegare sui pulsanti di scelta dell'IA. Per i nuovi handoff il supervisore può dichiarare `next_actions: ["plan_info", "revise_plan"]` nello schema: il bridge accetta solo identificatori di comandi ammessi, senza trasformare il testo libero in azioni. Lo verificano `test_supervisor_next_actions_render_and_survive_status` e il test di contratto del catalogo `test_issue_12910_stacked_breakdown_contract`.

Il core fornisce i template compilabili `next_actions.json.tpl`, `decision_request.json.tpl` e `clarification_request.json.tpl` solo quando lo schema del comando ammette quei campi. Il catalogo `specs-enabu` decide quando usare l'azione o una decisione sulla base del report corrente; i valori operativi devono sempre venire dal run corrente. Il test `test_core_discord_response_templates_follow_contract_fields` verifica selezione e struttura dei template.

## Verifica reale del 2026-12-07

Dopo il riavvio del bridge Discord, il comando locale `work conversations cli --issue 12910 --text /status` non mostra più `single/review` e riporta la pausa `plan-settings-required` con `/plan-info` e `/revise-plan`. Il bridge risulta `running`. La consegna di un nuovo `!status` nel thread Discord non è stata osservata direttamente da questa sessione.
