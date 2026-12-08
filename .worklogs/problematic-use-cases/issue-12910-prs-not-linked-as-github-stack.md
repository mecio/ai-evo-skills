# #12910: PR concatenate ma non collegate come stack GitHub

## Riproduzione

La recipe 08 ha creato le PR draft #12953 (L0) e #12954 (L1) con i branch base corretti. `gh stack view` mostrava la catena locale, ma `GET /repos/mulino/enabu/stacks` non conteneva nessuna delle due PR. Il supervisor ha comunque registrato `completed-draft-prs` nel run-017.

## Causa e correzione

Il submit usava `gh pr create` per ogni layer e verificava soltanto le PR singole. Non chiamava `gh stack link` e il riepilogo interpretava `draft-prs` più le basi come prova dello stack remoto. Ora la recipe 08 richiede un effetto separato `pr_stack_link`, usa `gh stack link` sui numeri delle PR esistenti nell'ordine L0→L1 e rilegge la risorsa stack GitHub. Il supervisor richiede `github-stack-linked` per più PR.

Lo sviluppatore ha autorizzato il recupero del caso reale. `gh stack link --base <branch #12909> 12953 12954` ha creato lo stack GitHub #12955; l'API ha confermato ordine, basi, OID e stato draft invariati.

## Invariante di regressione

Due PR draft con basi concatenate non bastano per `completed-draft-prs`: serve che GitHub esponga una risorsa stack con le stesse PR in ordine. Il test `test_two_draft_prs_require_verified_github_stack_resource` controlla la distinzione; `test_stack_link_uses_one_gate_and_verifies_remote_order` controlla il link con gate e verifica finale.
