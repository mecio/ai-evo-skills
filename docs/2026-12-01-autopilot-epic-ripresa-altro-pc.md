# Riprendere l'autopilot epic da un altro PC

Data dello stato: 2026-12-01. Questa nota riguarda il lavoro congiunto tra il core `ai-evo-skills` e il catalogo
Enabu `specs-enabu`. Il percorso applicativo usato su questo PC ha `.ai-evo` collegato al core e `.ai-evo-prj`
collegato a `specs-enabu`; sull'altro PC usare i percorsi effettivi delle proprie checkout.

## Stato da trasferire

- **Core:** i guard `issue_label`, `issue_create_child`, `issue_link_child`, le operazioni PR e il comando
  `work autopilot derive-child` sono stati preparati in questa worktree. Controllare `git log` e `git status`
  per distinguere i commit trasferibili da eventuali modifiche ancora locali. Il grant
  derivato è legato a una ricevuta di link completata, alle relazioni reciproche e alla decisione corrente del
  padre. Revoca o nuova decisione del padre invalidano la figlia. Nella stessa worktree sono presenti anche
  modifiche concorrenti per la pulizia delle decisioni `issue-pending`; leggere
  [il relativo handoff](2026-12-01-autopilot-pending-ripresa.md) prima di separare o committare i diff.
- **Catalogo:** gli ultimi commit osservati sono `ea3d2ed`, `bf66d04` e `7afc2eb`. Il catalogo ha i guard della
  03 remota e una proposta per continuare sulle figlie. Al momento di questa nota manca ancora una verifica
  finale del coordinamento delle figlie fino alle PR draft. Controllare nuovamente `git status` e gli ultimi
  commit: l'altra IA potrebbe aver proseguito dopo questa fotografia.
- **Scambio fra agenti:** la cartella `specs-enabu/.ai-agent-exchange/2026-12-01-autopilot-completo/` è
  **ignorata da Git** (`/.ai-agent-exchange/*/`). Copiarla separatamente sull'altro PC o conservare almeno
  `020-codex-contratto-unico-figlie-epic.md` e ogni risposta successiva. La 020 è il contratto cumulativo da
  far leggere all'IA del catalogo; i messaggi precedenti sono storico.
- **Worklog:** `.ai-evo-work` contiene stato runtime e configurazione privata. Se si riprende una issue reale,
  sincronizzare il proprio worklog privato con il metodo previsto per quel progetto. I test offline usano
  fixture temporanee e non richiedono il worklog reale. Non mettere segreti in core, catalogo o scambio.

## Prima di lasciare questo PC

1. Nel core e nel catalogo controllare `git status --short` e `git diff --check`. Nel core controllare anche
   `git diff --cached --stat` e `git diff --stat` per distinguere modifiche staged e non staged.
2. Rendere trasferibili **tutti** i cambi core necessari: creare commit dopo aver rivisto i diff, oppure
   trasferire sia il diff non staged sia quello staged e gli eventuali file non tracciati. Un semplice `git pull`
   sull'altro PC non porta modifiche locali. Non fare `git reset`, `git clean` o uno stash indiscriminato prima
   di distinguere il lavoro epic dalle modifiche pending concorrenti.
3. Verificare che gli ultimi lavori del catalogo siano in commit trasferibili. Copiare a parte la directory di
   scambio ignorata da Git. Se si deve riprendere una issue reale, trasferire anche `.ai-evo-work` con il canale
   privato previsto per quello stato.

## Preparare l'altro PC

Nella checkout applicativa, collegare `.ai-evo` al clone del core e `.ai-evo-prj` al clone del catalogo; verificare
che `.ai-evo-work` punti al worklog corretto. Non assumere i percorsi assoluti di questo PC. Dopo aver ricevuto
commit o patch e averli applicati, eseguire dalla root applicativa:

```bash
readlink -f .ai-evo
readlink -f .ai-evo-prj
git -C .ai-evo status --short
git -C .ai-evo-prj status --short
.ai-evo/bin/ai-evo-skills core install
.ai-evo/bin/ai-evo-skills workspace setup
.ai-evo/bin/ai-evo-skills catalog validate
```

`core install` ricostruisce la virtualenv dal lock. `workspace setup` segnala i valori locali mancanti senza
inventare credenziali; seguire le sue istruzioni prima di usare integrazioni reali. Lo scambio fra agenti può
essere copiato nella stessa cartella nascosta del clone `specs-enabu`; non viene recuperato dal checkout Git.

## Verifiche e ripresa del lavoro

Nel core, con la virtualenv installata, i test mirati sullo stato osservato qui hanno dato **49 test OK**:

```bash
cd /percorso/ai-evo-skills
env PATH="$PWD/.venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 \
  PYTHONPATH=tooling/src:tests .venv/bin/python -m unittest -q test_autopilot test_conversation_core
git diff --check
```

Nel catalogo, i **73 test epic** erano passati con il core reale prima delle modifiche successive a resolver e
archivio. Rieseguirli sullo stato trasferito; aggiungere i nuovi test del coordinamento delle figlie quando
l'altra IA li consegna:

```bash
cd /percorso/specs-enabu
AI_EVO_ENGINE=/percorso/ai-evo-skills \
PATH="/percorso/ai-evo-skills/.venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 \
PYTHONPATH="$PWD:/percorso/ai-evo-skills/tooling/src" \
/percorso/ai-evo-skills/.venv/bin/python -m unittest -q \
  tests.test_gated_epic_effect_real_core tests.test_autopilot_next_real_core \
  tests.test_github_issue_supervisor tests.test_recipe_catalog \
  tests.test_autopilot_default tests.test_gated_github_effect \
  tests.test_gated_github_effect_real_core tests.test_issue_relations
```

I test aggiuntivi `tests.test_report_github_issue_workflow` e
`tests.test_archive_closed_github_issue_worklogs` avevano un errore nel caso
`test_opens_a_new_breakdown_attempt_from_the_current_analysis` durante modifiche concorrenti del catalogo.
La risposta successiva del catalogo deve confermare la correzione e un run stabile. La suite core completa è
descritta nell'[handoff pending](2026-12-01-autopilot-pending-ripresa.md); rieseguirla dopo l'integrazione
finale dei due lavori core.

Per continuare, far leggere all'IA del catalogo la **020** e la sua eventuale risposta successiva. Verificare
che il grant delle figlie sia derivato solo dopo un link completato e che il coordinatore usi il gate di fase
sulla singola figlia prima di ogni recipe. Il test finale deve includere due figlie, una dipendenza tra loro,
revoca del padre fra richiesta e autorizzazione, successo parziale conservato e nessun nuovo POST dopo esito
incerto. I test devono usare un `gh` locale fittizio: nessuna scrittura GitHub reale è necessaria.
