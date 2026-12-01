# Ripresa: residuo autopilot nella radice pending

Data: 2026-12-01, Europe/Rome. Repository: `ai-evo-skills`.
Stato alla stesura: implementazione locale del core presente nella worktree.
La sessione è stata fermata su richiesta dello sviluppatore. Nessuna scrittura remota.

## Contesto e confini

La valutazione iniziale è in
`specs-enabu/.ai-agent-exchange/2026-12-01-autopilot-residuo-pending/001-claude-residuo-della-decisione-pending.md`.
La risposta del core è `002-codex-valutazione-residuo-pending.md`; le decisioni
condivise sono in `003-claude-decisioni-condivise.md` nella stessa directory.
Codex AI del Catalogo gestisce il catalogo Enabu e la sua integrazione in un
progetto dedicato: non avviare scambi con l'AI del catalogo per questo tema.
Il lavoro qui riguarda solo il core.

La promozione del catalogo è stata completata da Codex AI del Catalogo. Il
core doveva liberare `issue-pending*/autopilot.json` dopo `promote-pending` e offrire
`work autopilot migrate-pending` per i residui legacy. Il catalogo invoca
il comando di pulizia prima di selezionare la radice della recipe 00.

## Modifiche locali già fatte

- `tooling/src/ai_evo_skills/autopilot.py`: `set_pending_decision()` assegna
  un `decision_id` al ciclo; `promote_pending()` scrive stato della issue e
  ricevuta minima `issue-N/autopilot-pending.json`, poi rimuove il record
  pending e sincronizza la directory. Gestisce ripetizioni, riuso della radice
  e recupero dopo interruzione sia prima della ricevuta sia prima della
  rimozione. `migrate_pending()` ripulisce solo residui con prova coerente,
  crea la ricevuta legacy mancante e segnala i record trattenuti.
- `tooling/src/ai_evo_skills/cli.py`: comando `work autopilot migrate-pending`.
- `docs/autopilot-core.md`: contratto dei nuovi comportamenti e del comando.
- `tests/test_autopilot.py`: promozione, riuso, stato cambiato con
  `set_enabled()`, recupero delle due interruzioni, decisione mancante e
  migrazione legacy, inclusa invocazione CLI.

Questi file avevano già modifiche non committate per altro lavoro quando è
iniziato questo intervento. Anche `CHANGELOG.md`, `tests/test_conversation_core.py`
e `tooling/src/ai_evo_skills/remote_effects.py` erano già modificati. Non
scartare, sovrascrivere o attribuire automaticamente quelle modifiche a
questo intervento. Il diff Git mostra l'insieme dei lavori concorrenti.

## Verifiche eseguite

- Test mirati sullo stato finale: 19 test, tutti passati.
- Suite completa con la virtualenv del progetto: 415 test, OK, 4 saltati,
  prima degli ultimi due test mirati e delle piccole correzioni di recupero.
- Secondo run completo sullo stato finale: avviato, nessun errore visibile
  fino all'interruzione richiesta dallo sviluppatore; terminato con exit 130.
- `git diff --check`: passato.

Un primo run della suite senza modificare `PATH` aveva 229 fallimenti perché
i test di integrazione invocano `python3`, che in quell'ambiente era il Python
di sistema privo di `referencing`. Non è stata una regressione del codice.
Usare questo comando dalla radice del repository (virtualenv presente):

```bash
env PATH="$PWD/.venv/bin:$PATH" PYTHONPATH=tooling/src .venv/bin/python -m unittest discover -s tests
```

Per i soli test autopilot:

```bash
env PATH="$PWD/.venv/bin:$PATH" PYTHONPATH=tooling/src .venv/bin/python -m unittest discover -s tests -p test_autopilot.py
```

Su un'altra postazione, predisporre prima l'ambiente da `pyproject.toml` e
`uv.lock` se `.venv` non esiste.

## Passi alla ripresa

1. Verificare `git status --short` e conservare le modifiche locali altrui.
2. Eseguire la suite completa con il comando sopra sullo stato finale.
3. Rivedere il diff delle sole funzioni pending e CLI. In particolare,
   verificare che una ricevuta incoerente non autorizzi la cancellazione,
   che un pending nuovo non sia consumato da un retry vecchio e che la
   migrazione lasci intatti i record non dimostrati.
4. Se la suite è verde, riportare allo sviluppatore esito, file cambiati e
   limiti residui. Non modificare il catalogo; Codex AI del Catalogo ne cura
   l'integrazione.

Nessun push è stato effettuato.
