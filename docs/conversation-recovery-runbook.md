# Prontuario operativo di recovery

`!status` riporta fatti locali e propone un comando soltanto quando i record lo consentono. La fase aperta della recipe appare nella riga Workflow; un evento `started` senza esito non prova da solo che il processo sia fermo. Il bot non deduce la vitalità dell'IA dalle activity.

| Evidenza | Indicazione in `!status` | Verifica prima di agire |
| --- | --- | --- |
| Supervisor `interrupted`, assegnazione e run coerenti, nessun turno, stop o input pendente | `!resume` per l'Assignee nel canale titolare | Il catalogo verifica worktree, checkpoint e contesto prima di continuare la fase incompleta. |
| Supervisor `interrupted`, domanda pendente | Rispondere alla domanda | La risposta segue il profilo e la domanda salvati. |
| Supervisor `interrupted`, turno ancora registrato o stop pendente | Verificare il processo o completare il recovery | Non avviare una seconda lavorazione. |
| Supervisor `interrupted`, record di assegnazione incoerenti | Esaminare il worklog | Non proporre `!resume` finché i record non sono riconciliati. |
| Supervisor `active`, conversazione inattiva | Riconciliare l'assegnazione | Un record `active` può essere rimasto dopo un arresto; `!status` non certifica che il processo sia morto. |
| Activity con fase aperta, ma senza assegnazione `interrupted` | Esaminare il worklog | Non proporre `!resume` sulla sola base delle activity. |

Il core decide se proporre il comando. Il catalogo decide come riprendere la fase specifica e conserva i checkpoint. Per aggiungere un caso emerso durante una fase, annotare l'evidenza verificabile, il controllo che impedisce una ripetizione pericolosa, l'azione o domanda per lo sviluppatore e un test del suggerimento. Il prontuario degli scenari applicativi Enabu serve a diagnosticare le issue del prodotto e ha uno scopo distinto.
