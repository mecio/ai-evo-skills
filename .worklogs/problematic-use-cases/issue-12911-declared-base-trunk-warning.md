# #12911: la base della dipendenza segnalata come trunk errato

## Osservazione

Dopo la draft PR #12956, il report della #12911 era `workflow-completed` ma ripeteva l'avviso «Stack dichiara il trunk #12909, diverso dal trunk configurato feature/php8-migration». Il piano approvato e `issue-base.json` indicavano #12909 come base verificata della issue `single`; lo stack locale e la PR usavano quel branch. L'avviso era quindi un falso positivo, senza effetti sulla pubblicazione.

## Causa e correzione

`stack_trunk_warnings` confrontava sempre `gh-stack.trunk` con il trunk generale del contesto, ignorando la base della dipendenza. Il report usa ora la `base_branch` di `issue-base.json` quando `declared_base` la verifica; in assenza di una dichiarazione valida continua a usare il trunk configurato. La verifica della base nei passaggi di implementazione e review rimane invariata.

## Invariante di regressione

- Una issue con dipendenza verificata e `gh-stack.trunk` uguale alla sua base non riceve l'avviso durante review e submit.
- Uno stack con base diversa dalla base dichiarata continua a ricevere l'avviso.
- Senza una base dichiarata valida, un trunk dello stack diverso dal trunk configurato continua a ricevere l'avviso.

I controlli sono `test_external_parent_flows_from_review_to_draft_submit` e `test_php83_uses_its_configured_trunk_even_when_master_exists` in `specs-enabu/tests/test_report_github_issue_workflow.py`. Il report reale della #12911 è stato riletto dopo la correzione: `workflow-completed`, senza warnings.
