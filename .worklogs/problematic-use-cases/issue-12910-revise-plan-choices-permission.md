# #12910: recipe di revisione fermata dal permesso di `choices`

## Riproduzione

Dopo la conferma di `!revise-plan`, lo step `revise_plan` della recipe ha richiesto il comando Bash `enabu-revise-github-issue-implementation-plan choices --issue 12910`. Il runner Claude in modalità `dontAsk` l'ha negato. Il piano è rimasto invariato.

## Causa e correzione

La capability `enabu.issue-implementation-plan-revise` concede soltanto l'operazione `revise`, ma le istruzioni della recipe e del comando chiedevano allo step AI di eseguire prima `choices`. Il bridge aveva già letto le scelte e verificato il piano prima della conferma. Le istruzioni dello step ora richiedono di usare direttamente `revise` con gli input confermati.

## Invariante di regressione

Lo step AI della recipe non deve invocare un'operazione diversa da quella concessa dalla propria capability. Il test `test_plan_revision_recipe_uses_only_granted_revise_operation` confronta command, recipe e capability e impedisce il ritorno dell'istruzione `choices --issue` nello step.
