# #12910: scelta stacked che torna a single/review

## Riproduzione

L'analisi 02 della issue #12910 è `ready`, ma non esiste un checkpoint 03. Dopo la scelta `review` e una proposta di stack L1/L2, il supervisor ripropone `single` o `review` anche al nuovo avvio. Il transcript registra la prima domanda agli eventi 25–26, la scelta `review` agli eventi 39–40 e il ritorno alla stessa domanda agli eventi 45–46 e 59–60. Nessuno di questi passaggi registra la scomposizione.

## Causa e correzione

Il catalogo `specs-enabu` accettava `approved_mode=single` come unica scelta guidata Discord. Anche il testo della domanda del supervisor imponeva le sole opzioni `single` e `review`. La recipe 03 e il comando di breakdown ora accettano `approved_mode=stacked` insieme a `approved_layers` quando il click è legato alla issue, all'attempt e al digest correnti. Il comando verifica che i layer coprano esattamente i controller dell'analisi; se non coincidono si ferma senza ripiegare su `single`.

Per #12910 la nuova domanda deve mostrare:

| Layer della recipe | Controller |
| --- | --- |
| L0 | `Shop_CartCheckoutTabController`, `Shop_LoginController`, `Mulino_UserformController` nella registrazione checkout |
| L1, dipende da L0 | `Shop_PayChoiceController`, `Sitomulino_CartSummaryController`, `Sitomulino_ShopNotificationsController` |

`OrderResultController` non fa parte dell'analisi. I supporti non tracciati di #12909 sono una dipendenza, non file da attribuire a #12910. La precedente «scomposizione A», che includeva `OrderResult`, non costituisce approvazione della mappa corretta: va mostrata e confermata con una nuova domanda guidata.

## Invariante di regressione

Una scelta `stacked` verificata deve passare alla recipe 03 con la mappa completa e produrre due item ordinati L0/L1, senza aggiunte. Il test `test_issue_12910_stacked_breakdown_contract` in `specs-enabu/tests/test_conversation_catalog.py` verifica input e schema; il run reale descritto sotto verifica la registrazione nel worklog.

## Verifica reale del 2026-12-07

Il run supervisor `run-006` ha completato la recipe 03 locale. La sessione `issue-12910/attempt-01/03-breakdown-attempt-01` è `completed`, il breakdown e il piano canonico sono `stacked`, con L0/L1 e dipendenza L1→L0. Il controllo dei body ha trovato ciascuno dei sei controller una volta nel proprio layer e nessun `OrderResult`. Il report successivo è `manual-assessment-required` per le impostazioni e la validazione del piano; non ripropone `single/review`. Durante questo run è emerso il caso [items/layers](issue-12910-stacked-items-layers.md), corretto prima di completare la 03.
