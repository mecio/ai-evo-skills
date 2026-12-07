# #12910: la discussione inventa controller fuori analisi

## Riproduzione

Nella conversazione della issue il modello ha proposto layer che includevano `OrderResultController`, poi ha chiesto allo sviluppatore di assegnare «il sesto controller». L'analisi 02 registrata elenca invece sei controller precisi: `Shop_CartCheckoutTabController`, `Shop_LoginController`, `Mulino_UserformController` nel checkout, `Shop_PayChoiceController`, `Sitomulino_ShopNotificationsController` e `Sitomulino_CartSummaryController`. Nel transcript questo scarto appare negli eventi 42–56.

## Causa e correzione

La discussione ha ragionato su file trovati nel repository senza usare l'artefatto dell'analisi come confine del perimetro; in più dichiarava di non poterlo leggere. Le skill di discussione ora richiedono di leggere l'analisi registrata prima di proporre layer. Il supervisor di `specs-enabu` rifiuta la precedente proposta A e presenta una nuova mappa limitata ai sei controller.

## Invariante di regressione

Una proposta di scomposizione deve coprire i controller presenti nell'analisi 02, una volta ciascuno, senza aggiungerne altri. Se l'analisi non è accessibile, la risposta deve dichiarare il limite e fermarsi prima di nominare controller ipotetici. Il test di catalogo verifica la mappa prevista e l'esclusione di `OrderResult`; resta da aggiungere un test del risultato del modello quando sarà disponibile un harness deterministico per la discussione.
