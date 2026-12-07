# #12910: rischi del piano contraddetti dalle fonti

## Riproduzione

L'analisi 02 del 6 dicembre conclude che il supporto Shop di #12909 non è committato e richiede una conferma dello sviluppatore. Il branch base scelto contiene i quattro file `tests/src/Feature/Support/Shop/` nel commit `4a36c7b425aef3b1d298bce2ccaf9ea251e1a074` del 5 dicembre. Nel checkout coordinatore esistono copie non tracciate, ma questo non dimostra l'assenza del supporto dal branch base. L'analisi tratta anche l'`@author` come decisione aperta, mentre PHP-019 indica `.ai-evo-prj/enabu-current-developer.md` e il file del progetto è presente e valido. Il breakdown 03 ripete la falsa dipendenza nei body L0/L1; il piano la contiene nei `work_items` e nei rischi.

## Causa e controllo

L'analisi ha inferito una dipendenza da uno stato locale senza confrontarlo con il branch base e la direttiva applicabile. Il workflow ha propagato testo libero da 02 a 03 e al piano senza una verifica fattuale. Non è possibile attribuire con certezza la mancata lettura a una singola azione dell'agente dalla sola traccia conservata.

Il core supporta un handoff `plan_content_preflight` del progetto prima di mostrare o accettare l'approvazione. Il catalogo verifica le fonti e corregge il piano con un nuovo digest; il gate del core accetta solo una risposta coerente con i digest correnti. Una modifica ai soli rischi è insufficiente: occorre correggere anche i `work_items` L0/L1 e la vista Markdown. La validazione del nuovo digest spetta allo sviluppatore.

La revisione finale è stata proposta dall'IA del catalogo nello scambio `.ai-agent-exchange/2026-12-07-correzione-piano-12910/`. Un amendment legato ai digest di 02/03 corregge proposte e layer, elimina i due fatti verificati dalla sezione Rischi e produce il JSON strutturato prima del Markdown. Il report reale legge la coppia con validazione `required`; il gate verifica `ready`. I nuovi digest sono registrati nel report canonico. Il vecchio flusso di revisione dei metadati dipende ancora in parte dal Markdown: questa limitazione è documentata in `specs-enabu/docs/plan-content-corrections.md`.

## Invariante di regressione

Un contenuto dichiarato in conflitto con le fonti non deve essere presentato come approvabile, neppure con il comando che include il digest. Il test di servizio copre entrambi i percorsi; il test del protocollo rifiuta una risposta `ready` riferita a un altro digest. La verifica delle specifiche affermazioni su Git e PHP-019 è proprietà del catalogo.
