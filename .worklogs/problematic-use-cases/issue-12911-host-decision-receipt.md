# #12911: decisione registrata ma recipe host rifiutata

## Osservazione

Nel `run-006` del 2026-12-07 il supervisor ha verificato piano, base #12909 e prerequisiti della 04. `decide` ha restituito `execute-recipe` e `record` ha scritto due eventi identici nel run. In entrambi i casi `ai-evo.recipe-execute` ha risposto `no recorded recipe decision is available`. Il report successivo indicava ancora la 04 come prossima recipe; non esiste una sessione 04 e il run è stato rilasciato senza effetti remoti.

Il broker conservava la decisione di `decide`, ma dopo `record` provava a verificare il file temporaneo passato con `--event`. Il messaggio generico non permette di stabilire quale controllo interno sia fallito nel run reale. La ricevuta JSON di `record`, prodotta dal registratore che ha appena scritto il worklog, è il dato da verificare per autorizzare il singolo avvio host.

## Correzione e controllo

Il broker confronta ora `receipt.event` con la decisione corrente, verifica schema, sequenza e timestamp, poi consuma l'autorizzazione al primo `ai-evo.recipe-execute`. Un evento diverso non autorizza la recipe. Gli errori distinguono decisione assente, ricevuta non corrispondente e contesto non abilitato. Il test `test_recorded_decision_is_the_only_recipe_executable_from_discord_turn` copre anche la rimozione del file temporaneo dopo `record`; `test_unrelated_record_receipt_cannot_authorize_recipe` verifica il rifiuto della ricevuta diversa.

Il caso [#12910: esito host mancante](issue-12910-host-recipe-unavailable.md) ha un sintomo vicino, ma avviene dopo l'avvio della recipe e riguarda l'output del comando figlio. Qui la recipe 04 non è mai partita.
