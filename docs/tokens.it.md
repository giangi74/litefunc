[LiteFunc](../README.it.md) · [English](tokens.md)

# Token e funzioni pubbliche

Un token si crea e si revoca nella pagina **Token** della console, e si manda nell'intestazione `X-LiteFunc-Token`. Può avere sei permessi:

| Permesso | Permette di | È un vero limite? |
| --- | --- | --- |
| `call` | Chiamare le funzioni e le catene in servizio | Sì |
| `read` | Leggere codice, test, versioni, deployment, log e statistiche; mai i valori delle variabili | Sì |
| `deploy` | Pubblicare la bozza che c'è già; creare, provare e attivare versioni dei deployment | Sì, ma esegue il codice scritto da altri con le variabili del deployment: se quel codice le restituisce o le scrive nel log, si leggono |
| `secrets` | Leggere e modificare i gruppi di variabili e i metagruppi | Sì, se l'isolamento delle funzioni è attivo. Chi cambia le variabili può far eseguire comandi, ma solo dentro quel progetto |
| `write` | Modificare, provare ed eliminare funzioni, catene e test; caricare zip; eliminare deployment | Sì, se l'isolamento delle funzioni è attivo. Chi scrive il codice può eseguirlo, e così legge anche le variabili di quel progetto |
| `monitor` | Leggere lo stato di LiteFunc per un sistema di monitoraggio, e nient'altro | Sì. Chi lo ha vede i nomi di progetti, deployment, funzioni e catene |

- Se il Monitor dice che l'isolamento **non** è attivo, `secrets` e `write` portano a tutto, anche se dati su un progetto solo. Se è attivo resta qualche modo per uscire dal progetto: è in [Limiti da conoscere](limits.it.md).
- Ogni permesso vale su tutti i progetti, su uno solo o, per `call` e `deploy`, su un solo deployment: `shop/live` e non `shop/prova`. `monitor` vale solo su tutti i progetti.
- `deploy`, `secrets` e `write` comprendono `read` sul progetto. Nessuno comprende `call`. Chi ha `read` su tutti i progetti può già leggere lo stato, anche senza `monitor`.
- Il segreto si vede una volta sola. In `data/tokens.json` c'è solo la sua impronta, da cui non si può risalire al segreto.
- La revoca vale dalla richiesta successiva. Per revocarli tutti insieme, cancella `data/tokens.json`.
- Un token revocato non è più nell'elenco, ma ciò che ha fatto resta nella pagina **Attività**, con il suo nome e il suo identificativo, per 12 mesi oltre a quello in corso. Quella pagina la può leggere solo un token di gestione.
- Nel **Log** c'è il nome del token che ha chiamato, e lo vede chi ha `read` sul progetto. Ci resta quanto la chiamata.
- Solo un token di gestione accende e spegne il debug di una funzione, legge le registrazioni e le elimina, e ogni volta resta una riga in **Attività**. Chi ha `read` sul progetto vede che è acceso, fino a quando e quante chiamate ha registrato, non le registrazioni.
- Creane uno per ogni persona e uno per ogni programma, con un nome che riconosci: LiteFunc sa quale token ha fatto una cosa, non chi lo stava usando.

**Funzioni pubbliche.** Senza un token una funzione risponde 401, anche dal computer su cui gira. Per farla rispondere a chiunque si sceglie **Chiunque** nella scheda Impostazioni, alla voce **Chi può chiamarla**, oppure si scrive `public: true` in `function.yaml` o nel file della catena. Fa parte della versione: vale dopo aver pubblicato e attivato.

**Errori.** Chi presenta un token con `call` vede tutto: eccezione, file, riga e passo della catena. Gli altri ricevono un messaggio generico e il numero della chiamata, che serve a ritrovarla nella scheda Log. I messaggi scritti con `InvalidData` e `Failure`, e quelli di `event.param`, `event.json` ed `event.file`, arrivano invece a chiunque.

Con un token si può comandare tutto LiteFunc anche da uno script, per esempio per mettere in servizio le modifiche: gli indirizzi e un esempio sono nella guida, alla voce **Comandare LiteFunc da un programma**.

**Zabbix.** LiteFunc si può sorvegliare con Zabbix 8.0: avvisa se è spento, se una funzione dà errori o non parte a orario, o se il disco si riempie. Il modello da importare e i passi sono nella guida, alla voce **Collegare Zabbix**.
