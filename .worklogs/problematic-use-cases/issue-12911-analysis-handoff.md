# #12911: analisi 02 con domanda non registrata e ripresa ambigua

## Caso osservato

Il run-002 ha prodotto `user-decision-required` con quattro domande in `analyze_issue`. La recipe ha comunque avanzato `record_analysis`, il cui writer accetta soltanto `ready`. L'agente delegato ha inoltre riferito un diniego Bash in `dontAsk`; non ha scritto l'artefatto canonico. Il supervisor ha rilasciato il run, ma `!status` continuava a riproporre una nota libera con quattro domande e a segnalare record di recovery incoerenti. `!resume` non era valido per un'assegnazione rilasciata.

## Diagnosi del permesso

Il piano del comando Claude ricalcolato nel workspace concede `Bash(.ai-evo-prj/scripts/enabu-record-github-issue-analysis record *)` con `dontAsk`. Gli artefatti del run precedente conservano la dichiarazione del diniego, non la chiamata Bash effettiva: non provano se Claude abbia usato un path o un comando shell incompatibile con il grant. Il writer è ora eseguito dal runner host tramite la capability e la skill mappate dal progetto, con argomenti strutturati, solo per `ready`. Questo elimina l'interpretazione del comando Bash delegato senza ampliare i permessi.

## Contratto corretto

`user-decision-required` è uno stop dichiarato dello schema della 02 e contiene esattamente una domanda. Il runtime sospende prima di `record_analysis`; il supervisor restituisce `input-required` con `analysis_answer`, il core conserva il testo della domanda e la ripropone in `!status`. La risposta è passata alla nuova 02 come chiarimento limitato a quella domanda. Il writer non registra mai un'analisi non pronta. Per un run rilasciato con `recipe-failed`, `!status` non ripropone una vecchia nota libera e indica `!run <profilo>` con un pulsante, invece di `!resume`.

## Regressioni da presidiare

- Output di analisi con due domande rifiutato; una domanda mette in pausa prima del writer.
- Analisi `ready` registrata attraverso la capability host mappata; nessun processo AI delegato per lo script; un'analisi non pronta non crea file.
- `!status` dopo `recipe-failed` rilasciato non mostra una domanda libera obsoleta e indica il nuovo run.
- La 03 resta condizionata all'artefatto canonico di analisi `ready`.
