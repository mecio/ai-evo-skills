# Contratto della revisione del piano

`!revise-plan` separa la decisione dello sviluppatore dall'applicazione dei metadati. Il core risolve tutti gli handoff dalla configurazione del progetto; non conosce nomi di script o recipe del catalogo.

| Passo | Titolare | Input | Effetto | Esito |
| --- | --- | --- | --- | --- |
| Scelte | Progetto (`plan_revision_choices`) | Issue | Nessuno | Valori ammessi |
| Selezione base | Progetto (`plan_revision_base`, se configurato) | Issue, digest, branch esplicito | Dichiarazione verificata della base | `ready` con branch/OID oppure `clarification-required` |
| Preflight | Progetto (`plan_revision_preflight`, se configurato) | Issue, digest, scelta | Nessuno | `ready` oppure `clarification-required` |
| Conferma locale | Progetto (`plan_revision_apply`, se configurato) | Issue, digest atteso, scelte | Piano canonico | `applied` con ricevuta, `clarification-required` o `delegate` |
| Pubblicazione ordinaria | Recipe mappata dal progetto (`plan_revision`) | Ricevuta e gate remoto | Eventuale pubblicazione | Esito della recipe |

Il core propone «Conferma revisione» solo dopo aver verificato i valori richiesti e il preflight. Una conferma invoca `plan_revision_apply` se esiste. `applied` contiene `receipt` con issue, digest precedente, nuovi digest Markdown/JSON e metadati; il core confronta la ricevuta con il report canonico prima di comunicare il successo e chiudere la bozza. `clarification-required` conserva la bozza. `delegate` non applica modifiche e lascia la recipe mappata gestire i passaggi successivi. Se l'handoff manca, resta il percorso recipe precedente.

Il protocollo 1 invoca `apply --issue N --expected-sha256 HASH` seguito dai soli campi selezionati (`--context`, `--execution-mode`, `--workspace-mode`, `--base-branch`). L'output è un unico oggetto JSON con `issue` e una delle seguenti forme:

```json
{"issue":42,"status":"applied","receipt":{"issue":42,"previous_sha256":"<64 hex>","markdown_sha256":"<64 hex>","plan_json_sha256":"<64 hex>","metadata":{"workspace_mode":"isolated","base_branch":"main"}}}
```

`delegate` restituisce `{"issue":42,"status":"delegate"}` senza scrivere. `clarification-required` restituisce `issue`, `status`, `reason` e `response` non vuoti. Output malformati e digest diversi dal report sono errori; non autorizzano una seconda scrittura implicita.

Lo script di applicazione deve essere idempotente per gli stessi input: dopo una scrittura completata, un retry con il digest precedente restituisce la stessa revisione senza una seconda modifica. Un digest cambiato per motivi diversi interrompe l'operazione. Se la risposta dello script fallisce dopo la scrittura, il core rilegge il report canonico e segnala uno stato locale aggiornato ma non verificato, indirizzando a `!plan-info`; non dichiara completata una pubblicazione remota.

La prova del core usa un catalogo neutro temporaneo e attraversa il comando fino a uno script reale di test. Le prove del progetto usano i suoi script e un repository temporaneo. I casi precedenti di `.worklogs/problematic-use-cases/` restano controlli mirati del percorso.
