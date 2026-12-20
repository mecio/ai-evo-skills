# Casi d'uso problematici

Questo registro conserva i percorsi che hanno prodotto risposte ripetute o decisioni errate nel bridge conversazionale. Prima di cambiare routing, handoff o cataloghi, controllare il caso pertinente e mantenere il suo controllo di regressione.

| Caso | Sintomo | Controllo automatico |
| --- | --- | --- |
| [Domanda aperta della recipe 01 senza risposta](recipe-01-open-answer.md) | La pausa `user-decision-required` appare come risultato e non riprende la stessa recipe | `test_conversation_refine.py`, `test_refinement_answer.py` e workflow 01 offline |
| [Push della correzione 04 in pausa](issue-12986-correction-push-pause.md) | Il gate chiede consenso, ma il supervisor suggerisce un'indagine e non riprende il journal dopo approvazione | `test_supervisor_effect_pause_presents_exact_pending_gate_without_oracle_fallback`, `test_correction_effect_recovery.py` |
| [Codici esito generici non specifici](generic-outcome-fallback.md) | Un `blocked` generico appare già mappato e impedisce di proporre una causa verificata | `test_outcome_resolution_cache.py` e `test_outcome_resolution_contracts.py` |
| [Metadati conversazione fuori contratto](issue-12986-conversation-input-contract.md) | Run rifiutato per `response_language` non dichiarato | Test mirati presentation/host/runner indicati nel caso |
| [Richiesta operativa persa](conversation-request-lost.md) | Il supervisor riparte dalla domanda iniziale dopo una richiesta esplicita | `test_service_never_runs_other_issue_or_non_assignee_proposal` in `tests/test_conversation_core.py` |
| [Scelta stacked non eseguibile](issue-12910-stacked-breakdown.md) | La 03 offre solo `single` o `review` e non registra lo stack | `test_issue_12910_stacked_breakdown_contract` in `specs-enabu/tests/test_conversation_catalog.py` |
| [Perimetro inventato nella discussione](issue-12910-scope-drift.md) | Compare `OrderResult` benché assente dall'analisi 02 | Lo stesso test di catalogo verifica la mappa; serve ancora una prova end-to-end della risposta del modello |
| [Breakdown stacked non consumabile dal piano](issue-12910-stacked-items-layers.md) | La 03 registra `items`, poi `record_plan` richiede `layers` | `test_stacked_items_record_as_layers_and_feed_canonical_plan` in `specs-enabu/tests/test_issue_implementation_plan_publication.py` |
| [PR non collegate come stack GitHub](issue-12910-prs-not-linked-as-github-stack.md) | La 08 crea PR con basi concatenate senza registrare la risorsa stack remota | `test_two_draft_prs_require_verified_github_stack_resource` e `test_stack_link_uses_one_gate_and_verifies_remote_order` in `specs-enabu/tests/` |
| [Stato finale coperto da una vecchia pausa](issue-12910-completed-status-progress.md) | `!status` ripete l'handoff della 08 dopo run-018; `!progressbar` non mostra lo stack verificato | `test_completed_stack_run_supersedes_stale_status_question_and_progress_hint` in `tests/test_completed_supervisor_display.py` |
| [Domanda vecchia nello status](issue-12910-stale-status-question.md) | `!status` ripropone `single/review` dopo che la 03 ha registrato lo stack | `test_newer_supervisor_pause_supersedes_guided_breakdown_question` in `tests/test_conversation_core.py` |
| [Conferma revisione prematura](issue-12910-revise-plan-base-confirmation.md) | La prima conferma si ferma perché il branch base non è ancora registrato | `test_plan_revision_prepares_base_before_offering_one_confirmation` in `tests/test_conversation_core.py` e `test_prepare_base_records_verified_selection_before_plan_confirmation` in `specs-enabu/tests/test_issue_implementation_plan_publication.py` |
| [Recipe di revisione senza permesso per choices](issue-12910-revise-plan-choices-permission.md) | La conferma si ferma dopo aver tentato `choices`, mentre la capability consente solo `revise` | `test_plan_revision_recipe_uses_only_granted_revise_operation` in `specs-enabu/tests/test_conversation_catalog.py` |
| [Piano aggiornato ma risposta non valida](issue-12910-revise-plan-invalid-output.md) | `revise` modifica il piano, poi la risposta in prosa causa `invalid-output` e una conferma successiva trova la bozza superata | `test_generic_plan_revision_apply_handoff_uses_project_script` nel core e `test_local_revision_apply_is_deterministic_and_retryable` in `specs-enabu`; restano i test del recupero precedente |
| [Rischi di piano contraddetti dalle fonti](issue-12910-plan-source-conflicts.md) | La 02 attribuisce a #12909 codice non committato e tratta l'`@author` come decisione aperta; 03 e piano propagano le frasi | `test_content_preflight_blocks_approval_buttons_and_explicit_digest` e `test_content_preflight_checks_both_digests_and_project_response` nel core; verifica fattuale e correzione nei test di `specs-enabu` |
| [Modalità suggerita prima della scelta](issue-12910-run-mode-suggestion.md) | Dopo l'approvazione il testo propone `supervised-local`, ma il pulsante apre il menu `!run` | `test_approval_receipt_offers_run_and_plan_info` in `tests/test_conversation_plan_revision.py` |
| [Output nativo invalido e ripresa del run](issue-12986-invalid-native-output-masked.md) | La violazione dello schema è mascherata; `!resume` scambia la 04 rilasciata per una preparazione fallita | `test_invalid_output_reports_original_schema_violation_without_delivery_recovery` e `test_resume_uses_project_verified_recovery_for_released_native_output`, `test_finished_recovery_without_checkpoint_interrupts_only_matching_turn`, and `test_typed_input_required_is_waiting_not_completed` |
| [Esito host mancante con WIP L0](issue-12910-host-recipe-unavailable.md) | `implement_issue` conclude dopo la fine del turno e il JSON nativo non raggiunge il runner (`Broken pipe`) | `test_stacked_04_preserves_uncheckpointed_isolated_wip` nel catalogo blocca la ripetizione; `test_recovers_completed_native_output_after_broken_delivery_only` e `test_host_recovers_valid_native_output_when_only_delivery_failed` nel core recuperano soltanto output validi |
| [Decisione registrata ma recipe host rifiutata](issue-12911-host-decision-receipt.md) | `run-006` registra `execute-recipe`, ma `ai-evo.recipe-execute` non riconosce la decisione e la 04 non parte | `test_recorded_decision_is_the_only_recipe_executable_from_discord_turn` e `test_unrelated_record_receipt_cannot_authorize_recipe` verificano la ricevuta e il consumo singolo nel broker |
| [Base della dipendenza segnalata come trunk errato](issue-12911-declared-base-trunk-warning.md) | Il report della #12911 segnala #12909 come trunk errato, anche se è la base approvata dello stack | `test_external_parent_flows_from_review_to_draft_submit` e `test_php83_uses_its_configured_trunk_even_when_master_exists` in `specs-enabu/tests/test_report_github_issue_workflow.py` |
| [Progresso e overview storici dopo la draft PR](issue-12911-stale-progress-after-manual-checkpoints.md) | Il run-007 rilasciato conserva una decisione sulla 04 precedente ai checkpoint 04–08; `!progressbar` mostra 2/6 e `!overview` indica «in pausa» al 100% | `test_station_progress_ignores_released_decision_superseded_by_checkpoints` e `test_overview_shows_submitted_workflow_after_released_run` nel core |
| [ACME external input contracts](acme-external-input-contracts.md) | External recipe schemas are rejected by the old helper; fixed zero-argument capabilities cannot execute | `test_external_contracts_and_direct_planning` and `test_no_argument_capability_executes_only_without_arguments_or_stdin` |
| [Supervisor loop replay](supervisor-loop-replay.md) | A restart repeats a recipe or turns daily-report failure into workflow failure | `tests/test_supervisor_runtime.py` |

