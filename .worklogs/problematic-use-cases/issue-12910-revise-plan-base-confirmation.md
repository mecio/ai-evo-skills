# #12910: conferma revisione prematura

## Riproduzione

Il 2026-12-07 lo sviluppatore ha scelto `workspace_mode=isolated` e il branch base per il piano della #12910. Il bridge ha mostrato «Conferma revisione», ma il primo clic ha soltanto restituito una pausa: `issue-base.json` non esisteva ancora. Il piano è rimasto in bozza e veniva richiesta una seconda conferma.

## Causa e correzione

Il bridge registrava le scelte in bozza e mostrava il pulsante prima di eseguire il preflight del progetto. La verifica della base avveniva soltanto dopo il clic di conferma. La selezione del branch ora usa l'handoff `plan_revision_base` del progetto per verificare branch, dipendenza e OID locale e remoto e registrare `issue-base.json`. Il preflight governa la comparsa del pulsante; se la registrazione fallisce, il bridge mostra il motivo e lascia il piano in bozza. La conferma aggiorna il piano canonico una volta sola.

## Invariante di regressione

Il pulsante «Conferma revisione» compare solo quando tutti i metadati richiesti sono definiti e il preflight della base è pronto. Il primo clic di conferma avvia la recipe di revisione e svuota la bozza dopo un esito utile; un branch non registrabile non offre il pulsante. I test sono `test_plan_revision_prepares_base_before_offering_one_confirmation` nel core e `test_prepare_base_records_verified_selection_before_plan_confirmation` in `specs-enabu`.

## Regression observed on #12986

The helper returned a concrete `reason` for mismatched local/published base OIDs,
but the core displayed only the generic `response`. The blocked reply now shows
both and offers Review base / Plan, never Confirm revision. The existing focused
core test asserts the reason, draft preservation, rejection of a manual confirm,
and availability of confirmation only after a new successful check. Catalog
scenario `base-revision` exercises actual prepare/record scripts and Git with a
local bare remote: mismatch blocks, controlled fixture fast-forward allows a
fresh selection, and canonical plan bytes remain unchanged in both cases.

A blocked base can now offer `!sync-base`, without requiring a terminal on the
coordinator. This must not approve or replace the plan/base receipt. Core tests
cover owner/Assignee/active-work rejection and adapter routing; catalog scenario
`sync-base` exercises actual fast-forward, WIP preservation, locks, stale plans,
Git conflicts/divergence and replay with local bare remotes only.
