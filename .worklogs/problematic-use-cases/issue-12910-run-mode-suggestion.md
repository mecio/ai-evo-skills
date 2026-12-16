# #12910: modalità di implementazione suggerita prima della scelta

Dopo l'approvazione del piano, il bridge leggeva `supervised-local` dall'ultima pausa del supervisor e lo mostrava come prossimo comando. Il pulsante «Avvia implementazione» inviava invece `!run`, che apre il menu Locale / Solo branch / PR draft. Il testo faceva sembrare già scelta una modalità che il developer non aveva ancora selezionato per la 04.

La ricevuta di approvazione ora invita a scegliere la modalità con `!run`; il pulsante è «Scegli modalità». Il test simula una pausa precedente `supervised-local` e verifica che la ricevuta non la promuova a scelta corrente. La modalità resta esplicita nella successiva selezione del menu.


## #12986: menu bloccato prima della scelta

Il gate del piano precedeva il ramo senza argomenti e impediva a `!run` di mostrare
le modalità. Ora il menu precede i controlli di esecuzione; un profilo esplicito
mantiene il gate. Inoltre `analysis-only` non viene più trattato come un piano
canonico da completare prima della 04: deve poter arrivare alla 03.
Regressioni: `test_discord_buttons_show_values_and_confirm_selected_branch` e
scenario catalogo `run-navigation`, con recorder/report/gate reali e rete vietata.