I test di contratto verificano routing, input e schema. Il run reale `run-006` ha verificato il completamento della 03 per #12910; i test non garantiscono da soli che un modello produca sempre la risposta corretta in futuri run.

Comandi mirati:

```bash
cd /home/devel/Documenti/git/repo/torostudio/ai-evo-skills
PYTHONPATH=tests:tooling/src .venv/bin/python -m unittest test_conversation_core.ConversationCoreTest.test_service_never_runs_other_issue_or_non_assignee_proposal test_conversation_core.ConversationCoreTest.test_guided_handoff_accepts_one_scoped_choice_and_rejects_stale_click
PYTHONPATH=tests:tooling/src .venv/bin/python -m unittest test_conversation_core.ConversationCoreTest.test_generic_plan_revision_apply_handoff_uses_project_script test_conversation_core.ConversationCoreTest.test_plan_revision_reports_updated_plan_after_invalid_agent_output

cd /home/devel/Documenti/git/repo/evolvendo/specs-enabu
python3 -m unittest tests.test_conversation_catalog.ConversationCatalogTest.test_issue_12910_stacked_breakdown_contract tests.test_issue_implementation_plan_publication.ImplementationPlanPublicationTest.test_stacked_items_record_as_layers_and_feed_canonical_plan
python3 -m unittest tests.test_issue_implementation_plan_publication.ImplementationPlanPublicationTest.test_local_revision_apply_is_deterministic_and_retryable tests.test_issue_implementation_plan_publication.ImplementationPlanPublicationTest.test_ordinary_revision_apply_delegates_before_writing
```

- [Native remote-effect confirmation](issue-13016-native-remote-confirmation.md):
  a Claude publication required switching to conversation CLI; native MCP now
  transports the real pending gate (`test_native_remote_confirmation`).

- [Local recipe journal resume](issue-12986-local-recipe-journal-resume.md):
  completed breakdown followed by an obsolete recorder input schema; recover only
  the exact verified prefix, with real Discord/catalog scenario `resume-local-breakdown`.

- [Issue toolbar over Discord limit](issue-toolbar-button-limit.md): adding sync-base made the issue toolbar 27 buttons; `test_issue_toolbar_categories_fit_discord` checks category delivery.

- [Opaque supervisor stop](issue-12986-opaque-supervisor-stop.md): the `finding is not grounded` stop lacked an explanation; `test_investigate_error_reads_notice_and_never_starts_work` covers read-only diagnosis.
