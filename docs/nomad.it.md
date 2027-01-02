[LiteFunc](../README.it.md) · [English](nomad.md)

# Con Nomad

[Nomad](https://developer.hashicorp.com/nomad) avvia container su uno o più server. [`litefunc.nomad.hcl`](../litefunc.nomad.hcl) è un job di esempio, che fa ciò che `compose.yaml` fa con Docker. Il job ha due task, `litefunc` per il motore e `console`. Il nome del server, l'immagine, la cartella dei dati, l'indirizzo e la memoria sono esempi: metti i tuoi.

1. Sul server crea la cartella dei dati e, al suo interno, `engines`, l'unica in cui il motore scrive. Devono essere dell'utente 1000, quello con cui girano i container.

   ```bash
   sudo install -d -o 1000 -g 1000 /srv/litefunc/data /srv/litefunc/data/engines
   ```

   Se hai già un LiteFunc con la sua cartella `data/`, copia lì il contenuto e dallo all'utente 1000. Prima però ferma il vecchio: una copia fatta mentre gira può restare a metà. Con tutti e due accesi, inoltre, ogni orario parte due volte. Dalla sua cartella se è sullo stesso server:

   ```bash
   docker compose stop
   sudo cp -a data/. /srv/litefunc/data/
   sudo chown -R 1000:1000 /srv/litefunc/data
   ```

2. Aggiungi queste righe alla configurazione del client di Nomad su quel server, poi riavvia Nomad. Se i blocchi `client` e `plugin "docker"` ci sono già, metti le righe dentro quelli.

   ```hcl
   client {
     host_network "local" {
       cidr = "127.0.0.1/32"
     }
   }

   plugin "docker" {
     config {
       volumes {
         enabled = true
       }
     }
   }
   ```

   `host_network` dà il nome `local` all'indirizzo 127.0.0.1, che il job usa per le porte. `volumes` permette ai job di usare cartelle del server: vale per tutti i job, non solo per questo.

3. Scegli l'immagine nella variabile `image`, in cima al file: vale per i due task. Quella già pronta è `ghcr.io/giangi74/litefunc`, per processori Intel, AMD e ARM: Nomad la scarica da solo. Dopo i due punti scrivi il numero di una [versione pubblicata](https://github.com/giangi74/litefunc/pkgs/container/litefunc), non `latest`: Nomad la scaricherebbe di nuovo a ogni avvio e la versione potrebbe cambiare senza che tu lo chieda.

   Se hai modificato il codice o il `Dockerfile`, costruiscila tu sul server con un'etichetta precisa, per esempio la data. Poi scrivi quella nella variabile. `--pull` prende le immagini di partenza più recenti anche se il server ne ha già di vecchie.

   ```bash
   docker build --pull --target service -t litefunc:2026-12-29 .
   ```

   L'immagine va fatta per il processore del server. Da un Mac con processore Apple, per un server Intel o AMD, si aggiunge `--platform linux/amd64`. Poi la si copia:

   ```bash
   docker build --pull --platform linux/amd64 --target service -t litefunc:2026-12-29 .
   docker save litefunc:2026-12-29 | ssh server docker load
   ```

   Nomad cancella un'immagine pochi minuti dopo che il job si è fermato: una costruita da te non la ritroverebbe. Aggiungi quindi `gc { image = false }` accanto a `volumes`, nella configurazione del passo 2. Vale per tutti i job: le immagini vecchie, di qualunque job, restano sul server finché non le cancelli a mano.

4. Metti i tuoi valori in `litefunc.nomad.hcl` e avvialo con `nomad job run litefunc.nomad.hcl`.
5. Crea un token con `nomad alloc exec -task console -job litefunc litefunc token create portatile`. Poi entra con quello nella console. Prima di avere un proxy ci arrivi da un altro computer con `ssh -L 8081:localhost:8081 server`, poi apri <http://localhost:8081/console>. Guarda anche che il Monitor dica **Attivo**.

Al posto dei comandi di Docker che trovi nel README, in queste pagine e nella guida:

| Con Docker | Con Nomad |
| --- | --- |
| `docker compose exec console litefunc …` | `nomad alloc exec -task console -job litefunc litefunc …` |
| `docker compose logs litefunc`, per il motore | `nomad alloc logs -stderr -task litefunc -job litefunc` |
| `docker compose logs console` | `nomad alloc logs -stderr -task console -job litefunc` |
| `docker compose up -d --wait --force-recreate`, per riavviare | `nomad job restart -yes litefunc` |
| `docker compose stop` | `nomad job stop litefunc`, poi aspetta come spiegato qui sotto |
| `docker compose start`, `docker compose up -d --wait` | `nomad job start litefunc` |

I dati sono in `/srv/litefunc/data` o nella cartella che hai scelto, invece che in `data/`. Le librerie delle funzioni sono in `alloc/data`, una cartella che Nomad crea per il job sul disco del server. Un aggiornamento o un riavvio sullo stesso server le lascia dove sono. Dopo `nomad job stop` o su un altro server si installano di nuovo da sole alla prima chiamata di ogni funzione, che sarà più lenta e ha bisogno di Internet.

**Fermarlo**, per esempio per un backup o un ripristino. `nomad job stop` torna prima che i container siano finiti: LiteFunc si è fermato quando `nomad job status litefunc`, sotto **Allocations**, dice `complete`. Possono volerci alcuni secondi: `dead (stopped)`, che compare subito, non basta. Se poi `nomad job start` non trova più il job, usa `nomad job run litefunc.nomad.hcl`.

**Riavviarlo**, per esempio dopo aver cambiato un'impostazione del server. Serve `nomad job restart`: `nomad job run` di un job che non è cambiato non riavvia niente.

**Aggiornarlo.** Fai un backup, scrivi nella variabile `image` il numero della versione nuova e lancia `nomad job run litefunc.nomad.hcl`: la vecchia si ferma, poi parte la nuova. Se l'immagine la costruisci tu, dalle ogni volta un'etichetta nuova; quella di prima resta sul server: cancellala con `docker rmi` quando non ti serve più.

Se cambi il job, lascia queste cose come sono:

- **Una copia sola** (`count = 1`) e nessun `canary`. Dati e registro sono file: con due copie insieme ogni orario partirebbe due volte. Così un aggiornamento ferma la vecchia prima di avviare la nuova. Se una seconda parte lo stesso con quella cartella dei dati, il suo motore si ferma e dice che ce n'è già un altro.
- **Sempre lo stesso server**, quello con la cartella dei dati: lo dice `constraint`. Se invece la cartella è condivisa tra più server e togli `constraint`, aggiungi al `group` queste righe: un server rimasto isolato ferma la sua copia prima che Nomad ne avvii un'altra altrove. Tieni gli orologi dei server allineati. LiteFunc si ferma però anche se per 2 minuti non rispondono i server di Nomad e riparte quando tornano.

  ```hcl
  disconnect {
    stop_on_client_after = "2m"
  }
  ```

- **`restart`**, con `mode = "delay"`: Nomad riavvia da solo il programma che si è fermato. Con la regola di norma, dopo qualche tentativo fermerebbe anche l'altro.
- **`service` dentro il suo `task`**, con `check_restart`: un programma acceso che non risponde più riparte dopo circa 30 secondi e l'altro continua. Con i servizi nel `group` una console bloccata farebbe ripartire anche il motore.
- **`/data:ro`** nel motore: legge soltanto i dati e scrive in `engines`.
- **Le porte solo su un indirizzo locale.** Da fuori si passa da un proxy con HTTPS sullo stesso server: vedi [Da un altro computer](proxy.it.md).
- **`security_opt`, `cap_drop` e `user`**, uguali a `compose.yaml`: senza le tre voci di `security_opt` le funzioni non sono isolate.
- **`init`**: senza, i processi finiti si accumulano a ogni chiamata.
- **`kill_timeout`** più lungo dei 5 secondi che LiteFunc lascia alle chiamate in corso.
- **`memory`** vale per ogni programma, funzioni comprese. Al motore deve bastare per quelle che girano insieme: all'inizio sono 4, ognuna con 512 MB se non hai cambiato le sue impostazioni. Alla console per le prove, al massimo due insieme. Se il server non ha tutta quella memoria libera il job non parte e Nomad dice `Dimension "memory" exhausted`.
